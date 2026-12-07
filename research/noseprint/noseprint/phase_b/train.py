"""Fine-tune a backbone with a metric-learning head on train dogs; select on validation.

Two recipes:
- `dino`: DINOv2 ViT, CLS pooling, BN neck, ArcFace + smoothed CE, AdamW, backbone
  frozen for the first iterations, batches of 24 identities x 2 photos. On these
  features an ArcFace margin from random initialisation does not converge with
  12 x 4 identity batches (loss rises); 24 x 2 or random batches converge.
- `paper`: a compact re-implementation of the Pet-ReID-IMAG (fast-reid) recipe:
  ResNeSt backbone, GeM pooling, BN neck, cosine-softmax + pair-wise circle loss
  + batch-hard triplet + smoothed CE, Adam with warm-up, frozen backbone for the
  first iterations, delayed cosine decay, P x K identity sampler and the heavy
  augmentation list from their config. Deviations are recorded in the run config.

Checkpoints go to a private run directory; `last.pt` resumes, `best.pt` is the
validation-selected model and is what the feature cache later loads.
"""

import hashlib
import json
import math
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np

from .features import BACKBONES, FeatureSpec, preprocess
from .protocol import Protocol, write_private_json
from .scoring import cosine_scores, evaluate_trials, l2

COMMANDS = ("finetune",)

RECIPES = {
    "dino": {"pooling": "cls", "bnneck": True, "kind": "arcface", "scale": 32.0, "margin": 0.3, "sub_centers": 1,
             "ce": 1.0, "triplet": 0.0, "circle_pair": 0.0, "optimiser": "adamw", "lr": 1e-5, "head_lr": 1e-3,
             "weight_decay": 0.05, "warmup_iters": 50, "freeze_iters": 300, "delay_epochs": 0, "epochs": 15,
             "ids_per_batch": 24, "per_id": 2, "aug": "light"},
    "paper": {"pooling": "gem", "bnneck": True, "kind": "cosface", "scale": 64.0, "margin": 0.35, "sub_centers": 1,
              "ce": 1.0, "triplet": 1.0, "circle_pair": 1.0, "circle_margin": 0.35, "circle_gamma": 64.0,
              "optimiser": "adam", "lr": 3.5e-4, "head_lr": 3.5e-4,
              "weight_decay": 5e-4, "warmup_iters": 160, "freeze_iters": 400, "delay_epochs": 5, "epochs": 35,
              "ids_per_batch": 16, "per_id": 4, "aug": "paper"},
}


@dataclass
class TrainConfig:
    backbone: str
    recipe: str
    size: int = 224
    color: str = "rgb"
    pooling: str = "cls"
    bnneck: bool = True
    kind: str = "arcface"
    scale: float = 32.0
    margin: float = 0.3
    sub_centers: int = 1
    ce: float = 1.0
    triplet: float = 0.0
    circle_pair: float = 0.0
    circle_margin: float = 0.35
    circle_gamma: float = 64.0
    optimiser: str = "adamw"
    lr: float = 2e-5
    head_lr: float = 1e-3
    weight_decay: float = 0.05
    warmup_iters: int = 100
    freeze_iters: int = 0
    delay_epochs: int = 0
    epochs: int = 15
    ids_per_batch: int = 16
    per_id: int = 4
    aug: str = "light"
    seed: int = 236
    label_smoothing: float = 0.1
    pretrained: bool = True
    deviations: list = field(default_factory=list)

    @classmethod
    def from_args(cls, args):
        values = dict(RECIPES[args.recipe])
        for key in values:
            override = getattr(args, key, None)
            if override is not None:
                values[key] = override
        config = cls(backbone=args.backbone, recipe=args.recipe, size=args.size, color=args.color,
                     seed=args.seed, pretrained=not getattr(args, "no_pretrained", False), **values)
        if config.backbone not in BACKBONES:
            raise ValueError("backbone is not on the licence-reviewed list")
        if config.recipe == "paper":
            config.deviations = [
                "ResNeSt from timm (ImageNet weights, Apache-2.0) without IBN or non-local blocks",
                "single training scale per run; the paper fuses 224/256/288 runs",
                "no mixed precision (MPS)",
                "warm-up and backbone-freeze iteration counts scaled to the smaller train set",
                "batch 16 x 4 instead of 20 x 4 to fit 16 GB unified memory",
            ]
        return config


class EmbeddingModel:
    """Backbone + pooling + optional BN neck. Built lazily so tests can use tiny models."""

    def __init__(self, config: TrainConfig, *, pretrained=True, model=None):
        import timm
        import torch
        from torch import nn
        from .heads import BNNeck, GeM
        self.config = config
        self.family = BACKBONES[config.backbone]["family"]
        kwargs = {"img_size": config.size} if self.family == "vit" else {}
        self.backbone = model or timm.create_model(config.backbone, pretrained=pretrained and config.pretrained,
                                                   num_classes=0, **kwargs)
        self.dim = self.backbone.num_features
        self.gem = GeM() if config.pooling == "gem" else None
        self.neck = BNNeck(self.dim) if config.bnneck else nn.Identity()
        self.module = nn.ModuleDict({"backbone": self.backbone, "neck": self.neck,
                                     **({"gem": self.gem} if self.gem is not None else {})})
        self.torch = torch

    def pool(self, tokens):
        if self.family == "cnn":
            if self.gem is not None:
                return self.gem(tokens)
            return tokens.mean(dim=(-2, -1))
        prefix = getattr(self.backbone, "num_prefix_tokens", 1)
        if self.config.pooling == "cls":
            return tokens[:, 0]
        patches = tokens[:, prefix:]
        if self.config.pooling == "mean":
            return patches.mean(1)
        return patches.clamp(min=1e-6).pow(3).mean(1).pow(1 / 3)

    def forward(self, x):
        pooled = self.pool(self.backbone.forward_features(x))
        return pooled, self.neck(pooled)

    def embed(self, x):
        """[B, 3, D] for the feature cache: post-neck, pre-neck, post-neck."""
        pooled, emb = self.forward(x)
        return self.torch.stack([emb, pooled, emb], 1)

    def state(self):
        return {"backbone": self.backbone.state_dict(), "module": self.module.state_dict()}

    @classmethod
    def from_checkpoint(cls, state, *, model=None):
        config = TrainConfig(**state["config"])
        instance = cls(config, pretrained=False, model=model)
        instance.module.load_state_dict(state["module"])
        return instance


def build_augmentation(config: TrainConfig):
    import torch
    from torchvision.transforms import v2
    size = config.size
    if config.aug == "none":
        return v2.Compose([v2.Resize((size, size), antialias=True)])
    if config.aug == "light":
        return v2.Compose([
            v2.RandomResizedCrop(size, scale=(0.6, 1.0), ratio=(0.85, 1.18), antialias=True),
            v2.RandomHorizontalFlip(),
            v2.RandomApply([v2.ColorJitter(0.2, 0.2, 0.1, 0.02)], p=0.5),
            v2.RandomApply([v2.GaussianBlur(5, sigma=(0.1, 1.5))], p=0.2),
            v2.RandomRotation(10),
        ])
    if config.aug == "paper":
        # Mirrors configs/baselinev1_s101_224.yaml in Pet-ReID-IMAG, including its
        # swapped-looking crop scale/ratio ranges, which torchvision clips to the image.
        return v2.Compose([
            v2.RandomResizedCrop(size, scale=(0.75, 1.3333), ratio=(0.16, 1.0), antialias=True),
            v2.RandomHorizontalFlip(0.5),
            v2.Pad(10, fill=0),
            v2.RandomCrop(size),
            v2.RandomApply([v2.ColorJitter(0.15, 0.15, 0.1, 0.1)], p=0.5),
            v2.RandomAffine(degrees=0, scale=(0.9, 1.1), fill=128),
            v2.RandomApply([v2.AugMix()], p=0.5),
            v2.RandomApply([v2.AutoAugment(v2.AutoAugmentPolicy.IMAGENET)], p=0.5),
            v2.RandomApply([v2.RandomChoice([v2.GaussianBlur(5), v2.GaussianBlur(7), v2.GaussianBlur(9)])], p=0.5),
        ])
    raise ValueError("unknown augmentation profile")


class CropDataset:
    def __init__(self, items, config: TrainConfig, augmentation):
        self.items, self.config, self.augmentation = items, config, augmentation
        self.spec = FeatureSpec(backbone=config.backbone, size=config.size, resize="full", color=config.color)

    def __len__(self):
        return len(self.items)

    def __getitem__(self, index):
        import cv2
        import torch
        from .features import BACKBONES, CLIP_MEAN, CLIP_STD, IMAGENET_MEAN, IMAGENET_STD, colour_transform
        path, label = self.items[index]
        image = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError(f"unreadable {path}")
        rgb = colour_transform(image, self.config.color)
        tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1)))
        tensor = self.augmentation(tensor)
        mean, std = (CLIP_MEAN, CLIP_STD) if BACKBONES[self.config.backbone]["norm"] == "clip" else (IMAGENET_MEAN, IMAGENET_STD)
        tensor = (tensor.float() / 255 - torch.from_numpy(mean)[:, None, None]) / torch.from_numpy(std)[:, None, None]
        return tensor, label


def identity_batches(labels, ids_per_batch, per_id, rng):
    """P x K sampling: every identity once per epoch, K photos each (with replacement if short)."""
    by_label = {}
    for index, label in enumerate(labels):
        by_label.setdefault(label, []).append(index)
    identities = list(by_label)
    rng.shuffle(identities)
    batches, current = [], []
    for identity in identities:
        pool = by_label[identity]
        chosen = rng.choice(pool, per_id, replace=len(pool) < per_id).tolist()
        current.extend(chosen)
        if len(current) == ids_per_batch * per_id:
            batches.append(current)
            current = []
    if len(current) >= 2 * per_id:
        batches.append(current)
    return batches


class IdentitySampler:
    def __init__(self, labels, ids_per_batch, per_id, seed):
        self.labels, self.ids_per_batch, self.per_id = labels, ids_per_batch, per_id
        self.rng = np.random.default_rng(seed)
        self.epoch_batches = identity_batches(labels, ids_per_batch, per_id, self.rng)

    def __iter__(self):
        batches = self.epoch_batches
        self.epoch_batches = identity_batches(self.labels, self.ids_per_batch, self.per_id, self.rng)
        return iter(batches)

    def __len__(self):
        return len(self.epoch_batches)


def lr_factor(iteration, epoch, iters_per_epoch, config: TrainConfig):
    if iteration < config.warmup_iters:
        return 0.1 + 0.9 * iteration / config.warmup_iters
    if epoch < config.delay_epochs:
        return 1.0
    total = max(1, (config.epochs - config.delay_epochs) * iters_per_epoch)
    done = iteration - config.delay_epochs * iters_per_epoch
    return 0.002 + 0.998 * 0.5 * (1 + math.cos(math.pi * min(1.0, done / total)))


PAUSED_EXIT_CODE = 75


def battery_discharging_below(threshold):
    """macOS only: True when on battery and below `threshold` percent. Elsewhere False."""
    import platform
    import re
    import subprocess
    if threshold <= 0 or platform.system() != "Darwin":
        return False
    try:
        text = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.search(r"(\d+)%;\s*(\w+)", text)
    return bool(match) and match.group(2) == "discharging" and int(match.group(1)) < threshold


def validation_metrics(model, proto, trials, device, config, batch_size=64):
    import torch
    from ..capture import read_image
    keys = sorted({key for trial in trials for key in (trial.left, trial.right)})
    spec = FeatureSpec(backbone=config.backbone, size=config.size, resize="full", color=config.color)
    model.module.eval()
    out = []
    with torch.inference_mode():
        for start in range(0, len(keys), batch_size):
            batch = [preprocess(read_image(Path(proto.crops[key]["path"])), spec) for key in keys[start:start + batch_size]]
            _, emb = model.forward(torch.from_numpy(np.stack(batch)).to(device))
            out.append(emb.float().cpu().numpy())
    embeddings = dict(zip(keys, l2(np.concatenate(out))))
    return evaluate_trials(cosine_scores(embeddings, trials), trials)


def _save_atomic(payload, path: Path):
    import torch
    tmp = path.with_name(path.name + ".tmp")
    torch.save(payload, tmp)
    tmp.chmod(0o600)
    tmp.replace(path)


def add_parser(commands):
    parser = commands.add_parser("finetune", help="train a backbone on train dogs, select on validation")
    parser.add_argument("--protocol", type=Path, required=True)
    parser.add_argument("--run-dir", type=Path, required=True, help="private directory; resumes from last.pt if present")
    parser.add_argument("--backbone", choices=sorted(BACKBONES), required=True)
    parser.add_argument("--recipe", choices=sorted(RECIPES), required=True)
    parser.add_argument("--size", type=int, default=224)
    parser.add_argument("--color", choices=("rgb", "gray", "clahe", "gray_clahe"), default="rgb")
    parser.add_argument("--seed", type=int, default=236)
    parser.add_argument("--device")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--max-train-dogs", type=int, help="debugging only; truncates the train cohort")
    parser.add_argument("--no-pretrained", action="store_true", help="tests only: random initial weights, no download")
    parser.add_argument("--grad-checkpoint", action="store_true",
                        help="activation checkpointing in the backbone; same maths, less memory, slower (not part of the recipe)")
    parser.add_argument("--pause-on-battery-below", type=int, default=0,
                        help="after an epoch checkpoint, exit with code 75 if on battery below this percent")
    for key, value in RECIPES["dino"].items():
        if key == "aug":
            parser.add_argument("--aug", choices=("none", "light", "paper"))
        elif key in ("pooling", "kind", "optimiser"):
            parser.add_argument(f"--{key.replace('_', '-')}")
        elif key == "bnneck":
            parser.add_argument("--bnneck", type=lambda text: text.lower() in ("1", "true", "yes"))
        else:
            parser.add_argument(f"--{key.replace('_', '-')}", type=type(value))


def run(args, log):
    return finetune(args, log)


def finetune(args, log):
    import torch
    from torch.utils.data import DataLoader
    from .features import pick_device
    from .heads import CosineClassifier, batch_hard_triplet, cross_entropy_smoothed, pairwise_circle_loss
    repository = Path(__file__).resolve().parents[4]
    for path in (args.protocol, args.run_dir):
        if path.resolve().is_relative_to(repository):
            raise ValueError("protocol and run directory must stay outside the git checkout")
    config = TrainConfig.from_args(args)
    args.run_dir.mkdir(parents=True, exist_ok=True)
    args.run_dir.chmod(0o700)
    torch.manual_seed(config.seed)
    device = pick_device(args.device)
    proto = Protocol.load(args.protocol)
    train_keys = proto.keys_for("train")
    dogs = sorted({proto.crops[key]["dog"] for key in train_keys})
    if args.max_train_dogs:
        dogs = dogs[: args.max_train_dogs]
        train_keys = [key for key in train_keys if proto.crops[key]["dog"] in set(dogs)]
    label_of = {dog: i for i, dog in enumerate(dogs)}
    items = [(Path(proto.crops[key]["path"]), label_of[proto.crops[key]["dog"]]) for key in train_keys]
    labels = [label for _, label in items]
    dataset = CropDataset(items, config, build_augmentation(config))
    sampler = IdentitySampler(labels, config.ids_per_batch, config.per_id, config.seed)
    loader = DataLoader(dataset, batch_sampler=sampler, num_workers=args.workers,
                        persistent_workers=args.workers > 0, pin_memory=False)
    model = EmbeddingModel(config)
    if getattr(args, "grad_checkpoint", False):
        if not hasattr(model.backbone, "set_grad_checkpointing"):
            raise ValueError("backbone does not support gradient checkpointing")
        model.backbone.set_grad_checkpointing(True)
        log("gradient checkpointing on")
    classifier = CosineClassifier(model.dim, len(dogs), kind=config.kind, scale=config.scale,
                                  margin=config.margin, sub_centers=config.sub_centers)
    model.module.to(device)
    classifier.to(device)
    backbone_params = list(model.backbone.parameters())
    head_params = [p for name, p in model.module.named_parameters() if not name.startswith("backbone.")] + list(classifier.parameters())
    groups = [{"params": backbone_params, "lr": config.lr}, {"params": head_params, "lr": config.head_lr}]
    if config.optimiser == "adamw":
        optimiser = torch.optim.AdamW(groups, weight_decay=config.weight_decay)
    else:
        optimiser = torch.optim.Adam(groups, weight_decay=config.weight_decay)
    base_lrs = [group["lr"] for group in optimiser.param_groups]
    trials = proto.trials("validation")
    iters_per_epoch = len(sampler)
    state_path, best_path = args.run_dir / "last.pt", args.run_dir / "best.pt"
    history_path = args.run_dir / "history.jsonl"
    start_epoch, iteration, best_key = 0, 0, None
    if state_path.exists():
        state = torch.load(state_path, map_location="cpu", weights_only=False)
        if state["config"] != asdict(config):
            raise ValueError("run directory holds a different configuration; use a new one")
        model.module.load_state_dict(state["module"])
        classifier.load_state_dict(state["classifier"])
        optimiser.load_state_dict(state["optimiser"])
        start_epoch, iteration, best_key = state["epoch"], state["iteration"], state.get("best_key")
        sampler.rng = np.random.default_rng(config.seed + start_epoch)
        sampler.epoch_batches = identity_batches(labels, config.ids_per_batch, config.per_id, sampler.rng)
        log(f"resumed from epoch {start_epoch}")
    else:
        write_private_json(args.run_dir / "config.json", {**asdict(config), "train_dogs": len(dogs), "train_images": len(items),
                                                         "licence": BACKBONES[config.backbone]["licence"]})
    for epoch in range(start_epoch, config.epochs):
        model.module.train()
        classifier.train()
        frozen = iteration < config.freeze_iters
        for param in backbone_params:
            param.requires_grad_(not frozen)
        started, seen, total = time.perf_counter(), 0, 0.0
        for x, y in loader:
            if iteration == config.freeze_iters and frozen:
                frozen = False
                for param in backbone_params:
                    param.requires_grad_(True)
            factor = lr_factor(iteration, epoch, iters_per_epoch, config)
            for group, base in zip(optimiser.param_groups, base_lrs):
                group["lr"] = base * factor
            x, y = x.to(device, non_blocking=True), y.to(device)
            pooled, emb = model.forward(x)
            loss = config.ce * cross_entropy_smoothed(classifier(emb, y), y, config.label_smoothing)
            if config.triplet:
                loss = loss + config.triplet * batch_hard_triplet(emb, y)
            if config.circle_pair:
                loss = loss + config.circle_pair * pairwise_circle_loss(emb, y, config.circle_margin, config.circle_gamma)
            optimiser.zero_grad(set_to_none=True)
            loss.backward()
            optimiser.step()
            iteration += 1
            seen += len(y)
            total += float(loss) * len(y)
        throughput = seen / max(time.perf_counter() - started, 1e-9)
        metrics = validation_metrics(model, proto, trials, device, config)
        primary = metrics["exclude_near_duplicate_genuine"]
        record = {"epoch": epoch + 1, "iteration": iteration, "loss": total / max(seen, 1), "train_img_per_s": round(throughput, 1),
                  "lr_factor": lr_factor(iteration, epoch, iters_per_epoch, config),
                  **{view: value.row() for view, value in metrics.items()}}
        with history_path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(record) + "\n")
        history_path.chmod(0o600)
        log(f"epoch {epoch + 1}/{config.epochs}: loss={record['loss']:.4f} {throughput:.1f} img/s "
            f"auc={primary.auc:.4f} fnmr@1e-2={primary.fnmr[1e-2]:.4f} fnmr@1e-3={primary.fnmr[1e-3]:.4f}")
        if best_key is None or list(primary.key) < list(best_key):
            best_key = list(primary.key)
            _save_atomic({"config": asdict(config), "module": model.module.state_dict(), "epoch": epoch + 1,
                          "validation": {view: value.row() for view, value in metrics.items()}}, best_path)
        _save_atomic({"config": asdict(config), "module": model.module.state_dict(), "classifier": classifier.state_dict(),
                      "optimiser": optimiser.state_dict(), "epoch": epoch + 1, "iteration": iteration,
                      "best_key": best_key}, state_path)
        if epoch + 1 < config.epochs and battery_discharging_below(args.pause_on_battery_below):
            log(f"PAUSED after epoch {epoch + 1}: on battery below {args.pause_on_battery_below}%; resume later")
            return PAUSED_EXIT_CODE
    digest = hashlib.sha256(best_path.read_bytes()).hexdigest()
    log(f"best checkpoint sha256 {digest}")
    summary_path = args.run_dir / "summary.json"
    write_private_json(summary_path, {"best_sha256": digest, "best": str(best_path), "config": asdict(config)}, overwrite=True)
    return 0


def load_checkpoint_model(path: Path, expected_sha: str, *, model=None):
    import torch
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest != expected_sha:
        raise ValueError("checkpoint hash does not match the feature spec")
    state = torch.load(path, map_location="cpu", weights_only=True)
    return EmbeddingModel.from_checkpoint(state, model=model)

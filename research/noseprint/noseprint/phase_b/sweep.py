"""Stage 1: cheap candidates evaluated on validation pairs only.

Spec strings: BACKBONE@SIZE:RESIZE:COLOR[:flip][:ckpt=SHA]. A group joins specs
with '+' and its embeddings are averaged (test-time augmentation).
"""

import hashlib
import json
import time
from pathlib import Path

import numpy as np

from ..challenge import Trial
from .features import BACKBONES, FeatureCache, FeatureSpec, POOLINGS
from .protocol import Protocol, rank_dogs, write_private_json
from .scoring import Whitening, assemble, cosine_scores, evaluate_trials, l2, quick_metrics

COMMANDS = ("sweep-frozen", "train-head", "sift", "fusion")


def parse_spec(text):
    backbone, _, rest = text.partition("@")
    parts = rest.split(":") if rest else []
    size = int(parts[0]) if parts else 224
    resize = parts[1] if len(parts) > 1 else "full"
    color = parts[2] if len(parts) > 2 else "rgb"
    flip = "flip" in parts[3:]
    checkpoint = next((part[5:] for part in parts[3:] if part.startswith("ckpt=")), "")
    return FeatureSpec(backbone=backbone, size=size, resize=resize, color=color, flip=flip, checkpoint=checkpoint)


def parse_group(text):
    return [parse_spec(part) for part in text.split("+")]


def spec_text(spec):
    text = f"{spec.backbone}@{spec.size}:{spec.resize}:{spec.color}"
    if spec.flip:
        text += ":flip"
    if spec.checkpoint:
        text += f":ckpt={spec.checkpoint}"
    return text


def _outside(path: Path):
    repository = Path(__file__).resolve().parents[4]
    if path.resolve().is_relative_to(repository):
        raise ValueError("caches and results must stay outside the git checkout")
    return path


def add_parser(commands):
    for name in COMMANDS:
        parser = commands.add_parser(name)
        parser.add_argument("--protocol", type=Path, required=True)
        parser.add_argument("--cache", type=Path, required=True)
        parser.add_argument("--out", type=Path, required=True, help="new private JSON")
        if name == "sweep-frozen":
            parser.add_argument("--group", nargs="+", required=True, help="spec groups; '+' joins TTA members")
            parser.add_argument("--pooling", nargs="+", choices=POOLINGS, default=list(POOLINGS))
            parser.add_argument("--whiten-dims", type=int, nargs="*", default=[0], help="0 = no whitening")
        if name == "train-head":
            parser.add_argument("--group", required=True, help="evaluation TTA group; each member is a training sample")
            parser.add_argument("--pooling", choices=POOLINGS, default="cls")
            parser.add_argument("--kind", choices=("arcface", "cosface", "circle"), default="arcface")
            parser.add_argument("--sub-centers", type=int, default=1)
            parser.add_argument("--scale", type=float, default=32.0)
            parser.add_argument("--margin", type=float, default=0.3)
            parser.add_argument("--out-dim", type=int, default=256)
            parser.add_argument("--hidden", type=int, default=0)
            parser.add_argument("--epochs", type=int, default=40)
            parser.add_argument("--lr", type=float, default=1e-3)
            parser.add_argument("--batch-size", type=int, default=256)
            parser.add_argument("--triplet-weight", type=float, default=0.0)
            parser.add_argument("--seed", type=int, default=236)
            parser.add_argument("--weights-out", type=Path, required=True, help="new private .pt for the best head")
        if name == "sift":
            parser.add_argument("--cohort", choices=("validation", "heldout"), nargs="+", default=["validation"])
            parser.add_argument("--hard", type=Path, help="hard-impostor trial JSON to score as well")
            parser.add_argument("--workers", type=int, default=4)
        if name == "fusion":
            parser.add_argument("--scores", type=Path, required=True, help="validation cosine scores JSON from an evaluation")
            parser.add_argument("--sift", type=Path, required=True, help="SIFT scores JSON")


def validation_embeddings(proto, cache, group, pooling, *, whitening=None, head=None, device=None):
    keys = proto.keys_for("validation")
    matrix = assemble(cache, group, keys, pooling)
    if whitening is not None:
        matrix = l2(whitening.apply(matrix))
    if head is not None:
        matrix = apply_head(head, matrix, device)
    return dict(zip(keys, matrix))


def apply_head(head, matrix, device=None):
    import torch
    head.eval()
    with torch.inference_mode():
        out = head(torch.from_numpy(np.asarray(matrix, np.float32)).to(device or "cpu")).cpu().numpy()
    return l2(out)


def sweep_frozen(args, log):
    proto = Protocol.load(_outside(args.protocol))
    cache = FeatureCache(_outside(args.cache))
    trials = proto.trials("validation")
    train_keys = proto.keys_for("train")
    rows = []
    for text in args.group:
        group = parse_group(text)
        for pooling in args.pooling:
            for dims in args.whiten_dims:
                started = time.perf_counter()
                whitening = None
                if dims:
                    whitening = Whitening.fit(assemble(cache, group, train_keys, pooling), dims=dims)
                embeddings = validation_embeddings(proto, cache, group, pooling, whitening=whitening)
                metrics = evaluate_trials(cosine_scores(embeddings, trials), trials)
                row = {"group": text, "pooling": pooling, "whiten_dims": dims,
                       "seconds": round(time.perf_counter() - started, 1),
                       **{view: value.row() for view, value in metrics.items()}}
                rows.append(row)
                primary = metrics["exclude_near_duplicate_genuine"]
                log(f"{text} {pooling} w{dims}: auc={primary.auc:.4f} fnmr@1e-2={primary.fnmr[1e-2]:.4f} fnmr@1e-3={primary.fnmr[1e-3]:.4f}")
    rows.sort(key=lambda row: (row["exclude_near_duplicate_genuine"]["fnmr@0.001"],
                               row["exclude_near_duplicate_genuine"]["fnmr@0.01"],
                               -row["exclude_near_duplicate_genuine"]["auc"]))
    write_private_json(args.out, {"stage": "sweep-frozen", "cohort": "validation", "rows": rows,
                                  "selection": "lowest FNMR at FMR 1e-3 excluding near-duplicate genuine pairs"})
    return 0


def train_head(args, log):
    import torch
    from .heads import CosineClassifier, ProjectionHead, batch_hard_triplet, cross_entropy_smoothed
    torch.manual_seed(args.seed)
    proto = Protocol.load(_outside(args.protocol))
    cache = FeatureCache(_outside(args.cache))
    _outside(args.weights_out)
    if args.weights_out.exists():
        raise ValueError("refusing to overwrite head weights")
    group = parse_group(args.group)
    train_keys = proto.keys_for("train")
    dogs = sorted({proto.crops[key]["dog"] for key in train_keys})
    dog_index = {dog: i for i, dog in enumerate(dogs)}
    samples = [assemble(cache, [spec], train_keys, args.pooling) for spec in group]
    features = torch.from_numpy(np.concatenate(samples))
    targets = torch.tensor([dog_index[proto.crops[key]["dog"]] for key in train_keys] * len(group))
    device = torch.device("cpu")   # tiny head; CPU is faster than MPS launch overhead here
    head = ProjectionHead(features.shape[1], args.out_dim, hidden=args.hidden).to(device)
    classifier = CosineClassifier(args.out_dim, len(dogs), kind=args.kind, scale=args.scale,
                                  margin=args.margin, sub_centers=args.sub_centers).to(device)
    optimiser = torch.optim.AdamW(list(head.parameters()) + list(classifier.parameters()), lr=args.lr, weight_decay=5e-4)
    scheduler = torch.optim.lr_scheduler.CosineAnnealingLR(optimiser, T_max=args.epochs)
    trials = proto.trials("validation")
    generator = torch.Generator().manual_seed(args.seed)
    best, best_state, history = None, None, []
    for epoch in range(1, args.epochs + 1):
        head.train(); classifier.train()
        order = torch.randperm(len(features), generator=generator)
        total = 0.0
        for start in range(0, len(order), args.batch_size):
            batch = order[start:start + args.batch_size]
            if len(batch) < 8:
                continue
            x, y = features[batch].to(device), targets[batch].to(device)
            out = head(x)
            loss = cross_entropy_smoothed(classifier(out, y), y)
            if args.triplet_weight:
                loss = loss + args.triplet_weight * batch_hard_triplet(out, y, normalise=True)
            optimiser.zero_grad(set_to_none=True)
            loss.backward()
            optimiser.step()
            total += float(loss) * len(batch)
        scheduler.step()
        embeddings = validation_embeddings(proto, cache, group, args.pooling, head=head, device=device)
        metrics = evaluate_trials(cosine_scores(embeddings, trials), trials)
        primary = metrics["exclude_near_duplicate_genuine"]
        history.append({"epoch": epoch, "loss": total / len(features), **{view: value.row() for view, value in metrics.items()}})
        log(f"epoch {epoch}: loss={total / len(features):.4f} auc={primary.auc:.4f} fnmr@1e-2={primary.fnmr[1e-2]:.4f} fnmr@1e-3={primary.fnmr[1e-3]:.4f}")
        if best is None or primary.key < best.key:
            best = primary
            best_state = {"epoch": epoch, "head": {k: v.detach().cpu().clone() for k, v in head.state_dict().items()},
                          "config": {"in_dim": int(features.shape[1]), "out_dim": args.out_dim, "hidden": args.hidden,
                                     "pooling": args.pooling, "group": args.group, "kind": args.kind,
                                     "sub_centers": args.sub_centers, "scale": args.scale, "margin": args.margin}}
    torch.save(best_state, args.weights_out)
    args.weights_out.chmod(0o600)
    digest = hashlib.sha256(args.weights_out.read_bytes()).hexdigest()
    write_private_json(args.out, {"stage": "train-head", "cohort": "validation", "best_epoch": best_state["epoch"],
                                  "best": best.row(), "history": history, "weights_sha256": digest,
                                  "weights": str(args.weights_out), "config": best_state["config"]})
    log(f"best epoch {best_state['epoch']} fnmr@1e-3={best.fnmr[1e-3]:.4f}; weights sha256 {digest}")
    return 0


def load_head(path: Path, expected_sha=None):
    import torch
    from .heads import ProjectionHead
    if expected_sha and hashlib.sha256(path.read_bytes()).hexdigest() != expected_sha:
        raise ValueError("head weights hash mismatch")
    state = torch.load(path, map_location="cpu", weights_only=True)
    config = state["config"]
    head = ProjectionHead(config["in_dim"], config["out_dim"], hidden=config["hidden"])
    head.load_state_dict(state["head"])
    return head.eval(), config


def sift_scores(args, log):
    from concurrent.futures import ThreadPoolExecutor
    import cv2
    from ..capture import read_image
    from ..matchers import SiftMatcher
    from .protocol import trial_from_list
    proto = Protocol.load(_outside(args.protocol))
    trial_sets = {cohort: proto.trials(cohort) for cohort in args.cohort}
    if args.hard:
        trial_sets["heldout_hard"] = [trial_from_list(item) for item in json.loads(args.hard.read_text())["trials"]]
    needed = sorted({key for trials in trial_sets.values() for trial in trials for key in (trial.left, trial.right)})
    matcher = SiftMatcher()
    cv2.setNumThreads(1)

    def describe(key):
        image = read_image(Path(proto.crops[key]["path"]))
        if image is None:
            raise ValueError(f"unreadable {key}")
        return key, matcher.describe(image)
    log(f"SIFT features for {len(needed)} crops")
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        features = dict(pool.map(describe, needed))
    result = {"matcher": matcher.identity, "scores": {}}
    for name, trials in trial_sets.items():
        log(f"SIFT scoring {name}: {len(trials)} pairs")
        with ThreadPoolExecutor(max_workers=args.workers) as pool:
            scores = list(pool.map(lambda trial: matcher.compare(features[trial.left], features[trial.right]), trials))
        result["scores"][name] = {f"{trial.left}|{trial.right}": float(score) for trial, score in zip(trials, scores)}
    write_private_json(args.out, result)
    return 0


def fit_logistic(x, y, *, iterations=200, l2_penalty=1e-3):
    """Two-feature logistic regression by Newton's method; standardises inputs."""
    x = np.asarray(x, np.float64)
    y = np.asarray(y, np.float64)
    mean, std = x.mean(0), x.std(0) + 1e-9
    z = np.c_[(x - mean) / std, np.ones(len(x))]
    weights = np.zeros(z.shape[1])
    with np.errstate(all="ignore"):   # Accelerate BLAS emits spurious matmul warnings on macOS
        for _ in range(iterations):
            p = 1 / (1 + np.exp(-z @ weights))
            gradient = z.T @ (p - y) + l2_penalty * np.r_[weights[:-1], 0]
            hessian = (z * (p * (1 - p))[:, None]).T @ z + l2_penalty * np.diag(np.r_[np.ones(z.shape[1] - 1), 0])
            step = np.linalg.solve(hessian, gradient)
            weights -= step
            if np.abs(step).max() < 1e-10:
                break
    if not np.isfinite(weights).all():
        raise ValueError("logistic fusion did not converge")
    return {"mean": mean.tolist(), "std": std.tolist(), "weights": weights.tolist()}


def apply_logistic(model, x):
    x = (np.asarray(x, np.float64) - model["mean"]) / model["std"]
    with np.errstate(all="ignore"):
        out = np.c_[x, np.ones(len(x))] @ np.asarray(model["weights"])
    if not np.isfinite(out).all():
        raise ValueError("non-finite fused score")
    return out


def fusion(args, log):
    proto = Protocol.load(_outside(args.protocol))
    trials = proto.trials("validation")
    cosine = json.loads(args.scores.read_text())["scores"]["validation"]
    sift = json.loads(args.sift.read_text())["scores"]["validation"]
    pairs = [f"{trial.left}|{trial.right}" for trial in trials]
    x = np.array([[cosine[pair], sift[pair]] for pair in pairs])
    y = np.array([trial.same for trial in trials], bool)
    keep = np.array([not trial.near_duplicate for trial in trials])
    # Dog-disjoint two-fold inside validation to estimate the gain honestly.
    halves = rank_dogs(proto.cohorts["validation"], f"{proto.settings.seed}\0fusion-folds")
    fold_a = set(halves[: len(halves) // 2])
    left_in_a = np.array([trial.dog_a in fold_a for trial in trials])
    right_in_a = np.array([trial.dog_b in fold_a for trial in trials])
    # A pair belongs to a fold only when both dogs do; impostor pairs that straddle
    # the halves are left out of both fitting and evaluation, so the folds share
    # no dog or photo.
    within = left_in_a == right_in_a
    fused = np.full(len(trials), np.nan)
    for fold in (True, False):
        train_mask = within & (left_in_a == fold)
        eval_mask = within & (left_in_a != fold)
        model = fit_logistic(x[train_mask], y[train_mask])
        fused[eval_mask] = apply_logistic(model, x[eval_mask])
    rows = {}
    for name, scores, mask in (("cosine_only", x[:, 0], np.ones(len(trials), bool)),
                               ("sift_only", x[:, 1], np.ones(len(trials), bool)),
                               ("cosine_only_within_folds", x[:, 0], within),
                               ("fused_two_fold", fused, within)):
        rows[name] = {"all_genuine": quick_metrics(scores[mask], y[mask]).row(),
                      "exclude_near_duplicate_genuine": quick_metrics(scores[mask & keep], y[mask & keep]).row()}
        log(f"{name}: {rows[name]['exclude_near_duplicate_genuine']}")
    final = fit_logistic(x, y)
    write_private_json(args.out, {"stage": "fusion", "cohort": "validation", "rows": rows,
                                  "final_model_fit_on_all_validation": final,
                                  "features": ["cosine", "sift"],
                                  "folds": "dog-disjoint halves of validation; both dogs of a pair in the same half",
                                  "cross_fold_pairs_omitted": int((~within).sum())})
    return 0


def run(args, log):
    return {"sweep-frozen": sweep_frozen, "train-head": train_head, "sift": sift_scores, "fusion": fusion}[args.command](args, log)

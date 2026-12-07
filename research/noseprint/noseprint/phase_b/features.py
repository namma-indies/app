"""Frozen-backbone feature extraction into a private cache. Never commits features.

A FeatureSpec fully names one deterministic view of every crop: backbone,
input size, resize mode, colour treatment and horizontal flip. The cache file
holds, per crop, three raw poolings (CLS or global average, mean patch, GeM
patch) so pooling and test-time augmentation can be compared without
re-running the backbone.
"""

import hashlib
import json
from dataclasses import asdict, dataclass
from pathlib import Path

import cv2
import numpy as np

IMAGENET_MEAN = np.array([0.485, 0.456, 0.406], np.float32)
IMAGENET_STD = np.array([0.229, 0.224, 0.225], np.float32)
CLIP_MEAN = np.array([0.48145466, 0.4578275, 0.40821073], np.float32)
CLIP_STD = np.array([0.26862954, 0.26130258, 0.27577711], np.float32)
POOLINGS = ("cls", "mean", "gem")

# Every backbone that may be loaded, with its weight licence. Anything else is refused.
BACKBONES = {
    "vit_small_patch14_dinov2.lvd142m": {"licence": "Apache-2.0", "family": "vit", "norm": "imagenet"},
    "vit_base_patch14_dinov2.lvd142m": {"licence": "Apache-2.0", "family": "vit", "norm": "imagenet"},
    "vit_large_patch14_dinov2.lvd142m": {"licence": "Apache-2.0", "family": "vit", "norm": "imagenet"},
    "vit_small_patch14_reg4_dinov2.lvd142m": {"licence": "Apache-2.0", "family": "vit", "norm": "imagenet"},
    "vit_base_patch14_reg4_dinov2.lvd142m": {"licence": "Apache-2.0", "family": "vit", "norm": "imagenet"},
    "vit_base_patch16_clip_224.openai": {"licence": "MIT", "family": "vit", "norm": "clip"},
    "convnext_base.fb_in22k_ft_in1k": {"licence": "Apache-2.0", "family": "cnn", "norm": "imagenet"},
    "resnest50d.in1k": {"licence": "Apache-2.0", "family": "cnn", "norm": "imagenet"},
    "resnest101e.in1k": {"licence": "Apache-2.0", "family": "cnn", "norm": "imagenet"},
}


@dataclass(frozen=True)
class FeatureSpec:
    backbone: str
    size: int = 224
    resize: str = "full"       # full: whole crop to size x size; center: Phase A shorter-side/centre crop
    color: str = "rgb"         # rgb | gray | clahe | gray_clahe
    flip: bool = False
    checkpoint: str = ""       # sha256 of fine-tuned weights, empty for ImageNet/DINO weights

    def __post_init__(self):
        if self.backbone not in BACKBONES:
            raise ValueError(f"backbone {self.backbone!r} is not on the licence-reviewed list")
        if self.resize not in ("full", "center") or self.color not in ("rgb", "gray", "clahe", "gray_clahe"):
            raise ValueError("unknown resize or colour mode")
        if self.size < 32 or self.size % 2:
            raise ValueError("size must be an even number of pixels")

    @property
    def cache_id(self):
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()[:20]


def colour_transform(bgr, mode):
    if mode == "rgb":
        return cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    if mode == "gray":
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    if mode == "gray_clahe":
        gray = clahe.apply(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY))
        return cv2.cvtColor(gray, cv2.COLOR_GRAY2RGB)
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    lab[:, :, 0] = clahe.apply(lab[:, :, 0])
    return cv2.cvtColor(cv2.cvtColor(lab, cv2.COLOR_LAB2BGR), cv2.COLOR_BGR2RGB)


def resize_crop(rgb, size, mode):
    height, width = rgb.shape[:2]
    if mode == "full":
        interpolation = cv2.INTER_AREA if max(height, width) > size else cv2.INTER_CUBIC
        return cv2.resize(rgb, (size, size), interpolation=interpolation)
    shorter = int(round(size * 256 / 224))
    scale = shorter / min(height, width)
    resized = cv2.resize(rgb, (max(shorter, int(width * scale)), max(shorter, int(height * scale))),
                         interpolation=cv2.INTER_CUBIC)
    y, x = (resized.shape[0] - size) // 2, (resized.shape[1] - size) // 2
    return resized[y:y + size, x:x + size]


def preprocess(bgr, spec: FeatureSpec):
    """BGR uint8 crop -> float32 CHW normalised tensor input for the backbone."""
    rgb = resize_crop(colour_transform(bgr, spec.color), spec.size, spec.resize)
    if spec.flip:
        rgb = rgb[:, ::-1]
    mean, std = (CLIP_MEAN, CLIP_STD) if BACKBONES[spec.backbone]["norm"] == "clip" else (IMAGENET_MEAN, IMAGENET_STD)
    pixels = (rgb.astype(np.float32) / np.float32(255) - mean) / std
    return np.ascontiguousarray(pixels.transpose(2, 0, 1))


def pool_tokens(tokens, num_prefix, family):
    """Return [B, 3, D] raw poolings: cls/GAP, mean patch, GeM(p=3) patch."""
    import torch
    if family == "cnn":
        flat = tokens.flatten(2).transpose(1, 2)          # [B, HW, C]
        prefix = flat.mean(1)
        patches = flat
    else:
        prefix = tokens[:, 0]
        patches = tokens[:, num_prefix:]
    mean = patches.mean(1)
    gem = patches.clamp(min=1e-6).pow(3).mean(1).pow(1 / 3)
    return torch.stack([prefix, mean, gem], 1)


def pick_device(preferred=None):
    import torch
    if preferred:
        return torch.device(preferred)
    if torch.backends.mps.is_available():
        return torch.device("mps")
    if torch.cuda.is_available():
        return torch.device("cuda")
    return torch.device("cpu")


def load_backbone(spec: FeatureSpec, *, pretrained=True, checkpoint_path: Path | None = None):
    """Frozen timm backbone, or the EmbeddingModel of a hash-pinned fine-tuned checkpoint."""
    if spec.checkpoint:
        if checkpoint_path is None:
            raise ValueError("spec names a fine-tuned checkpoint but none was supplied")
        from .train import load_checkpoint_model
        model = load_checkpoint_model(checkpoint_path, spec.checkpoint)
        trained = model.config
        if (trained.backbone, trained.size, trained.color) != (spec.backbone, spec.size, spec.color):
            raise ValueError("feature spec backbone/size/colour differ from the checkpoint's training configuration")
        return model
    if checkpoint_path is not None:
        raise ValueError("a checkpoint was supplied but the spec has no checkpoint hash")
    import timm
    info = BACKBONES[spec.backbone]
    kwargs = {"img_size": spec.size} if info["family"] == "vit" else {}
    return timm.create_model(spec.backbone, pretrained=pretrained, num_classes=0, **kwargs).eval()


class FeatureCache:
    """One .npz per spec: float16 [N, 3, D] plus the crop key order and digests."""

    def __init__(self, directory: Path):
        self.directory = Path(directory)
        if not self.directory.is_dir():
            raise ValueError("feature cache directory must exist outside the checkout")

    def path(self, spec: FeatureSpec):
        return self.directory / f"{spec.cache_id}.npz"

    def has(self, spec):
        return self.path(spec).is_file()

    def keys(self, spec: FeatureSpec):
        """Crop keys present in the cache file for `spec` (empty when absent)."""
        if not self.has(spec):
            return []
        with np.load(self.path(spec), allow_pickle=False) as arrays:
            return [str(key) for key in arrays["keys"]]

    def missing(self, spec: FeatureSpec, keys):
        """Requested keys with no cached row, in request order."""
        cached = set(self.keys(spec))
        return [key for key in keys if key not in cached]

    def covers(self, spec: FeatureSpec, keys):
        return self.has(spec) and not self.missing(spec, keys)

    def load(self, spec: FeatureSpec):
        with np.load(self.path(spec), allow_pickle=False) as arrays:
            keys = [str(key) for key in arrays["keys"]]
            features = arrays["features"].astype(np.float32)
        return keys, features

    def save(self, spec: FeatureSpec, keys, features, meta):
        if features.shape[0] != len(keys) or features.ndim != 3 or features.shape[1] != len(POOLINGS):
            raise ValueError("features must be [N, 3, D] aligned with keys")
        path = self.path(spec)
        if path.exists():
            raise ValueError("refusing to overwrite an existing feature cache file")
        tmp = path.with_suffix(".tmp.npz")
        with open(tmp, "wb") as output:
            np.savez_compressed(output, keys=np.array(keys), features=features.astype(np.float16))
        tmp.chmod(0o600)
        tmp.rename(path)
        self._write_meta(spec, meta)

    def extend(self, spec: FeatureSpec, keys, features, meta):
        """Append rows for keys not yet cached; existing rows are kept byte for byte."""
        if not self.has(spec):
            raise ValueError("nothing to extend; use save")
        cached_keys, cached = self.load(spec)
        new = [i for i, key in enumerate(keys) if key not in set(cached_keys)]
        if len(new) != len(keys):
            raise ValueError("extend was given keys that are already cached")
        if features.shape[0] != len(keys) or features.ndim != 3 or features.shape[1:] != cached.shape[1:]:
            raise ValueError("features must be [N, 3, D] aligned with keys and the cached width")
        path = self.path(spec)
        tmp = path.with_suffix(".tmp.npz")
        with open(tmp, "wb") as output:
            np.savez_compressed(output, keys=np.array(cached_keys + list(keys)),
                                features=np.concatenate([cached.astype(np.float16), features.astype(np.float16)]))
        tmp.chmod(0o600)
        tmp.rename(path)
        self._write_meta(spec, {**meta, "count": len(cached_keys) + len(keys)})

    def _write_meta(self, spec, meta):
        write_meta = self.path(spec).with_suffix(".json")
        write_meta.write_text(json.dumps({"spec": asdict(spec), **meta}, indent=1, sort_keys=True) + "\n")
        write_meta.chmod(0o600)


def extract(spec: FeatureSpec, crops: dict, keys, cache: FeatureCache, *, model=None, device=None,
            batch_size=32, checkpoint_path=None, progress=lambda message: None):
    """Run the backbone over `keys` (crop key -> path/digest dict) and cache the result.

    A cache file that already holds every requested key is returned as is; one
    that holds only some of them is extended with the missing crops, so a cohort
    extracted later cannot be silently skipped.
    """
    keys = list(keys)
    missing = cache.missing(spec, keys) if cache.has(spec) else keys
    if not missing:
        return cache.load(spec)
    device = pick_device(device)
    model = model or load_backbone(spec, checkpoint_path=checkpoint_path)
    features = _embed(spec, crops, missing, model, device, batch_size, progress)
    meta = {"licence": BACKBONES[spec.backbone]["licence"], "device": str(device), "count": len(missing),
            "columns": "cls/mean/gem for frozen backbones; post-neck/pre-neck/post-neck for checkpoints"}
    if cache.has(spec):
        progress(f"{spec.cache_id}: extending the cache with {len(missing)} missing crops")
        cache.extend(spec, missing, features, meta)
        return cache.load(spec)
    cache.save(spec, missing, features, meta)
    return list(missing), features.astype(np.float32)


def embed_batch(spec, images, model, device):
    """Backbone features [N, 3, D] for a list of BGR uint8 crops, on `device`."""
    import torch
    family = BACKBONES[spec.backbone]["family"]
    if hasattr(model, "embed"):
        model.module.to(device).eval()
        embed = model.embed
    else:
        model.to(device).eval()
        num_prefix = getattr(model, "num_prefix_tokens", 1)
        embed = lambda tensor: pool_tokens(model.forward_features(tensor), num_prefix, family)
    tensor = torch.from_numpy(np.stack([preprocess(image, spec) for image in images])).to(device)
    with torch.inference_mode():
        features = embed(tensor).float().cpu().numpy()
    if not np.isfinite(features).all():
        raise ValueError("non-finite features")
    return features


def _embed(spec, crops, keys, model, device, batch_size, progress):
    from ..capture import read_image
    from ..dataset import pixel_digest
    output, done = [], 0
    for start in range(0, len(keys), batch_size):
        batch_keys = keys[start:start + batch_size]
        images = []
        for key in batch_keys:
            image = read_image(Path(crops[key]["path"]))
            if image is None or pixel_digest(image) != crops[key]["digest"]:
                raise ValueError(f"crop {key} changed since the protocol was frozen")
            images.append(image)
        output.append(embed_batch(spec, images, model, device))
        done += len(batch_keys)
        if done % (batch_size * 50) == 0 or done == len(keys):
            progress(f"{spec.backbone} {spec.cache_id}: {done}/{len(keys)}")
    return np.concatenate(output)

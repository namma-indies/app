"""Human nose localization/occlusion review plus automated pixel-quality gates.

A box is an annotation, not evidence from an anatomical detector. In particular,
sharp fur, a finger, or a dark ellipse cannot establish that a nose is visible.
The reviewer must inspect the original, without consulting matching scores.
"""

from dataclasses import asdict, dataclass, field
from pathlib import Path

import cv2
import numpy as np


@dataclass(frozen=True)
class QualityConfig:
    # Pilot hypotheses, deliberately recorded in every evaluation report.
    min_width: int = 400
    min_height: int = 240
    sharpness_width: int = 400
    min_laplacian_variance: float = 60.0
    max_highlight_fraction: float = 0.15
    max_shadow_fraction: float = 0.60

    def __post_init__(self):
        if min(self.min_width, self.min_height, self.sharpness_width) <= 0:
            raise ValueError("quality dimensions must be positive")
        if not np.isfinite(self.min_laplacian_variance) or self.min_laplacian_variance < 0:
            raise ValueError("sharpness threshold must be finite and nonnegative")
        for value in (self.max_highlight_fraction, self.max_shadow_fraction):
            if not np.isfinite(value) or not 0 <= value <= 1:
                raise ValueError("exposure fractions must be in [0, 1]")


@dataclass
class CaptureResult:
    reasons: list[str] = field(default_factory=list)
    metrics: dict = field(default_factory=dict)
    bbox: list[int] | None = None
    crop: np.ndarray | None = field(default=None, repr=False)

    @property
    def accepted(self):
        return not self.reasons

    def report(self):
        return {
            "accepted": self.accepted,
            "reasons": self.reasons,
            "metrics": self.metrics,
            "bbox_xywh": self.bbox,
            "localization": "human_bbox_v1",
            "occlusion_check": "required_human_review_v1",
        }


def read_image(path: Path) -> np.ndarray | None:
    """Decode BGR uint8, applying EXIF orientation as OpenCV normally does."""
    try:
        return cv2.imread(str(path), cv2.IMREAD_COLOR)
    except (OSError, cv2.error):
        return None


def check_capture(image, annotation, config=QualityConfig()) -> CaptureResult:
    result = CaptureResult()
    if image is None or image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
        result.reasons.append("unreadable_image")
        return result
    if not isinstance(annotation, dict):
        result.reasons.append("missing_annotation")
        return result
    if annotation.get("nose_confirmed") is not True:
        result.reasons.append("nose_not_confirmed")
    occlusion = annotation.get("occlusion")
    if occlusion == "occluded":
        result.reasons.append("occluded")
    elif occlusion != "clear":
        result.reasons.append("occlusion_not_reviewed")

    box = annotation.get("bbox_xywh")
    if not isinstance(box, list) or len(box) != 4 or any(type(v) is not int for v in box):
        result.reasons.append("missing_or_invalid_nose_box")
        return result
    x, y, width, height = box
    image_height, image_width = image.shape[:2]
    if min(x, y) < 0 or min(width, height) <= 0 or x + width > image_width or y + height > image_height:
        result.reasons.append("nose_box_out_of_bounds")
        return result
    result.bbox = box
    crop = image[y:y + height, x:x + width].copy()
    measurements = check_crop_pixels(crop, config)
    result.metrics.update(measurements["metrics"])
    result.reasons.extend(measurements["reasons"])
    if result.accepted:
        result.crop = crop
    return result


def check_crop_pixels(crop, config=QualityConfig()):
    """Pixel gates only: does not establish anatomy, localization or occlusion."""
    reasons = []
    height, width = crop.shape[:2]
    if width < config.min_width or height < config.min_height:
        reasons.append("nose_too_small")
    # Do not magnify an already too-small crop, or allocate a huge tall image.
    normalized_width = min(width, config.sharpness_width)
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    normalized = cv2.resize(gray, (normalized_width,
        max(1, round(height * normalized_width / width))), interpolation=cv2.INTER_AREA)
    sharpness = float(cv2.Laplacian(normalized, cv2.CV_64F).var())
    highlights = float(np.mean(gray >= 250))
    shadows = float(np.mean(gray <= 5))
    metrics = {"native_width": width, "native_height": height, "laplacian_variance": sharpness,
               "highlight_fraction": highlights, "shadow_fraction": shadows}
    if sharpness < config.min_laplacian_variance:
        reasons.append("blurry_or_textureless")
    if highlights > config.max_highlight_fraction:
        reasons.append("glare_or_overexposed")
    if shadows > config.max_shadow_fraction:
        reasons.append("underexposed")
    return {"accepted": not reasons, "reasons": reasons, "metrics": metrics}


def quality_identity(config):
    return {"recipe": "human-roi-quality-v1", "config": asdict(config),
            "localization": "human_bbox_v1", "occlusion": "required_human_review_v1"}

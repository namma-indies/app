"""Permissive, frozen baselines. Higher scores mean more similar."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np


DINO_REVISION = "7a5e61628117b5a8bd6f5e2b2385b76da1b4582e"
DINO_SHA256 = "4df36ef0716a8f17d984fc7546a3a5d670fda6911eb298592250cb9e26756063"


@dataclass
class SiftFeatures:
    points: np.ndarray
    descriptors: np.ndarray


class SiftMatcher:
    """Mutual Lowe-ratio correspondences, RANSAC geometry, coverage safeguard."""

    identity = {
        "recipe": "sift-mutual-ransac-v1", "license": "Apache-2.0",
        "max_side": 512, "nfeatures": 1200, "ratio": 0.75,
        "reprojection_px": 3.0, "min_inliers": 8, "min_hull_fraction": 0.02,
        "score": "inliers / sqrt(keypoints_left * keypoints_right)",
        "descriptor_storage": "OpenCV uint8 SIFT descriptors (same quantized features)",
    }

    def describe(self, crop):
        height, width = crop.shape[:2]
        scale = 512 / max(height, width)
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        gray = cv2.resize(gray, (max(1, round(width * scale)), max(1, round(height * scale))),
                          interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
        keypoints, descriptors = cv2.SIFT_create(1200, 3, 0.04, 10, 1.6, cv2.CV_8U).detectAndCompute(gray, None)
        if descriptors is None:
            return SiftFeatures(np.empty((0, 2), np.float32), np.empty((0, 128), np.uint8))
        points = np.array([keypoint.pt for keypoint in keypoints], dtype=np.float32)
        # Keep coordinates in the resized image; normalize only the coverage test.
        return SiftFeatures(points / np.array([gray.shape[1], gray.shape[0]], np.float32), descriptors)

    @staticmethod
    def _ratio_matches(left, right):
        matches = cv2.BFMatcher(cv2.NORM_L2).knnMatch(left, right, k=2)
        return {(pair[0].queryIdx, pair[0].trainIdx) for pair in matches
                if len(pair) == 2 and pair[0].distance < 0.75 * pair[1].distance}

    def compare(self, left, right):
        if min(len(left.points), len(right.points)) < 8:
            return 0.0
        forward = self._ratio_matches(left.descriptors, right.descriptors)
        backward = self._ratio_matches(right.descriptors, left.descriptors)
        mutual = sorted((a, b) for a, b in forward if (b, a) in backward)
        if len(mutual) < 8:
            return 0.0
        source = np.array([left.points[a] for a, _ in mutual], np.float32)
        target = np.array([right.points[b] for _, b in mutual], np.float32)
        cv2.setRNGSeed(236)
        # Coordinates are fractions of image size, so 3/512 is ~3 px.
        matrix, mask = cv2.findHomography(source, target, cv2.RANSAC, 3 / 512,
                                        maxIters=2000, confidence=0.995)
        if matrix is None or mask is None or not np.isfinite(matrix).all():
            return 0.0
        inliers = mask.ravel().astype(bool)
        count = int(inliers.sum())
        if count < 8:
            return 0.0
        for points in (source[inliers], target[inliers]):
            if cv2.contourArea(cv2.convexHull(points)) < 0.02:
                return 0.0
        return float(count / np.sqrt(len(left.points) * len(right.points)))


def preprocess_dinov2(crop):
    """BGR -> RGB; shorter side 256, centre 224; float32 ImageNet normalization.

    OpenCV bicubic is part of this recipe, not claimed bit-identical to PIL.
    """
    height, width = crop.shape[:2]
    scale = 256 / min(height, width)
    rgb = cv2.cvtColor(crop, cv2.COLOR_BGR2RGB)
    rgb = cv2.resize(rgb, (max(256, int(width * scale)), max(256, int(height * scale))),
                     interpolation=cv2.INTER_CUBIC)
    y, x = (rgb.shape[0] - 224) // 2, (rgb.shape[1] - 224) // 2
    pixels = rgb[y:y + 224, x:x + 224].astype(np.float32) / np.float32(255)
    pixels = (pixels - np.array([0.485, 0.456, 0.406], np.float32)) / np.array([0.229, 0.224, 0.225], np.float32)
    return np.ascontiguousarray(pixels.transpose(2, 0, 1)[None])


def normalize_embedding(output):
    vector = np.asarray(output, dtype=np.float32)
    if vector.shape != (1, 384) or not np.isfinite(vector).all():
        raise ValueError("DINOv2-small output must be a finite [1, 384] global embedding")
    vector = vector[0]
    norm = float(np.linalg.norm(vector))
    if norm <= 0 or not np.isfinite(norm):
        raise ValueError("DINOv2 returned a zero or invalid embedding")
    return vector / norm


class DinoV2Matcher:
    def __init__(self, weights: Path):
        digest = hashlib.sha256(weights.read_bytes()).hexdigest()
        if digest != DINO_SHA256:
            raise ValueError("ONNX checksum differs from the licensed, pinned DINOv2 export; see README")
        try:
            import onnxruntime as ort
        except ImportError as exc:
            raise ValueError("install requirements-dinov2.txt in the bench environment") from exc
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(weights), sess_options=options,
                                            providers=["CPUExecutionProvider"])
        inputs = self.session.get_inputs()
        outputs = self.session.get_outputs()
        if len(inputs) != 1 or inputs[0].name != "input" or inputs[0].type != "tensor(float)":
            raise ValueError("unexpected DINOv2 ONNX input contract")
        if not any(output.name == "output" for output in outputs):
            raise ValueError("unexpected DINOv2 ONNX output contract")
        self.identity = {"recipe": "dinov2-small-opencv-cls-v1", "license": "Apache-2.0",
            "model": "sefaburak/dinov2-small-onnx", "revision": DINO_REVISION,
            "weights_sha256": digest, "shorter_side": 256, "center_crop": 224,
            "interpolation": "OpenCV INTER_CUBIC", "normalization": "ImageNet RGB mean/std",
            "embedding": "L2-normalized global CLS, 384 dimensions", "score": "cosine"}

    def describe(self, crop):
        output = self.session.run(["output"], {"input": preprocess_dinov2(crop)})[0]
        return normalize_embedding(output)

    @staticmethod
    def compare(left, right):
        return float(np.clip(np.dot(left, right), -1, 1))

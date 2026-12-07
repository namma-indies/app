"""Turn cached features into pair scores and quick validation metrics.

Nothing here touches held-out pairs unless the caller passes them; the
held-out guard lives in heldout.py.
"""

from dataclasses import dataclass, field

import numpy as np

from ..metrics import TARGET_FMRS, roc_auc, roc_curve
from .features import POOLINGS


def l2(matrix):
    matrix = np.asarray(matrix, np.float32)
    norms = np.linalg.norm(matrix, axis=-1, keepdims=True)
    if not np.isfinite(norms).all() or (norms <= 0).any():
        raise ValueError("zero or non-finite embedding")
    return matrix / norms


@dataclass
class Whitening:
    """PCA whitening fitted on train-dog embeddings only; optional dimension cut."""
    mean: np.ndarray
    projection: np.ndarray

    @classmethod
    def fit(cls, matrix, *, dims=None, shrink=1e-3):
        matrix = np.asarray(matrix, np.float64)
        mean = matrix.mean(0)
        centred = matrix - mean
        with np.errstate(all="ignore"):   # Accelerate BLAS emits spurious matmul warnings on macOS
            cov = centred.T @ centred / max(len(matrix) - 1, 1)
        if not np.isfinite(cov).all():
            raise ValueError("non-finite covariance")
        values, vectors = np.linalg.eigh(cov)
        order = np.argsort(values)[::-1]
        values, vectors = values[order], vectors[:, order]
        if dims:
            values, vectors = values[:dims], vectors[:, :dims]
        projection = vectors / np.sqrt(values + shrink * values.max())
        return cls(mean.astype(np.float32), projection.astype(np.float32))

    def apply(self, matrix):
        with np.errstate(all="ignore"):
            out = (np.asarray(matrix, np.float32) - self.mean) @ self.projection
        if not np.isfinite(out).all():
            raise ValueError("non-finite whitened embedding")
        return out

    def state(self):
        return {"mean": self.mean, "projection": self.projection}


def assemble(cache, specs, keys, pooling, *, concat=False):
    """Average (test-time augmentation) or concatenate L2-normalised poolings across specs."""
    if pooling not in POOLINGS:
        raise ValueError("unknown pooling")
    column = POOLINGS.index(pooling)
    parts = []
    for spec in specs:
        cached_keys, features = cache.load(spec)
        index = {key: i for i, key in enumerate(cached_keys)}
        absent = [key for key in keys if key not in index]
        if absent:
            raise ValueError(f"{len(absent)} requested crops are not in the feature cache for {spec.cache_id}; extract them first")
        rows = [index[key] for key in keys]
        parts.append(l2(features[rows, column]))
    if concat:
        return l2(np.concatenate(parts, axis=1))
    return l2(np.mean(parts, axis=0))


def cosine_scores(embeddings: dict, trials):
    left = np.stack([embeddings[trial.left] for trial in trials])
    right = np.stack([embeddings[trial.right] for trial in trials])
    return np.clip(np.einsum("ij,ij->i", left, right), -1, 1).astype(np.float64)


@dataclass
class QuickMetrics:
    auc: float
    fnmr: dict = field(default_factory=dict)
    genuine: int = 0
    impostor: int = 0

    def row(self):
        return {"auc": self.auc, **{f"fnmr@{target:g}": self.fnmr[target] for target in TARGET_FMRS},
                "genuine": self.genuine, "impostor": self.impostor}

    @property
    def key(self):
        """Selection order: lowest FNMR at 1e-3, then at 1e-2, then highest AUC."""
        return (self.fnmr[1e-3], self.fnmr[1e-2], -self.auc)


def quick_metrics(scores, labels):
    scores, labels = np.asarray(scores, np.float64), np.asarray(labels, bool)
    curve = roc_curve(scores, labels)
    if curve is None:
        raise ValueError("need both genuine and impostor pairs")
    fpr, tpr, _ = curve
    fnmr = {}
    for target in TARGET_FMRS:
        eligible = np.flatnonzero(fpr <= target)
        fnmr[target] = float(1 - tpr[eligible].max())
    return QuickMetrics(float(roc_auc(scores, labels)), fnmr, int(labels.sum()), int((~labels).sum()))


def evaluate_trials(scores, trials):
    """Metrics for all genuine pairs and with near-duplicate genuine pairs excluded."""
    labels = np.array([trial.same for trial in trials], bool)
    keep = np.array([not trial.near_duplicate for trial in trials], bool)
    return {"all_genuine": quick_metrics(scores, labels),
            "exclude_near_duplicate_genuine": quick_metrics(scores[keep], labels[keep])}

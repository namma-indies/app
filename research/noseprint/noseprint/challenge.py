"""Read local challenge data, never code/weights; no downloads or training.

This is an explicitly unreviewed, pre-cropped image benchmark. It cannot
measure an original capture session's failure rate or invent session labels.
"""

import csv
import hashlib
import importlib.metadata
import itertools
import math
import os
import tempfile
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path, PurePosixPath

import cv2
import numpy as np

from .capture import QualityConfig, check_crop_pixels, quality_identity, read_image
from .dataset import IMAGE_SUFFIXES, pixel_digest
from .matchers import SiftFeatures
from .metrics import verification_report
from .uncertainty import add_cluster_intervals


@dataclass
class ListedPair:
    left: Path
    right: Path
    same: bool | None


def _local_image(root, relative):
    pure = PurePosixPath(relative)
    if pure.is_absolute() or ".." in pure.parts or "\\" in relative or not pure.parts:
        raise ValueError("pair paths must stay beneath their image directory")
    path = root.joinpath(*pure.parts)
    if not path.resolve().is_relative_to(root.resolve()) or path.is_symlink() or not path.is_file():
        raise ValueError("pair list references a missing, symlinked or escaping image")
    if path.suffix.lower() not in IMAGE_SUFFIXES:
        raise ValueError("pair lists may reference images only")
    return path


def load_pair_list(path: Path, image_root: Path, *, require_labels=False):
    """Challenge imageA,imageB[,label] CSV. Missing labels stay unknown."""
    pairs, seen = [], set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.DictReader(source)
        names = reader.fieldnames or []
        folded = {name.lower(): name for name in names}
        if len(folded) != len(names):
            raise ValueError("duplicate pair CSV columns")
        left_name = next((folded[key] for key in ("imagea", "image1", "left") if key in folded), None)
        right_name = next((folded[key] for key in ("imageb", "image2", "right") if key in folded), None)
        label_name = next((folded[key] for key in ("label", "same", "target") if key in folded), None)
        if not left_name or not right_name or (require_labels and not label_name):
            raise ValueError("pair CSV needs imageA,imageB and an explicit label column for metrics")
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError("malformed pair CSV row")
            left = _local_image(image_root, row[left_name])
            right = _local_image(image_root, row[right_name])
            key = tuple(sorted((str(left.resolve()), str(right.resolve()))))
            if left.resolve() == right.resolve() or key in seen:
                raise ValueError("self-pair or repeated unordered pair in CSV")
            seen.add(key)
            label = row[label_name].strip() if label_name else ""
            if label not in ("", "0", "1") or (require_labels and not label):
                raise ValueError("pair labels must be 1=same, 0=different; predictions are not labels")
            pairs.append(ListedPair(left, right, label == "1" if label else None))
    return pairs


def load_training_identities(root: Path):
    """Read exported dir_train/identity/photo.jpg; collapse paired -0 aliases.

    A sibling foo-0.jpg and foo.jpg are two exports of one named source, not
    independently captured genuine evidence. Keep foo.jpg. This is a stated
    convention of this adapter, not a claim about unknown capture dates.
    """
    if not root.is_dir() or root.is_symlink():
        raise ValueError("training root must be a real identity-folder directory")
    groups, total_files, aliases = {}, 0, 0
    for directory in sorted(root.iterdir()):
        if directory.name.startswith(".") or not directory.is_dir():
            continue
        if directory.is_symlink():
            raise ValueError("identity directory must not be a symlink")
        images = []
        for path in sorted(directory.iterdir()):
            if path.suffix.lower() not in IMAGE_SUFFIXES or path.name.startswith("."):
                continue
            if path.is_symlink() or not path.is_file():
                raise ValueError("training images must be regular files")
            total_files += 1
            if path.stem.endswith("-0") and path.with_name(path.stem[:-2] + path.suffix).is_file():
                aliases += 1
                continue
            images.append(path)
        if images:
            groups[directory.name] = images
    if len(groups) < 4:
        raise ValueError("at least four training identities are needed for disjoint calibration/test cohorts")
    return groups, {"input_identities": len(groups), "input_images": total_files,
                    "excluded_paired_export_aliases": aliases,
                    "canonical_images": sum(map(len, groups.values()))}


def perceptual_hash(image):
    """64-bit DCT pHash; DC excluded from median and fixed to zero."""
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA).astype(np.float32)
    low = cv2.dct(small)[:8, :8].ravel()
    bits = low > np.median(low[1:])
    bits[0] = False
    return sum(int(bit) << index for index, bit in enumerate(bits))


@dataclass
class Crop:
    path: Path
    key: str
    dog: str
    digest: str | None
    phash: int | None
    quality: dict


@dataclass
class Trial:
    left: str
    right: str
    dog_a: str
    dog_b: str
    same: bool
    near_duplicate: bool = False


@dataclass
class ScoredTrial:
    score: float
    same: bool
    dog_a: str
    dog_b: str
    near_duplicate: bool
    pixel_pass: bool


def _distribution(values):
    if not values:
        return None
    points = np.percentile(values, [0, 5, 25, 50, 75, 95, 100])
    return dict(zip(("min", "p05", "p25", "median", "p75", "p95", "max"), map(float, points)))


def _inventory(groups, config, threshold, progress):
    crops, by_digest, widths, heights = {}, defaultdict(set), [], []
    for dog, paths in groups.items():
        for path in paths:
            image = read_image(path)
            if image is None:
                quality = {"accepted": False, "reasons": ["unreadable_image"], "metrics": {}}
                digest, phash = None, None
            else:
                quality = check_crop_pixels(image, config)
                digest, phash = pixel_digest(image), perceptual_hash(image)
                by_digest[digest].add(dog)
                heights.append(image.shape[0])
                widths.append(image.shape[1])
            key = f"{dog}/{path.name}"
            crops[key] = Crop(path, key, dog, digest, phash, quality)
            if len(crops) % 1000 == 0:
                progress(f"Inventoried {len(crops)} canonical crops")
    conflicts = set().union(*(dogs for dogs in by_digest.values() if len(dogs) > 1))
    # Quarantine inconsistent identity labels; do not relabel a copied photo.
    eligible = {dog: [crops[f"{dog}/{path.name}"] for path in paths
                     if crops[f"{dog}/{path.name}"].digest is not None]
                for dog, paths in groups.items() if dog not in conflicts}
    eligible = {dog: images for dog, images in eligible.items() if len(images) >= 2}
    near_count, genuine_count, burst_like = 0, 0, 0
    for images in eligible.values():
        connected = {0}
        edges = []
        for i, j in itertools.combinations(range(len(images)), 2):
            genuine_count += 1
            near = (images[i].phash ^ images[j].phash).bit_count() <= threshold
            if near:
                near_count += 1
                edges.append((i, j))
        changed = True
        while changed:
            changed = False
            for i, j in edges:
                if (i in connected) != (j in connected):
                    connected.update((i, j))
                    changed = True
        burst_like += len(connected) == len(images)
    rejected = sum(not crop.quality["accepted"] for crop in crops.values())
    summary = {
        "canonical_images": len(crops), "readable_images": len(widths),
        "eligible_identities": len(eligible), "quarantined_cross_identity_exact_copy_dogs": len(conflicts),
        "identities_with_fewer_than_two_readable_crops": sum(dog not in conflicts and dog not in eligible for dog in groups),
        "resolution_pixels": {"width": _distribution(widths), "height": _distribution(heights)},
        "failure_to_capture_rate": None,
        "ftc_unavailable_reason": "Pre-cropped release has no original attempts, session boundaries or occlusion review.",
        "pixel_gate_failure_proxy": rejected / len(crops) if crops else None,
        "pixel_gate_rejected_images": rejected,
        "pixel_rejection_reasons": dict(Counter(reason for crop in crops.values() for reason in crop.quality["reasons"])),
        "near_duplicate_check": {"method": "64-bit DCT pHash, DC zero, Hamming distance <= threshold",
            "threshold_bits": threshold, "genuine_pairs": genuine_count, "near_duplicate_genuine_pairs": near_count,
            "burst_like_identities": int(burst_like), "eligible_identities": len(eligible),
            "interpretation": "All photos connected by near-duplicate edges; a burst-like warning, not known session metadata."},
    }
    return crops, eligible, summary


def sample_trials(groups, dogs, *, seed, impostor_ratio, near_threshold):
    if type(impostor_ratio) is not int or impostor_ratio < 1:
        raise ValueError("impostor ratio must be a positive integer")
    dogs = sorted(dog for dog in dogs if dog in groups)
    if len(dogs) < 2:
        return []
    genuine = [Trial(a.key, b.key, dog, dog, True, (a.phash ^ b.phash).bit_count() <= near_threshold)
               for dog in dogs for a, b in itertools.combinations(groups[dog], 2)]
    requested = len(genuine) * impostor_ratio
    counts = [len(groups[dog]) for dog in dogs]
    possible = (sum(counts) ** 2 - sum(count * count for count in counts)) // 2
    if requested > possible:
        raise ValueError("too few distinct impostor pairs for requested ratio; lower --impostor-ratio")
    rng = np.random.default_rng(seed)
    negative, seen = [], set()
    while len(negative) < requested:
        i = int(rng.integers(len(dogs)))
        j = int(rng.integers(len(dogs) - 1))
        j += j >= i
        dog_a, dog_b = dogs[i], dogs[j]
        a = groups[dog_a][int(rng.integers(len(groups[dog_a])))]
        b = groups[dog_b][int(rng.integers(len(groups[dog_b])))]
        key = tuple(sorted((a.key, b.key)))
        if key in seen:
            continue
        seen.add(key)
        negative.append(Trial(a.key, b.key, dog_a, dog_b, False))
    return genuine + negative


class FeatureStore:
    """Bounded RAM and private numeric scratch files; never stores images."""

    def __init__(self, directory, matcher, *, disk_budget):
        self.directory, self.matcher = directory, matcher
        self.disk_budget, self.bytes_written = disk_budget, 0
        self.lock = threading.Lock()

    def _path(self, key):
        return self.directory / (hashlib.sha256(key.encode()).hexdigest() + ".npz")

    def extract(self, crop):
        image = read_image(crop.path)
        if image is None or pixel_digest(image) != crop.digest:
            raise ValueError("image changed since inventory; freeze data before evaluation")
        feature = self.matcher.describe(image)
        arrays = {"points": feature.points, "descriptors": feature.descriptors} if isinstance(feature, SiftFeatures) else {"embedding": feature}
        path = self._path(crop.key)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as output:
            np.savez_compressed(output, **arrays)
        with self.lock:
            self.bytes_written += path.stat().st_size
            if self.bytes_written > self.disk_budget:
                raise ValueError("feature scratch data exceeds the remaining disk budget")

    @lru_cache(maxsize=128)
    def get(self, key):
        with np.load(self._path(key), allow_pickle=False) as arrays:
            if "embedding" in arrays:
                return arrays["embedding"]
            return SiftFeatures(arrays["points"], arrays["descriptors"])


def _trial_report(calibration, test, *, replicates, seed):
    report = verification_report([item.score for item in calibration], [item.same for item in calibration],
                                 [item.score for item in test], [item.same for item in test])
    return add_cluster_intervals(report, calibration, test, replicates=replicates, seed=seed)


def evaluate_training(root, matchers, config=QualityConfig(), *, seed=236, impostor_ratio=5,
                      near_threshold=6, bootstrap=300, workers=2, work_dir=None, progress=lambda message: None):
    repository = Path(__file__).resolve().parents[3]
    if root.resolve().is_relative_to(repository):
        raise ValueError("challenge data must stay outside the git checkout")
    if not 0 <= near_threshold <= 63 or not 1 <= workers <= 8 or bootstrap < 20:
        raise ValueError("near threshold must be 0..63, workers 1..8, bootstrap >=20")
    groups, source_counts = load_training_identities(root)
    ranked = sorted(groups, key=lambda dog: hashlib.sha256(f"{seed}\0{dog}".encode()).digest())
    midpoint = len(ranked) // 2
    partitions = {"calibration": sorted(ranked[:midpoint]), "test": sorted(ranked[midpoint:])}
    crops, eligible, inventory = _inventory(groups, config, near_threshold, progress)
    trials = {name: sample_trials(eligible, dogs, seed=seed + index,
                                 impostor_ratio=impostor_ratio, near_threshold=near_threshold)
              for index, (name, dogs) in enumerate(partitions.items())}
    report = {
        "schema_version": 1, "protocol": "challenge_training_identity_holdout_v1",
        "data_licence": "unconfirmed; separately authorized internal evaluation only; no redistribution or shipping training",
        "source": source_counts, "inventory": inventory, "quality": quality_identity(config),
        "split": {"seed": seed, "calibration_identities": len(partitions["calibration"]),
                  "test_identities": len(partitions["test"]), "impostor_ratio": impostor_ratio,
                  "negative_sampling": "uniform dog pairs, uniform photo within each dog, unique unordered image pairs",
                  "cohort_sha256": {name: hashlib.sha256("\n".join(dogs).encode()).hexdigest() for name, dogs in partitions.items()},
                  "sampling_seeds": {"calibration": seed, "test": seed + 1}},
        "matchers": {},
        "limitations": [
            "No model training here; thresholds are calibrated only on one cohort and tested on disjoint dogs.",
            "No session metadata: genuine pairs are different named source photos, not proven cross-day observations.",
            "pHash is a near-duplicate heuristic; non-near pairs are not proven independent sessions.",
            "Anatomy/occlusion are unreviewed dataset assumptions. Pixel gates alone cannot validate a nose capture.",
            "Unscreened results are benchmark diagnostics, not quality-approved clinic performance.",
            "True session FTC cannot be recovered from a released crop collection; the pixel rejection rate is a proxy only.",
            "Cluster intervals condition on this fixed sampled pair inventory; rare unseen errors remain unbounded.",
        ],
    }
    report["versions"] = {}
    for package in ("numpy", "opencv-python-headless", "onnxruntime"):
        try:
            report["versions"][package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            pass
    source_digest = hashlib.sha256()
    for filename in ("capture.py", "challenge.py", "matchers.py", "metrics.py", "uncertainty.py"):
        source_digest.update(Path(__file__).with_name(filename).read_bytes())
    report["recipe_source_sha256"] = source_digest.hexdigest()
    digest = hashlib.sha256()
    for key, crop in sorted(crops.items()):
        digest.update(f"{key}\0{crop.digest}\n".encode())
    report["dataset_sha256"] = digest.hexdigest()
    work_dir = Path(work_dir) if work_dir is not None else root.parent
    if not work_dir.is_dir() or work_dir.is_symlink():
        raise ValueError("work directory must be a real existing local directory outside the checkout")
    if work_dir.resolve().is_relative_to(repository):
        raise ValueError("challenge scratch data must stay outside the git checkout")
    used = sum(path.stat().st_size for path in work_dir.rglob("*") if path.is_file() and not path.is_symlink())
    remaining = 20_000_000_000 - used
    if remaining <= 0:
        raise ValueError("data and scratch area already reach 20GB")
    needed = sorted({key for pairs in trials.values() for trial in pairs for key in (trial.left, trial.right)})
    cv2.setNumThreads(1)
    for name, matcher in matchers.items():
        progress(f"Extracting {name} features for {len(needed)} canonical images")
        with tempfile.TemporaryDirectory(prefix=f"bench-{name}-", dir=work_dir) as scratch:
            store = FeatureStore(Path(scratch), matcher, disk_budget=remaining)
            try:
                with ThreadPoolExecutor(max_workers=workers) as executor:
                    for index, _ in enumerate(executor.map(store.extract, (crops[key] for key in needed)), 1):
                        if index % 1000 == 0:
                            progress(f"Extracted {name} features for {index}/{len(needed)} images")
                measured = {}
                for partition, pairs in trials.items():
                    measured[partition] = []
                    for index, trial in enumerate(pairs, 1):
                        a, b = crops[trial.left], crops[trial.right]
                        score = float(matcher.compare(store.get(a.key), store.get(b.key)))
                        if not math.isfinite(score):
                            raise ValueError("non-finite matcher score")
                        measured[partition].append(ScoredTrial(score, trial.same, trial.dog_a, trial.dog_b,
                            trial.near_duplicate, a.quality["accepted"] and b.quality["accepted"]))
                        if index % 10_000 == 0:
                            progress(f"Scored {name} {partition}: {index}/{len(pairs)} pairs")
                result = {"matcher": matcher.identity, "views": {}}
                for quality_policy in ("unscreened_benchmark", "pixel_gated"):
                    selected = {key: [item for item in values if quality_policy == "unscreened_benchmark" or item.pixel_pass]
                                for key, values in measured.items()}
                    views = {}
                    for near_policy in ("all_genuine", "exclude_near_duplicate_genuine"):
                        view = {key: [item for item in values if near_policy == "all_genuine" or not item.near_duplicate]
                                for key, values in selected.items()}
                        progress(f"Computing dog-cluster intervals: {name}, {quality_policy}, {near_policy}")
                        views[near_policy] = _trial_report(view["calibration"], view["test"], replicates=bootstrap, seed=seed)
                        views[near_policy]["excluded_near_genuine_pairs"] = {
                            key: len(selected[key]) - len(view[key]) for key in selected}
                    result["views"][quality_policy] = views
                report["matchers"][name] = result
            finally:
                store.get.cache_clear()
    return report

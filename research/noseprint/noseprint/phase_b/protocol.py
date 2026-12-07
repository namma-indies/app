"""Frozen Phase B protocol: Phase A cohorts, a train/validation split, pair lists.

The held-out dogs and their pairs are exactly the Phase A seed-236 test cohort.
The 3,000 calibration dogs are split once more, deterministically and
dog-disjoint, into train and validation dogs. Every model choice and threshold
comes from validation pairs; held-out pairs are scored once (see heldout.py).
"""

import hashlib
import itertools
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path

import numpy as np

from ..capture import QualityConfig
from ..challenge import Trial, _inventory, load_training_identities, sample_trials

PROTOCOL_VERSION = "phase_b_protocol_v1"


@dataclass(frozen=True)
class ProtocolSettings:
    seed: int = 236
    impostor_ratio: int = 5
    near_threshold: int = 6
    validation_fraction: float = 0.2
    hard_neighbours: int = 5


def write_private_json(path: Path, payload, *, overwrite=False):
    encoded = (json.dumps(payload, indent=1, sort_keys=True, allow_nan=False) + "\n").encode()
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if overwrite else os.O_EXCL)
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(encoded)


def sha256_of(payload) -> str:
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def rank_dogs(dogs, salt: str):
    """Deterministic, seed-salted ordering identical in spirit to Phase A."""
    return sorted(dogs, key=lambda dog: hashlib.sha256(f"{salt}\0{dog}".encode()).digest())


def split_calibration(calibration_dogs, *, seed, validation_fraction):
    if not 0 < validation_fraction < 1:
        raise ValueError("validation fraction must be in (0, 1)")
    ranked = rank_dogs(calibration_dogs, f"{seed}\0phase-b-validation")
    validation = int(round(len(ranked) * validation_fraction))
    if validation < 2 or len(ranked) - validation < 2:
        raise ValueError("train and validation slices each need at least two dogs")
    return sorted(ranked[validation:]), sorted(ranked[:validation])


def trial_to_list(trial: Trial):
    return [trial.left, trial.right, trial.dog_a, trial.dog_b, bool(trial.same), bool(trial.near_duplicate)]


def trial_from_list(item):
    return Trial(item[0], item[1], item[2], item[3], bool(item[4]), bool(item[5]))


def build_protocol(root: Path, settings=ProtocolSettings(), *, progress=lambda message: None):
    """Inventory crops once and freeze cohorts and pair lists. No scoring here."""
    groups, source_counts = load_training_identities(root)
    ranked = sorted(groups, key=lambda dog: hashlib.sha256(f"{settings.seed}\0{dog}".encode()).digest())
    midpoint = len(ranked) // 2
    calibration, heldout = sorted(ranked[:midpoint]), sorted(ranked[midpoint:])
    train, validation = split_calibration(calibration, seed=settings.seed,
                                          validation_fraction=settings.validation_fraction)
    crops, eligible, inventory = _inventory(groups, QualityConfig(), settings.near_threshold, progress)
    # Phase A sampled calibration with seed and test with seed + 1; keep the test
    # pairs identical and give validation its own stream.
    heldout_trials = sample_trials(eligible, heldout, seed=settings.seed + 1,
                                   impostor_ratio=settings.impostor_ratio, near_threshold=settings.near_threshold)
    validation_trials = sample_trials(eligible, validation, seed=settings.seed + 2,
                                      impostor_ratio=settings.impostor_ratio, near_threshold=settings.near_threshold)
    protocol = {
        "schema": PROTOCOL_VERSION,
        "settings": asdict(settings),
        "source": source_counts,
        "inventory": {key: value for key, value in inventory.items() if key != "near_duplicate_check"},
        "near_duplicate_check": inventory["near_duplicate_check"],
        "cohorts": {"train": train, "validation": validation, "heldout": heldout},
        "cohort_sha256": {name: hashlib.sha256("\n".join(dogs).encode()).hexdigest()
                          for name, dogs in (("calibration", calibration), ("test", heldout),
                                             ("train", train), ("validation", validation))},
        "crops": {key: {"path": str(crop.path), "dog": crop.dog, "digest": crop.digest, "phash": crop.phash,
                        "accepted": bool(crop.quality["accepted"]), "eligible": crop.dog in eligible}
                  for key, crop in sorted(crops.items())},
        "trials": {"validation": [trial_to_list(trial) for trial in validation_trials],
                   "heldout": [trial_to_list(trial) for trial in heldout_trials]},
        "sampling_seeds": {"validation": settings.seed + 2, "heldout": settings.seed + 1},
    }
    digest = hashlib.sha256()
    for key, crop in sorted(crops.items()):
        digest.update(f"{key}\0{crop.digest}\n".encode())
    protocol["dataset_sha256"] = digest.hexdigest()
    protocol["trials_sha256"] = {name: sha256_of(trials) for name, trials in protocol["trials"].items()}
    return protocol


class Protocol:
    """Read-only view of a frozen protocol file."""

    def __init__(self, payload: dict):
        if payload.get("schema") != PROTOCOL_VERSION:
            raise ValueError("unknown protocol schema")
        self.payload = payload
        self.crops = payload["crops"]
        self.cohorts = payload["cohorts"]
        self.settings = ProtocolSettings(**payload["settings"])
        if set(self.cohorts["train"]) & set(self.cohorts["validation"]) or \
                set(self.cohorts["heldout"]) & (set(self.cohorts["train"]) | set(self.cohorts["validation"])):
            raise ValueError("cohorts must be dog-disjoint")

    @classmethod
    def load(cls, path: Path):
        return cls(json.loads(Path(path).read_text(encoding="utf-8")))

    @property
    def keys(self):
        return sorted(self.crops)

    def trials(self, name):
        return [trial_from_list(item) for item in self.payload["trials"][name]]

    def keys_for(self, cohort):
        dogs = set(self.cohorts[cohort])
        return sorted(key for key, crop in self.crops.items() if crop["dog"] in dogs and crop["eligible"])

    def genuine_pairs(self, cohort):
        """All distinct-photo same-dog pairs of a cohort, with near-duplicate flags."""
        by_dog = {}
        for key in self.keys_for(cohort):
            by_dog.setdefault(self.crops[key]["dog"], []).append(key)
        threshold = self.settings.near_threshold
        pairs = []
        for dog, keys in sorted(by_dog.items()):
            for a, b in itertools.combinations(keys, 2):
                near = (self.crops[a]["phash"] ^ self.crops[b]["phash"]).bit_count() <= threshold
                pairs.append(Trial(a, b, dog, dog, True, near))
        return pairs


def hard_impostors(protocol: Protocol, embeddings: dict, *, neighbours: int, cohort="heldout"):
    """Secondary view: per genuine held-out pair, the most similar other-dog images.

    `embeddings` maps crop key -> L2-normalised vector from a frozen reference
    scorer that is independent of the methods under test (the Phase A DINOv2-S
    ONNX score). Pairs already used, in either order, are skipped so that the
    impostor ratio stays exactly `neighbours`:1.
    """
    if neighbours < 1:
        raise ValueError("neighbours must be positive")
    keys = protocol.keys_for(cohort)
    missing = [key for key in keys if key not in embeddings]
    if missing:
        raise ValueError(f"{len(missing)} {cohort} crops have no reference embedding")
    matrix = np.stack([embeddings[key] for key in keys]).astype(np.float32)
    matrix /= np.linalg.norm(matrix, axis=1, keepdims=True)
    dogs = np.array([protocol.crops[key]["dog"] for key in keys])
    index = {key: i for i, key in enumerate(keys)}
    genuine = [trial for trial in protocol.trials(cohort) if trial.same]
    used = {tuple(sorted((trial.left, trial.right))) for trial in protocol.trials(cohort)}
    result = []
    for trial in genuine:
        row = index[trial.left]
        scores = matrix @ matrix[row]
        scores[dogs == dogs[row]] = -np.inf
        taken = 0
        for candidate in np.argsort(-scores, kind="stable"):
            if not np.isfinite(scores[candidate]):
                break
            pair = tuple(sorted((trial.left, keys[candidate])))
            if pair in used:
                continue
            used.add(pair)
            result.append(Trial(trial.left, keys[candidate], str(dogs[row]), str(dogs[candidate]), False))
            taken += 1
            if taken == neighbours:
                break
        if taken < neighbours:
            raise ValueError("not enough distinct hard impostor candidates")
    return genuine + result

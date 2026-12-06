"""Dog-disjoint calibration, cross-session verification and frozen enrolment."""

import hashlib
import importlib.metadata
import itertools
from collections import defaultdict
from pathlib import Path

import numpy as np

from .capture import quality_identity, read_image
from .dataset import capture_summary, pixel_digest
from .metrics import verification_report


def split_dogs(sessions, seed=236, calibration_fraction=0.5):
    if not np.isfinite(calibration_fraction) or not 0 < calibration_fraction < 1:
        raise ValueError("calibration fraction must be in (0, 1)")
    dogs = sorted({session.dog for session in sessions},
                  key=lambda dog: hashlib.sha256(f"{seed}\0{dog}".encode()).digest())
    size = int(len(dogs) * calibration_fraction)
    if len(dogs) >= 4:
        size = min(len(dogs) - 2, max(2, size))
    return sorted(dogs[:size]), sorted(dogs[size:])


def session_pairs(sessions, protocol):
    """Yield (left, right, probe condition), preserving failed enrolments."""
    ordered = sorted(sessions, key=lambda session: session.key)
    if protocol == "dog_holdout":
        for left, right in itertools.combinations(ordered, 2):
            yield left, right, "mixed"
    elif protocol == "session_holdout":
        grouped = defaultdict(list)
        for session in ordered:
            grouped[session.dog].append(session)
        enrolments = [group[0] for group in grouped.values()]
        probes = [session for group in grouped.values() for session in group[1:]]
        for probe in probes:
            for enrolment in enrolments:
                yield enrolment, probe, probe.metadata.get("condition", "unknown")
    else:
        raise ValueError("unknown evaluation protocol")


def select_frames(session, frame_policy):
    accepted = session.accepted
    if frame_policy == "all":
        return accepted
    if frame_policy != "best":
        raise ValueError("frame policy must be best or all")
    # Labels and matcher scores never participate in best-frame selection.
    return sorted(accepted, key=lambda frame: (-frame.quality.metrics["laplacian_variance"], frame.relative))[:1]


def _comparison_summary(pairs, records):
    return {
        "potential_genuine_pairs": sum(left.dog == right.dog for left, right, _ in pairs),
        "potential_impostor_pairs": sum(left.dog != right.dog for left, right, _ in pairs),
        "scored_pairs": len(records), "unscored_pairs_due_to_capture": len(pairs) - len(records),
        "distinct_impostor_dog_pairs": len({record[3] for record in records if not record[1]}),
    }


def _scores(records):
    return [record[0] for record in records], [record[1] for record in records]


def evaluate(dataset, matchers, config, *, protocols=("dog_holdout", "session_holdout"),
             seed=236, calibration_fraction=0.5, frame_policy="best", max_pairs=250_000):
    if not matchers:
        raise ValueError("at least one matcher is required")
    if max_pairs < 1:
        raise ValueError("max_pairs must be positive")
    calibration_dogs, test_dogs = split_dogs(dataset.sessions, seed, calibration_fraction)
    partitions = {
        "calibration": [session for session in dataset.sessions if session.dog in calibration_dogs],
        "test": [session for session in dataset.sessions if session.dog in test_dogs],
    }
    comparisons = {}
    for protocol in protocols:
        comparisons[protocol] = {}
        for name, sessions in partitions.items():
            # Bound the pair inventory before allocating it; never silently sample.
            pairs = list(itertools.islice(session_pairs(sessions, protocol), max_pairs + 1))
            if len(pairs) > max_pairs:
                raise ValueError("comparison limit exceeded; explicitly raise --max-pairs for this cohort")
            comparisons[protocol][name] = pairs

    versions = {}
    for name in ("numpy", "opencv-python-headless", "onnxruntime"):
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            pass
    source_hash = hashlib.sha256()
    for name in ("capture.py", "dataset.py", "evaluation.py", "matchers.py", "metrics.py"):
        source_hash.update(Path(__file__).with_name(name).read_bytes())
    report = {
        "schema_version": 1, "dataset_sha256": dataset.fingerprint,
        "recipe_source_sha256": source_hash.hexdigest(), "versions": versions,
        "quality": quality_identity(config), "frame_policy": frame_policy,
        "session_score": "maximum frame-pair score" if frame_policy == "all" else "sharpest accepted frame per session",
        "split": {"seed": seed, "requested_calibration_fraction": calibration_fraction,
                  "calibration_dogs": calibration_dogs, "test_dogs": test_dogs,
                  "threshold_fit": "calibration dogs only; neither backbone is trained on this dataset"},
        "capture": capture_summary(dataset.sessions),
        "capture_by_partition": {name: capture_summary(sessions) for name, sessions in partitions.items()},
        "capture_by_condition": {condition: capture_summary([session for session in dataset.sessions
             if session.metadata.get("condition", "unknown") == condition]) for condition in ("awake", "sedated", "unknown")},
        "frames": [{"frame": frame.relative, **frame.quality.report()} for frame in dataset.frames],
        "protocols": {},
        "limitations": [
            "Matching rates are conditional on successful capture; inspect FTC and unscored pairs as well.",
            "Same-session frame pairs are never genuine evaluation trials. Near-duplicate exports need manual review.",
            "At least four labelled dogs with two sessions each are needed for both cohorts to have both classes.",
            "Session IDs must sort chronologically; first session enrols, later sessions are held-out probes.",
            "Human nose/occlusion annotation is required. This does not benchmark an automatic detector.",
            "A test ROC operating point is descriptive. Only calibrated thresholds avoid fitting on test labels.",
        ],
    }
    selected = {session.key: select_frames(session, frame_policy) for session in dataset.sessions}
    for matcher_name, matcher in matchers.items():
        features = {}
        for frames in selected.values():
            for frame in frames:
                image = read_image(frame.path)
                if image is None or pixel_digest(image) != frame.pixel_sha256:
                    raise ValueError("a frame changed after inventory; rerun with frozen inputs")
                x, y, width, height = frame.quality.bbox
                features[frame.relative] = matcher.describe(image[y:y + height, x:x + width])
        cache = {}

        def score_session(left, right):
            left_frames, right_frames = selected[left.key], selected[right.key]
            if not left_frames or not right_frames:
                return None
            scores = []
            for a, b in itertools.product(left_frames, right_frames):
                pair_key = tuple(sorted((a.relative, b.relative)))
                if pair_key not in cache:
                    score = float(matcher.compare(features[pair_key[0]], features[pair_key[1]]))
                    if not np.isfinite(score):
                        raise ValueError("matcher produced a non-finite score")
                    cache[pair_key] = score
                scores.append(cache[pair_key])
            return max(scores)

        for protocol, partition_pairs in comparisons.items():
            records = {}
            for name, pairs in partition_pairs.items():
                records[name] = []
                for left, right, condition in pairs:
                    score = score_session(left, right)
                    if score is not None:
                        records[name].append((score, left.dog == right.dog, condition,
                                              tuple(sorted((left.dog, right.dog)))))
            cal_scores, cal_labels = _scores(records["calibration"])
            test_scores, test_labels = _scores(records["test"])
            result = {"matcher": matcher.identity,
                "calibration": _comparison_summary(partition_pairs["calibration"], records["calibration"]),
                "test": _comparison_summary(partition_pairs["test"], records["test"]),
                "verification": verification_report(cal_scores, cal_labels, test_scores, test_labels)}
            if protocol == "session_holdout":
                result["test_by_probe_condition"] = {}
                for condition in ("awake", "sedated", "unknown"):
                    subset = [record for record in records["test"] if record[2] == condition]
                    result["test_by_probe_condition"][condition] = verification_report(cal_scores, cal_labels, *_scores(subset))
            report["protocols"].setdefault(protocol, {})[matcher_name] = result
    return report

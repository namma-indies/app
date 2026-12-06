import copy
import json
import shutil

import numpy as np
import pytest

from noseprint.capture import QualityConfig
from noseprint.dataset import capture_summary, load_dataset
from noseprint.evaluation import evaluate, select_frames, session_pairs, split_dogs


class SyntheticMatcher:
    identity = {"recipe": "synthetic-test-double"}

    def describe(self, crop):
        return np.mean(crop, axis=(0, 1))

    def compare(self, left, right):
        return 1 - float(np.linalg.norm(left - right)) / 255


def test_dog_split_is_order_independent_and_disjoint(cohort):
    root, manifest = cohort
    dataset = load_dataset(root, manifest)
    calibration, test = split_dogs(dataset.sessions)
    assert set(calibration).isdisjoint(test)
    assert len(calibration) == len(test) == 2
    assert split_dogs(list(reversed(dataset.sessions))) == (calibration, test)
    for subset in (calibration, test):
        sessions = [session for session in dataset.sessions if session.dog in subset]
        for left, right, _ in session_pairs(sessions, "dog_holdout"):
            assert left.key != right.key
        for left, right, _ in session_pairs(sessions, "session_holdout"):
            assert left.name == "2026-01-01"
            assert right.name == "2026-01-02"


def test_two_session_cohort_produces_both_protocols_and_quality_denominators(cohort):
    root, manifest = cohort
    dataset = load_dataset(root, manifest)
    report = evaluate(dataset, {"fake": SyntheticMatcher()}, QualityConfig())
    assert report["capture"]["sessions"] == 8
    assert report["capture"]["frames"] == 16
    assert report["capture"]["failure_to_capture_rate"] == 0
    dog = report["protocols"]["dog_holdout"]["fake"]
    session = report["protocols"]["session_holdout"]["fake"]
    assert dog["verification"]["genuine_pairs"] == 2
    assert dog["verification"]["impostor_pairs"] == 4
    assert session["verification"]["genuine_pairs"] == 2
    assert session["verification"]["impostor_pairs"] == 2
    assert session["test_by_probe_condition"]["awake"]["genuine_pairs"] == 2
    assert report["dataset_sha256"] == dataset.fingerprint
    json.dumps(report, allow_nan=False)


def test_missing_or_occluded_frames_and_empty_sessions_count_as_ftc(cohort):
    root, manifest = cohort
    keys = sorted(manifest["frames"])
    # First session: both frames rejected. Next: one retake succeeds.
    del manifest["frames"][keys[0]]
    manifest["frames"][keys[1]]["occlusion"] = "occluded"
    manifest["frames"][keys[2]]["occlusion"] = "unknown"
    manifest["sessions"]["dog_0/2026-01-03"] = {"condition": "awake", "capture_seconds": 60}
    dataset = load_dataset(root, manifest)
    summary = capture_summary(dataset.sessions)
    assert summary["failed_sessions"] == 2
    assert summary["failure_to_capture_rate"] == 2 / 9
    assert summary["rejected_frames"] == 3
    assert summary["empty_sessions"] == 1
    first = dataset.sessions[0]
    assert first.name == "2026-01-01" and not first.accepted
    pairs = list(session_pairs(dataset.sessions, "session_holdout"))
    # No promotion of a later successful session into the failed enrolment slot.
    assert all(left.name == "2026-01-01" for left, _, _ in pairs)
    assert not select_frames(first, "best")


def test_best_frame_uses_only_sharpness_and_all_keeps_attempts(cohort):
    root, manifest = cohort
    session = load_dataset(root, manifest).sessions[0]
    session.frames[0].quality.metrics["laplacian_variance"] = 100
    session.frames[1].quality.metrics["laplacian_variance"] = 200
    assert select_frames(session, "best") == [session.frames[1]]
    assert select_frames(session, "all") == session.frames


def test_exact_photo_reuse_across_sessions_is_refused(cohort):
    root, manifest = cohort
    paths = sorted(root.glob("dog_0/*/frame_0.png"))
    shutil.copyfile(paths[0], paths[1])
    with pytest.raises(ValueError, match="duplicate"):
        load_dataset(root, manifest)


def test_bad_annotation_paths_and_stale_entries_are_refused(cohort):
    root, original = cohort
    for key in ("../dog/session/frame.jpg", "dog_0/2026-01-01/missing.png"):
        manifest = copy.deepcopy(original)
        manifest["frames"][key] = {}
        with pytest.raises(ValueError):
            load_dataset(root, manifest)


def test_comparison_limit_fails_instead_of_sampling(cohort):
    root, manifest = cohort
    dataset = load_dataset(root, manifest)
    with pytest.raises(ValueError, match="comparison limit"):
        evaluate(dataset, {"fake": SyntheticMatcher()}, QualityConfig(), max_pairs=1)


def test_one_session_per_dog_has_no_genuine_trials(cohort):
    root, manifest = cohort
    for path in list(root.glob("*/2026-01-02")):
        shutil.rmtree(path)
    manifest["sessions"] = {key: value for key, value in manifest["sessions"].items() if key.endswith("01")}
    manifest["frames"] = {key: value for key, value in manifest["frames"].items() if "/2026-01-01/" in key}
    report = evaluate(load_dataset(root, manifest), {"fake": SyntheticMatcher()}, QualityConfig())
    assert report["protocols"]["dog_holdout"]["fake"]["verification"]["status"] == "insufficient_pairs"
    assert report["protocols"]["session_holdout"]["fake"]["verification"]["genuine_pairs"] == 0

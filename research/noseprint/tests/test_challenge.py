import csv
import json
from pathlib import Path

import cv2
import numpy as np
import pytest

from noseprint.capture import QualityConfig
from noseprint.challenge import evaluate_training, load_pair_list, load_training_identities, perceptual_hash
from noseprint.metrics import verification_report
from noseprint.uncertainty import add_cluster_intervals
from noseprint.challenge import ScoredTrial


@pytest.fixture
def training(tmp_path, texture):
    root = tmp_path / "training"
    root.mkdir()
    for dog in range(8):
        folder = root / str(dog)
        folder.mkdir()
        original = texture(dog)
        images = [original, np.roll(original, 1, axis=1), texture(dog + 100)]
        for index, image in enumerate(images):
            assert cv2.imwrite(str(folder / f"source_{index}.png"), image)
    return root


def test_export_aliases_do_not_become_independent_genuine_photos(training):
    original = training / "0/source_0.png"
    (training / "0/source_0-0.png").write_bytes(original.read_bytes())
    groups, summary = load_training_identities(training)
    assert len(groups) == 8
    assert len(groups["0"]) == 3
    assert summary["input_images"] == 25
    assert summary["canonical_images"] == 24
    assert summary["excluded_paired_export_aliases"] == 1


def test_phash_near_duplicate_threshold_is_explicit(texture):
    image = texture(4)
    same = perceptual_hash(image)
    shifted = perceptual_hash(np.roll(image, 1, axis=1))
    different = perceptual_hash(texture(100))
    assert (same ^ shifted).bit_count() <= 6
    assert (same ^ different).bit_count() > 6


def test_pair_parser_preserves_unknown_labels_and_literal_stars(tmp_path, texture):
    root = tmp_path / "images"
    root.mkdir()
    for name in ("image*A.png", "image*B.png"):
        cv2.imwrite(str(root / name), texture())
    path = tmp_path / "pairs.csv"
    path.write_text("imageA,imageB\nimage*A.png,image*B.png\n")
    pairs = load_pair_list(path, root)
    assert pairs[0].left.name == "image*A.png"
    assert pairs[0].same is None
    with pytest.raises(ValueError, match="label column"):
        load_pair_list(path, root, require_labels=True)
    path.write_text("imageA,imageB,label\nimage*A.png,image*B.png,1\n")
    assert load_pair_list(path, root, require_labels=True)[0].same is True


@pytest.mark.parametrize("row", ["../escape.jpg,b.png,0", "a.png,b.png,2", "a.png,a.png,1",
                                 "a.png,b.png,0\nb.png,a.png,0"])
def test_bad_or_duplicate_pair_rows_are_rejected(tmp_path, texture, row):
    for name in ("a.png", "b.png"):
        cv2.imwrite(str(tmp_path / name), texture())
    path = tmp_path / "pairs.csv"
    path.write_text("imageA,imageB,label\n" + row + "\n")
    with pytest.raises(ValueError):
        load_pair_list(path, tmp_path, require_labels=True)


def test_training_evaluation_reports_cluster_intervals_near_views_and_ftc_limits(training):
    class Matcher:
        identity = {"recipe": "synthetic-test-double"}

        def describe(self, crop):
            return crop.mean(axis=(0, 1))

        def compare(self, left, right):
            return 1 - float(np.linalg.norm(left - right)) / 255

    report = evaluate_training(training, {"fake": Matcher()}, QualityConfig(), impostor_ratio=1, bootstrap=20, workers=2)
    assert report["split"]["calibration_identities"] == report["split"]["test_identities"] == 4
    assert report["inventory"]["failure_to_capture_rate"] is None
    assert report["inventory"]["pixel_gate_failure_proxy"] == 0
    assert report["inventory"]["near_duplicate_check"]["near_duplicate_genuine_pairs"] >= 8
    views = report["matchers"]["fake"]["views"]["unscreened_benchmark"]
    all_pairs, filtered = views["all_genuine"], views["exclude_near_duplicate_genuine"]
    assert all_pairs["genuine_pairs"] == all_pairs["impostor_pairs"] == 12
    assert filtered["genuine_pairs"] < all_pairs["genuine_pairs"]
    assert filtered["impostor_pairs"] == all_pairs["impostor_pairs"]
    assert len(all_pairs["roc_auc_ci95"]) == 2
    assert len(all_pairs["test_roc_operating_points"][0]["fnmr_ci95"]) == 2
    assert all_pairs["uncertainty"]["replicates_requested"] == 20
    json.dumps(report, allow_nan=False)
    assert not list(training.parent.glob("bench-*/"))


def test_cross_identity_exact_copies_are_quarantined_instead_of_mislabeled(training):
    (training / "1/source_0.png").write_bytes((training / "0/source_0.png").read_bytes())
    class Matcher:
        identity = {"recipe": "synthetic-test-double"}

        def describe(self, crop):
            return np.ones(4)

        def compare(self, left, right):
            return 0.5

    report = evaluate_training(training, {"fake": Matcher()}, impostor_ratio=1, bootstrap=20)
    assert report["inventory"]["quarantined_cross_identity_exact_copy_dogs"] == 2


def test_cluster_intervals_reproducible_and_zero_errors_do_not_certify_fmr():
    records = [ScoredTrial(0.9, True, str(i), str(i), False, True) for i in range(6)]
    records += [ScoredTrial(0.1, False, str(i), str(j), False, True) for i in range(6) for j in range(i + 1, 6)]
    scores, labels = [row.score for row in records], [row.same for row in records]
    reports = [add_cluster_intervals(verification_report(scores, labels, scores, labels), records, records,
                                    replicates=20, seed=2) for _ in range(2)]
    assert reports[0] == reports[1]
    assert reports[0]["roc_auc_ci95"] == [1, 1]
    assert "unseen errors" in reports[0]["uncertainty"]["limits"]

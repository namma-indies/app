import json

import numpy as np
import pytest

from noseprint.metrics import rates_at_threshold, roc_auc, threshold_at_fmr, verification_report


def test_auc_known_order_ties_and_degenerate_classes():
    assert roc_auc([0.9, 0.8, 0.8, 0.1], [True, False, True, False]) == pytest.approx(0.875)
    assert roc_auc([1, 1, 1, 1], [True, True, False, False]) == 0.5
    assert roc_auc([0.9, 0.8, 0.2, 0.1], [True, True, False, False]) == 1
    assert roc_auc([0.1, 0.2, 0.8, 0.9], [True, True, False, False]) == 0
    assert roc_auc([1, 2], [True, True]) is None


def test_threshold_respects_entire_tie_and_exact_budget():
    negatives = [0.9] * 5 + [0.2] * 995
    threshold = threshold_at_fmr(negatives, 1e-3)
    assert np.count_nonzero(np.asarray(negatives) >= threshold) == 0
    threshold = threshold_at_fmr(negatives, 1e-2)
    assert np.count_nonzero(np.asarray(negatives) >= threshold) == 5
    assert threshold_at_fmr([0.1, 0.2], 1e-3) > 0.2


def test_low_fmr_does_not_interpolate_through_a_tie():
    report = verification_report([0.2, 0.9], [False, True], [0.9, 0.8, 0.8, 0.1], [True, True, False, False])
    point = report["test_roc_operating_points"][0]
    assert point["fmr"] == 0
    assert point["fnmr"] == 0.5
    assert not point["resolution_sufficient"]
    assert any("Too few" in warning for warning in report["warnings"])


def test_calibration_threshold_is_frozen_when_test_impostors_shift():
    report = verification_report([0.1, 0.2, 0.9], [False, False, True],
                                 [0.8, 0.85, 0.9], [False, False, True])
    point = report["calibrated_operating_points"][0]
    assert point["calibration"]["fmr"] == 0
    assert point["test"]["fmr"] == 1
    assert not point["test_target_met"]
    assert report["test_roc_operating_points"][0]["fmr"] == 0


def test_fnmr_rates_are_exact_and_reports_are_strict_json():
    rates = rates_at_threshold([0.1, 0.9, 0.8, 0.4], [True, True, False, False], 0.8)
    assert rates["fmr"] == rates["fnmr"] == 0.5
    for cal_scores, cal_labels, scores, labels in [([], [], [], []), ([0.1], [False], [0.5], [True])]:
        report = verification_report(cal_scores, cal_labels, scores, labels)
        assert report["status"] == "insufficient_pairs"
        assert report["roc_auc"] is None
        json.dumps(report, allow_nan=False)


def test_bad_numeric_scores_fail():
    with pytest.raises(ValueError):
        roc_auc([float("nan"), 0], [True, False])

"""Tie-aware verification statistics without interpolating impossible FMRs."""

import math

import numpy as np


TARGET_FMRS = (1e-3, 1e-2)


def _arrays(scores, labels):
    scores = np.asarray(scores, dtype=np.float64)
    labels = np.asarray(labels, dtype=bool)
    if scores.ndim != 1 or scores.shape != labels.shape or not np.isfinite(scores).all():
        raise ValueError("scores and labels must be equal-length finite vectors")
    return scores, labels


def roc_curve(scores, labels):
    scores, labels = _arrays(scores, labels)
    positives, negatives = int(labels.sum()), int((~labels).sum())
    if not positives or not negatives:
        return None
    order = np.argsort(-scores, kind="stable")
    ordered, truth = scores[order], labels[order]
    ends = np.r_[np.flatnonzero(ordered[1:] != ordered[:-1]), len(scores) - 1]
    tpr = np.r_[0.0, np.cumsum(truth)[ends] / positives]
    fpr = np.r_[0.0, np.cumsum(~truth)[ends] / negatives]
    thresholds = np.r_[np.nextafter(ordered[0], np.inf), ordered[ends]]
    return fpr, tpr, thresholds


def roc_auc(scores, labels):
    curve = roc_curve(scores, labels)
    if curve is None:
        return None
    fpr, tpr, _ = curve
    return float(np.trapezoid(tpr, fpr))


def threshold_at_fmr(impostors, target):
    """Most permissive threshold with empirical FMR <= target; accept >=."""
    impostors = np.asarray(impostors, np.float64)
    if not 0 < target < 1 or not len(impostors) or not np.isfinite(impostors).all():
        raise ValueError("finite impostor scores and a target in (0, 1) are required")
    descending = np.sort(impostors)[::-1]
    budget = math.floor(target * len(descending))
    # Exclude the first disallowed score, including all ties at that score.
    return float(np.nextafter(descending[budget], np.inf))


def rates_at_threshold(scores, labels, threshold):
    scores, labels = _arrays(scores, labels)
    positives, negatives = int(labels.sum()), int((~labels).sum())
    accepted = scores >= threshold
    false_matches = int(np.count_nonzero(accepted & ~labels))
    false_non_matches = int(np.count_nonzero(~accepted & labels))
    return {"threshold": threshold,
            "false_matches": false_matches, "false_non_matches": false_non_matches,
            "fmr": false_matches / negatives if negatives else None,
            "fnmr": false_non_matches / positives if positives else None}


def verification_report(calibration_scores, calibration_labels, test_scores, test_labels):
    cal_scores, cal_labels = _arrays(calibration_scores, calibration_labels)
    scores, labels = _arrays(test_scores, test_labels)
    cal_negatives = int((~cal_labels).sum())
    negatives, positives = int((~labels).sum()), int(labels.sum())
    report = {
        "status": "ok" if positives and negatives and cal_negatives else "insufficient_pairs",
        "genuine_pairs": positives, "impostor_pairs": negatives,
        "calibration_genuine_pairs": int(cal_labels.sum()), "calibration_impostor_pairs": cal_negatives,
        "roc_auc": roc_auc(scores, labels),
        "empirical_fmr_resolution": 1 / negatives if negatives else None,
        "calibrated_operating_points": [], "test_roc_operating_points": [],
        "warnings": ["Pairs sharing dogs are correlated; pair counts are not independent trials. "
                     "These are empirical rates, not a confidence bound or a deployment decision."],
    }
    curve = roc_curve(scores, labels)
    for target in TARGET_FMRS:
        enough = negatives >= math.ceil(1 / target) and cal_negatives >= math.ceil(1 / target)
        if not enough:
            report["warnings"].append(f"Too few impostor pairs to resolve FMR {target:g} in both cohorts.")
        if cal_negatives:
            threshold = threshold_at_fmr(cal_scores[~cal_labels], target)
            report["calibrated_operating_points"].append({
                "target_fmr": target, "resolution_sufficient": enough,
                "calibration": rates_at_threshold(cal_scores, cal_labels, threshold),
                "test": rates_at_threshold(scores, labels, threshold),
                "test_target_met": bool(negatives and rates_at_threshold(scores, labels, threshold)["fmr"] <= target),
            })
        if curve is not None:
            fpr, tpr, thresholds = curve
            eligible = np.flatnonzero(fpr <= target)
            index = int(eligible[np.argmax(tpr[eligible])])
            report["test_roc_operating_points"].append({
                "target_fmr": target, "fnmr": float(1 - tpr[index]), "fmr": float(fpr[index]),
                "threshold": float(thresholds[index]), "resolution_sufficient": negatives >= math.ceil(1 / target),
                "interpretation": "descriptive test ROC only; threshold chosen on test labels",
            })
    return report

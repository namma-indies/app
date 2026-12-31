"""Dog-cluster uncertainty; frame/pair counts are not independent trials."""

import numpy as np

from .metrics import TARGET_FMRS


def _prepare(records):
    scores = np.array([record.score for record in records], np.float64)
    labels = np.array([record.same for record in records], bool)
    dogs = sorted({dog for record in records for dog in (record.dog_a, record.dog_b)})
    index = {dog: i for i, dog in enumerate(dogs)}
    left = np.array([index[record.dog_a] for record in records], int)
    right = np.array([index[record.dog_b] for record in records], int)
    order = np.argsort(-scores, kind="stable")
    ordered = scores[order]
    ends = np.r_[np.flatnonzero(ordered[1:] != ordered[:-1]), len(scores) - 1] if len(scores) else np.array([], int)
    return scores, labels, len(dogs), left, right, order, ends


def _weights(prepared, rng):
    _, labels, count, left, right, _, _ = prepared
    dogs = rng.poisson(1, count)
    # A genuine pair has one dog; an impostor has two crossed dog clusters.
    return np.where(labels, dogs[left], dogs[left] * dogs[right]).astype(np.float64)


def _curve(prepared, weights):
    scores, labels, _, _, _, order, ends = prepared
    positive = float(weights[labels].sum())
    negative = float(weights[~labels].sum())
    if not positive or not negative:
        return None
    ordered_weights, truth = weights[order], labels[order]
    tpr = np.r_[0.0, np.cumsum(ordered_weights * truth)[ends] / positive]
    fpr = np.r_[0.0, np.cumsum(ordered_weights * ~truth)[ends] / negative]
    return fpr, tpr


def _threshold(prepared, weights, target):
    scores, labels, _, _, _, order, _ = prepared
    negatives = order[~labels[order]]
    if not len(negatives):
        return None
    values, mass = scores[negatives], weights[negatives]
    ends = np.r_[np.flatnonzero(values[1:] != values[:-1]), len(values) - 1]
    if not mass.sum():
        return None
    cumulative = np.cumsum(mass)[ends]
    excluded = np.flatnonzero(cumulative > target * mass.sum())
    return float(np.nextafter(values[ends[excluded[0]]], np.inf))


def add_cluster_intervals(report, calibration, test, *, replicates=300, seed=236):
    """Percentile Poisson/dyadic dog bootstrap; includes threshold calibration.

    Conditions on this fixed pair sample. It cannot bound events absent from the
    sample: a zero-error bootstrap may have a degenerate interval. It is not a
    low-FMR certification or a binomial independent-pair interval.
    """
    if replicates < 20:
        raise ValueError("use at least 20 bootstrap replicates")
    cal, heldout = _prepare(calibration), _prepare(test)
    rng = np.random.default_rng(seed)
    aucs, curves = [], {target: [] for target in TARGET_FMRS}
    calibrated = {target: {"fnmr": [], "fmr": []} for target in TARGET_FMRS}
    for _ in range(replicates):
        test_weights, cal_weights = _weights(heldout, rng), _weights(cal, rng)
        curve = _curve(heldout, test_weights)
        if curve is None:
            continue
        fpr, tpr = curve
        aucs.append(float(np.trapezoid(tpr, fpr)))
        for target in TARGET_FMRS:
            curves[target].append(float(1 - np.max(tpr[fpr <= target])))
            threshold = _threshold(cal, cal_weights, target)
            if threshold is None:
                continue
            scores, labels = heldout[:2]
            positive = test_weights[labels].sum()
            negative = test_weights[~labels].sum()
            calibrated[target]["fnmr"].append(float(test_weights[(scores < threshold) & labels].sum() / positive))
            calibrated[target]["fmr"].append(float(test_weights[(scores >= threshold) & ~labels].sum() / negative))

    def interval(values):
        return [float(value) for value in np.percentile(values, [2.5, 97.5])] if values else None

    report["roc_auc_ci95"] = interval(aucs)
    for point in report["test_roc_operating_points"]:
        point["fnmr_ci95"] = interval(curves[point["target_fmr"]])
    for point in report["calibrated_operating_points"]:
        values = calibrated[point["target_fmr"]]
        point["test"]["fnmr_ci95"] = interval(values["fnmr"])
        point["test"]["fmr_ci95"] = interval(values["fmr"])
    report["uncertainty"] = {
        "method": "95% percentile Poisson dog-cluster bootstrap; impostor weights multiply the two dog weights",
        "replicates_requested": replicates, "valid_test_replicates": len(aucs), "seed": seed,
        "calibrated_intervals": "independently resample calibration/test dogs and refit thresholds in each replicate",
        "limits": "Conditional on sampled pairs; not an independent-pair binomial CI. Zero observed errors can "
                  "yield a degenerate interval and do not bound unseen errors or establish a true low FMR.",
    }
    return report

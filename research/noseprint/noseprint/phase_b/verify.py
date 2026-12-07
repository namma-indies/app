"""Verify two reviewed originals with frozen Phase B methods.

This is a smoke check on a reviewer-supplied pair, not an evaluation: it never
reads or writes the held-out lock, never changes a frozen method, and reports
only the pair score, the validation-calibrated decisions and the 1:N rank of
each photo's true partner among gallery photos the methods never trained on.
"""

import datetime
import json
from pathlib import Path

import numpy as np

from ..capture import QualityConfig, check_capture, read_image
from ..dataset import pixel_digest
from ..metrics import TARGET_FMRS, rates_at_threshold, threshold_at_fmr
from .features import FeatureCache
from .heldout import FrozenMethod, _outside, file_sha256
from .protocol import Protocol, write_private_json

COMMANDS = ("verify",)


def add_parser(commands):
    verify = commands.add_parser("verify", help="score two reviewed originals with frozen methods; 1:N rank against untrained-on cohorts")
    verify.add_argument("left", type=Path)
    verify.add_argument("right", type=Path)
    verify.add_argument("--box-a", type=int, nargs=4, required=True, metavar=("X", "Y", "W", "H"), help="reviewed nose box of left")
    verify.add_argument("--box-b", type=int, nargs=4, required=True, metavar=("X", "Y", "W", "H"), help="reviewed nose box of right")
    verify.add_argument("--nose-confirmed", action="store_true", help="reviewer confirms both boxes contain the complete nose")
    verify.add_argument("--occlusion-a", choices=("clear", "occluded", "unknown"), default="unknown")
    verify.add_argument("--occlusion-b", choices=("clear", "occluded", "unknown"), default="unknown")
    verify.add_argument("--protocol", type=Path, required=True)
    verify.add_argument("--cache", type=Path, required=True)
    verify.add_argument("--method", type=Path, nargs="+", required=True, help="frozen method JSON files")
    verify.add_argument("--gallery", choices=("validation", "heldout"), nargs="+", default=["validation", "heldout"],
                        help="cohorts whose photos form the 1:N gallery (never the train cohort)")
    verify.add_argument("--device")
    verify.add_argument("--out", type=Path, required=True)


def _crop(path: Path, box, nose_confirmed, occlusion):
    image = read_image(path)
    annotation = {"bbox_xywh": list(box), "nose_confirmed": nose_confirmed, "occlusion": occlusion}
    result = check_capture(image, annotation, QualityConfig())
    if result.bbox is None:
        raise ValueError(f"{path.name}: {', '.join(result.reasons)}")
    x, y, width, height = box
    report = result.report()
    report["image_height_width"] = list(image.shape[:2])
    crop = image[y:y + height, x:x + width].copy()
    return crop, report, {pixel_digest(image), pixel_digest(crop)}


def _thresholds(method, proto):
    trials = proto.trials("validation")
    scores = np.asarray(method.scores(trials), np.float64)
    labels = np.array([trial.same for trial in trials], bool)
    keep = np.array([not trial.near_duplicate for trial in trials], bool)
    impostors = scores[~labels]
    thresholds = {}
    for target in sorted(TARGET_FMRS):
        threshold = threshold_at_fmr(impostors, target)
        thresholds[f"{target:g}"] = {"threshold": threshold, "target_fmr": target,
                                     "validation_excluding_near_duplicates": rates_at_threshold(scores[keep], labels[keep], threshold)}
    return thresholds, impostors, scores[labels & keep]


def _rank(probe, partner, gallery_matrix, gallery_dogs):
    with np.errstate(all="ignore"):   # Accelerate BLAS emits spurious warnings on some matmuls
        true = float(probe @ partner)
        sims = gallery_matrix @ probe
    if not np.isfinite(true) or not np.isfinite(sims).all():
        raise ValueError("non-finite similarity")
    above = sims > true
    return {"true_partner_score": true, "rank": int(above.sum()) + 1, "distractor_images_above": int(above.sum()),
            "distractor_dogs_above": len({dog for dog, flag in zip(gallery_dogs, above) if flag}),
            "ties": int((sims == true).sum()), "best_distractor_score": float(sims.max())}


def verify(args, log):
    proto = Protocol.load(_outside(args.protocol))
    cache = FeatureCache(_outside(args.cache))
    if not args.nose_confirmed:
        log("warning: boxes not confirmed by a reviewer; gates will record nose_not_confirmed")
    crop_a, gates_a, digests_a = _crop(args.left, args.box_a, args.nose_confirmed, args.occlusion_a)
    crop_b, gates_b, digests_b = _crop(args.right, args.box_b, args.nose_confirmed, args.occlusion_b)
    # The supplied originals must not be their own distractors: drop any gallery crop that is
    # the same file, or pixel-identical to an original or to its reviewed crop.
    supplied_paths = {args.left.resolve(), args.right.resolve()}
    supplied_digests = digests_a | digests_b
    candidates = sorted({key for cohort in args.gallery for key in proto.keys_for(cohort)})
    gallery_keys = [key for key in candidates if Path(proto.crops[key]["path"]).resolve() not in supplied_paths
                    and proto.crops[key]["digest"] not in supplied_digests]
    excluded = len(candidates) - len(gallery_keys)
    if excluded:
        log(f"excluded {excluded} gallery crops that are the supplied photographs")
    gallery_dogs = [proto.crops[key]["dog"] for key in gallery_keys]
    report = {"schema": "phase_b_verify_v1", "at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "protocol_sha256": file_sha256(args.protocol),
              "interpretation": "one reviewer-supplied pair; validation-calibrated decisions and 1:N ranks; no held-out scoring",
              "captures": {"left": gates_a, "right": gates_b},
              "gallery": {"cohorts": sorted(args.gallery), "images": len(gallery_keys), "dogs": len(set(gallery_dogs)),
                          "excluded_as_supplied_photographs": excluded,
                          "note": "cohorts the methods never trained on; crops matching the supplied originals by path or pixels are excluded"},
              "methods": {}}
    for path in args.method:
        method = FrozenMethod(path, cache)
        name = method.payload["name"]
        log(f"{name} ({method.sha256[:12]}): calibrating thresholds on validation pairs")
        thresholds, impostors, genuine = _thresholds(method, proto)
        probe_a, probe_b = method.embed_images([crop_a, crop_b], device=args.device)
        with np.errstate(all="ignore"):
            score = float(probe_a @ probe_b)
        gallery = method.embeddings(gallery_keys)
        matrix = np.stack([gallery[key] for key in gallery_keys])
        size = method.specs[0].size
        entry = {"method_file_sha256": method.sha256, "specs": method.payload["specs"], "pooling": method.pooling,
                 "input": {"size": size, "resize": method.specs[0].resize,
                           "crop_height_width": [list(crop_a.shape[:2]), list(crop_b.shape[:2])],
                           "downscale_factor": [round(max(crop.shape[:2]) / size, 2) for crop in (crop_a, crop_b)],
                           "interpolation": "INTER_AREA when the crop is larger than the input, else INTER_CUBIC"},
                 "pair": {"score": score,
                          "validation_impostors_scoring_above": float(np.mean(impostors > score)),
                          "validation_genuine_scoring_below": float(np.mean(genuine < score)),
                          "passes": {key: bool(score >= value["threshold"]) for key, value in thresholds.items()}},
                 "thresholds": thresholds,
                 "rank": {"left_as_probe": _rank(probe_a, probe_b, matrix, gallery_dogs),
                          "right_as_probe": _rank(probe_b, probe_a, matrix, gallery_dogs)}}
        report["methods"][name] = entry
        log(f"{name}: pair {score:.3f}; passes {entry['pair']['passes']}; ranks "
            f"{entry['rank']['left_as_probe']['rank']} / {entry['rank']['right_as_probe']['rank']} of {len(gallery_keys) + 1}")
    write_private_json(_outside(args.out), report)
    log(f"verify report written: {args.out}")
    return 0


def run(args, log):
    return {"verify": verify}[args.command](args, log)

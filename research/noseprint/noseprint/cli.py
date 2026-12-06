"""Local JSON commands. All output files are private and never overwritten."""

import argparse
import json
import os
from pathlib import Path

import cv2

from .capture import QualityConfig, check_capture, quality_identity, read_image
from .challenge import evaluate_training
from .dataset import load_dataset
from .evaluation import evaluate
from .matchers import DinoV2Matcher, SiftMatcher


def write_private(path, payload):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as output:
        output.write(payload)


def _emit(report, output):
    encoded = json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    if output:
        write_private(output, encoded.encode())
    else:
        print(encoded, end="")


def _matchers(args):
    result = {}
    if args.matcher in ("sift", "both"):
        result["sift"] = SiftMatcher()
    if args.matcher in ("dinov2", "both"):
        if args.weights is None:
            raise ValueError("DINOv2 requires --weights pointing to the pinned local ONNX file (README)")
        result["dinov2"] = DinoV2Matcher(args.weights)
    return result


def _quality_config(args):
    return QualityConfig(min_width=args.min_width, min_height=args.min_height,
        min_laplacian_variance=args.min_sharpness, max_highlight_fraction=args.max_highlights,
        max_shadow_fraction=args.max_shadows)


def _quality_args(parser):
    parser.add_argument("--min-width", type=int, default=400)
    parser.add_argument("--min-height", type=int, default=240)
    parser.add_argument("--min-sharpness", type=float, default=60.0)
    parser.add_argument("--max-highlights", type=float, default=0.15)
    parser.add_argument("--max-shadows", type=float, default=0.60)


def _matcher_args(parser):
    parser.add_argument("--matcher", choices=("sift", "dinov2", "both"), default="both")
    parser.add_argument("--weights", type=Path)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Offline dog nose-print research bench; no app or network access")
    commands = parser.add_subparsers(dest="command", required=True)
    quality = commands.add_parser("quality", help="check a human-localized nose in one original photograph")
    quality.add_argument("image", type=Path)
    quality.add_argument("--box", type=int, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"), required=True)
    quality.add_argument("--nose-confirmed", action="store_true")
    quality.add_argument("--occlusion", choices=("clear", "occluded", "unknown"), default="unknown")
    quality.add_argument("--save-crop", type=Path, help="explicit private PNG crop; accepted captures only")
    _quality_args(quality)

    match = commands.add_parser("match", help="score two already cropped noses; bypasses capture checking")
    match.add_argument("left", type=Path)
    match.add_argument("right", type=Path)
    _matcher_args(match)

    verify = commands.add_parser("verify", help="quality-check two reviewed originals, then score their nose crops")
    verify.add_argument("left", type=Path)
    verify.add_argument("right", type=Path)
    verify.add_argument("--box-a", type=int, nargs=4, required=True)
    verify.add_argument("--box-b", type=int, nargs=4, required=True)
    verify.add_argument("--nose-confirmed", action="store_true", help="reviewer confirms both boxes contain the complete nose")
    verify.add_argument("--occlusion-a", choices=("clear", "occluded", "unknown"), default="unknown")
    verify.add_argument("--occlusion-b", choices=("clear", "occluded", "unknown"), default="unknown")
    _quality_args(verify)
    _matcher_args(verify)

    evaluation = commands.add_parser("evaluate", help="evaluate dog_id/session/frame.jpg with reviewed annotations")
    evaluation.add_argument("dataset", type=Path)
    evaluation.add_argument("--annotations", type=Path, required=True)
    evaluation.add_argument("--protocol", choices=("both", "dog", "session"), default="both")
    evaluation.add_argument("--frames", choices=("best", "all"), default="best")
    evaluation.add_argument("--seed", type=int, default=236)
    evaluation.add_argument("--calibration-fraction", type=float, default=0.5)
    evaluation.add_argument("--max-pairs", type=int, default=250_000, help="per partition/protocol; fails instead of sampling")
    _quality_args(evaluation)
    _matcher_args(evaluation)
    challenge = commands.add_parser("challenge", help="internal-only training-identity holdout on supplied local challenge crops")
    challenge.add_argument("training", type=Path, help="local dir_train/identity/photo.jpg directory")
    challenge.add_argument("--seed", type=int, default=236)
    challenge.add_argument("--impostor-ratio", type=int, default=5)
    challenge.add_argument("--near-duplicate-bits", type=int, default=6)
    challenge.add_argument("--bootstrap", type=int, default=300)
    challenge.add_argument("--workers", type=int, default=2)
    challenge.add_argument("--work-dir", type=Path, help="existing private scratch directory; default training parent; 20GB total cap")
    _quality_args(challenge)
    _matcher_args(challenge)
    for subparser in (quality, match, verify, evaluation, challenge):
        subparser.add_argument("--out", type=Path, help="new private JSON report; default stdout")
    args = parser.parse_args(argv)
    try:
        if args.command == "challenge":
            import sys
            report = evaluate_training(args.training, _matchers(args), _quality_config(args), seed=args.seed,
                impostor_ratio=args.impostor_ratio, near_threshold=args.near_duplicate_bits, bootstrap=args.bootstrap,
                workers=args.workers, work_dir=args.work_dir, progress=lambda message: print(message, file=sys.stderr, flush=True))
            _emit(report, args.out)
            return 0
        if args.command == "quality":
            config = _quality_config(args)
            result = check_capture(read_image(args.image), {"bbox_xywh": args.box,
                "nose_confirmed": args.nose_confirmed, "occlusion": args.occlusion}, config)
            if args.save_crop and result.accepted:
                if args.save_crop.suffix.lower() != ".png":
                    raise ValueError("--save-crop must be a PNG path")
                ok, encoded = cv2.imencode(".png", result.crop)
                if not ok:
                    raise ValueError("could not encode crop")
                write_private(args.save_crop, encoded.tobytes())
            _emit({**result.report(), "quality": quality_identity(config)}, args.out)
            return 0 if result.accepted else 1
        if args.command in ("match", "verify"):
            crops = [read_image(args.left), read_image(args.right)]
            report = {"interpretation": "uncalibrated similarity scores; no identity decision or match threshold"}
            if args.command == "verify":
                config = _quality_config(args)
                checks = [check_capture(image, {"bbox_xywh": box, "nose_confirmed": args.nose_confirmed,
                    "occlusion": occlusion}, config) for image, box, occlusion in zip(crops,
                    (args.box_a, args.box_b), (args.occlusion_a, args.occlusion_b))]
                report.update(captures=[check.report() for check in checks], quality=quality_identity(config))
                if not all(check.accepted for check in checks):
                    report["scores"] = {}
                    _emit(report, args.out)
                    return 1
                crops = [check.crop for check in checks]
            if any(crop is None for crop in crops):
                raise ValueError("both crop files must be readable images")
            report["scores"] = {}
            for name, matcher in _matchers(args).items():
                report["scores"][name] = {"score": matcher.compare(*(matcher.describe(crop) for crop in crops)),
                                         "matcher": matcher.identity}
            _emit(report, args.out)
            return 0
        config = _quality_config(args)
        annotations = json.loads(args.annotations.read_text(encoding="utf-8"))
        dataset = load_dataset(args.dataset, annotations, config)
        protocols = {"both": ("dog_holdout", "session_holdout"), "dog": ("dog_holdout",),
                     "session": ("session_holdout",)}[args.protocol]
        report = evaluate(dataset, _matchers(args), config, protocols=protocols, seed=args.seed,
            calibration_fraction=args.calibration_fraction, frame_policy=args.frames, max_pairs=args.max_pairs)
        _emit(report, args.out)
    except (ValueError, OSError, cv2.error) as exc:
        parser.error(str(exc))
    return 0

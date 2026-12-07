"""Phase B commands. All paths are private, outside the checkout, never overwritten silently."""

import argparse
import json
import sys
from pathlib import Path

from .features import BACKBONES, FeatureCache, FeatureSpec, extract
from .protocol import Protocol, ProtocolSettings, build_protocol, write_private_json


def log(message):
    print(message, file=sys.stderr, flush=True)


def _outside_checkout(path: Path):
    repository = Path(__file__).resolve().parents[4]
    if path.resolve().is_relative_to(repository):
        raise ValueError("challenge data, caches and results must stay outside the git checkout")
    return path


def _spec_from_args(args, backbone):
    return FeatureSpec(backbone=backbone, size=args.size, resize=args.resize, color=args.color, flip=args.flip,
                       checkpoint=getattr(args, "checkpoint_sha", "") or "")


def main(argv=None):
    parser = argparse.ArgumentParser(prog="noseprint.phase_b",
                                     description="Phase B nose-print research; no app or network access except explicit weight downloads")
    commands = parser.add_subparsers(dest="command", required=True)

    protocol = commands.add_parser("protocol", help="freeze cohorts and pair lists from local challenge crops")
    protocol.add_argument("training", type=Path)
    protocol.add_argument("--out", type=Path, required=True)
    protocol.add_argument("--seed", type=int, default=236)
    protocol.add_argument("--validation-fraction", type=float, default=0.2)

    extract_cmd = commands.add_parser("extract", help="cache frozen backbone features for every protocol crop")
    extract_cmd.add_argument("--protocol", type=Path, required=True)
    extract_cmd.add_argument("--cache", type=Path, required=True)
    extract_cmd.add_argument("--backbone", choices=sorted(BACKBONES), nargs="+", required=True)
    extract_cmd.add_argument("--size", type=int, default=224)
    extract_cmd.add_argument("--resize", choices=("full", "center"), default="full")
    extract_cmd.add_argument("--color", choices=("rgb", "gray", "clahe", "gray_clahe"), default="rgb")
    extract_cmd.add_argument("--flip", action="store_true")
    extract_cmd.add_argument("--checkpoint", type=Path, help="fine-tuned best.pt; requires --checkpoint-sha")
    extract_cmd.add_argument("--checkpoint-sha", default="")
    extract_cmd.add_argument("--device")
    extract_cmd.add_argument("--batch-size", type=int, default=32)
    extract_cmd.add_argument("--cohort", choices=("all", "train", "validation", "heldout"), nargs="+", default=["all"])

    from . import sweep as sweep_module, train as train_module, heldout as heldout_module, verify as verify_module
    sweep_module.add_parser(commands)
    train_module.add_parser(commands)
    heldout_module.add_parser(commands)
    verify_module.add_parser(commands)

    args = parser.parse_args(argv)
    try:
        if args.command == "protocol":
            _outside_checkout(args.training)
            _outside_checkout(args.out)
            settings = ProtocolSettings(seed=args.seed, validation_fraction=args.validation_fraction)
            payload = build_protocol(args.training, settings, progress=log)
            write_private_json(args.out, payload)
            log(f"protocol written: cohorts {payload['cohort_sha256']}")
            return 0
        if args.command == "extract":
            proto = Protocol.load(_outside_checkout(args.protocol))
            cache = FeatureCache(_outside_checkout(args.cache))
            keys = proto.keys if "all" in args.cohort else sorted({key for cohort in args.cohort for key in proto.keys_for(cohort)})
            for backbone in args.backbone:
                spec = _spec_from_args(args, backbone)
                if cache.covers(spec, keys):
                    log(f"cached already for every requested crop: {spec}")
                    continue
                extract(spec, proto.crops, keys, cache, device=args.device, batch_size=args.batch_size,
                        checkpoint_path=args.checkpoint, progress=log)
            return 0
        if args.command in sweep_module.COMMANDS:
            return sweep_module.run(args, log)
        if args.command in train_module.COMMANDS:
            return train_module.run(args, log)
        if args.command in heldout_module.COMMANDS:
            return heldout_module.run(args, log)
        if args.command in verify_module.COMMANDS:
            return verify_module.run(args, log)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    return 0

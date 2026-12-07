"""Freeze a method, then score the held-out dogs exactly once.

A frozen method file names everything needed to score a pair: feature specs
(averaged as test-time augmentation), pooling, optional whitening and head
weights by hash, optional SIFT fusion weights. Its SHA-256 goes into every
report. `heldout` refuses to run twice for the same work directory unless
`--override-guard --reason TEXT` is given; the reason is logged in the lock.
"""

import datetime
import hashlib
import json
from pathlib import Path

import numpy as np

from ..challenge import ScoredTrial
from ..metrics import verification_report
from ..uncertainty import add_cluster_intervals
from .features import FeatureCache, FeatureSpec
from .protocol import Protocol, hard_impostors, trial_from_list, trial_to_list, write_private_json
from .scoring import Whitening, assemble, cosine_scores, l2
from .sweep import apply_head, apply_logistic, load_head, parse_group, spec_text

COMMANDS = ("freeze", "validate", "hard-impostors", "heldout")
LOCK_NAME = "heldout-lock.json"


def _outside(path: Path):
    repository = Path(__file__).resolve().parents[4]
    if path.resolve().is_relative_to(repository):
        raise ValueError("results must stay outside the git checkout")
    return path


def file_sha256(path: Path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def add_parser(commands):
    freeze = commands.add_parser("freeze", help="write a hashed frozen-method file from validation-selected choices")
    freeze.add_argument("--name", required=True)
    freeze.add_argument("--group", required=True, help="spec group; '+' joins TTA members")
    freeze.add_argument("--pooling", default="cls")
    freeze.add_argument("--whitening", type=Path, help="private .npz written by `freeze --fit-whitening`")
    freeze.add_argument("--fit-whitening-dims", type=int, default=0, help="fit PCA whitening on train dogs now")
    freeze.add_argument("--head", type=Path, help="private head .pt from train-head")
    freeze.add_argument("--checkpoint", type=Path, help="fine-tuned best.pt backing ckpt= specs")
    freeze.add_argument("--fusion", type=Path, help="fusion JSON from `fusion`; uses its final model")
    freeze.add_argument("--validation-result", type=Path, help="validation JSON that justified this choice")
    freeze.add_argument("--protocol", type=Path, required=True)
    freeze.add_argument("--cache", type=Path, required=True)
    freeze.add_argument("--out", type=Path, required=True)

    hard = commands.add_parser("hard-impostors", help="secondary view: neighbours under the frozen Phase A DINOv2-S ONNX score")
    hard.add_argument("--protocol", type=Path, required=True)
    hard.add_argument("--weights", type=Path, required=True, help="pinned Phase A ONNX file")
    hard.add_argument("--out", type=Path, required=True)
    hard.add_argument("--neighbours", type=int, default=5)
    hard.add_argument("--threads", type=int, default=4)

    validate = commands.add_parser("validate", help="score validation pairs for a frozen method; dumps scores for fusion")
    validate.add_argument("--protocol", type=Path, required=True)
    validate.add_argument("--cache", type=Path, required=True)
    validate.add_argument("--method", type=Path, required=True)
    validate.add_argument("--sift", type=Path, help="SIFT scores JSON if the method fuses")
    validate.add_argument("--out", type=Path, required=True)

    held = commands.add_parser("heldout", help="score held-out pairs once for frozen methods")
    held.add_argument("--protocol", type=Path, required=True)
    held.add_argument("--cache", type=Path, required=True)
    held.add_argument("--method", type=Path, nargs="+", required=True, help="frozen method JSON files")
    held.add_argument("--hard", type=Path, required=True, help="hard-impostor trial JSON")
    held.add_argument("--sift", type=Path, help="SIFT scores JSON covering validation, heldout and heldout_hard")
    held.add_argument("--work-dir", type=Path, required=True, help="holds the one-run lock")
    held.add_argument("--out", type=Path, required=True)
    held.add_argument("--bootstrap", type=int, default=300)
    held.add_argument("--override-guard", action="store_true")
    held.add_argument("--reason", default="")


def freeze(args, log):
    proto = Protocol.load(_outside(args.protocol))
    cache = FeatureCache(_outside(args.cache))
    group = parse_group(args.group)
    for spec in group:
        missing = cache.missing(spec, proto.keys)
        if missing or not cache.has(spec):
            raise ValueError(f"features not cached for {len(missing) or 'all'} protocol crops of {spec_text(spec)}; extract them first")
    method = {"schema": "phase_b_method_v1", "name": args.name, "specs": [spec_text(spec) for spec in group],
              "pooling": args.pooling, "frozen_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "licences": sorted({__import__("noseprint.phase_b.features", fromlist=["BACKBONES"]).BACKBONES[spec.backbone]["licence"] for spec in group})}
    if args.fit_whitening_dims:
        if args.whitening is None:
            raise ValueError("--fit-whitening-dims needs --whitening as the output path")
        whitening = Whitening.fit(assemble(cache, group, proto.keys_for("train"), args.pooling), dims=args.fit_whitening_dims)
        if args.whitening.exists():
            raise ValueError("refusing to overwrite whitening file")
        with open(args.whitening, "wb") as output:
            np.savez(output, **whitening.state())
        args.whitening.chmod(0o600)
    if args.whitening:
        method["whitening"] = {"path": str(args.whitening), "sha256": file_sha256(args.whitening)}
    if args.head:
        method["head"] = {"path": str(args.head), "sha256": file_sha256(args.head)}
    if args.checkpoint:
        digest = file_sha256(args.checkpoint)
        if not any(spec.checkpoint == digest for spec in group):
            raise ValueError("checkpoint hash is not referenced by any spec in the group")
        method["checkpoint"] = {"path": str(args.checkpoint), "sha256": digest}
    if args.fusion:
        payload = json.loads(args.fusion.read_text())
        method["fusion"] = {"path": str(args.fusion), "sha256": file_sha256(args.fusion),
                            "model": payload["final_model_fit_on_all_validation"], "features": payload["features"]}
    if args.validation_result:
        method["validation_result"] = {"path": str(args.validation_result), "sha256": file_sha256(args.validation_result)}
    method["method_sha256"] = hashlib.sha256(json.dumps({k: v for k, v in method.items() if k != "frozen_at"},
                                                        sort_keys=True).encode()).hexdigest()
    write_private_json(_outside(args.out), method)
    log(f"frozen {args.name}: {method['method_sha256']}")
    return 0


def phase_a_embeddings(proto, keys, weights: Path, threads, log):
    """Phase A's pinned DINOv2-S ONNX export with Phase A preprocessing; CPU."""
    import onnxruntime as ort
    from ..capture import read_image
    from ..matchers import DINO_SHA256, normalize_embedding, preprocess_dinov2
    if file_sha256(weights) != DINO_SHA256:
        raise ValueError("ONNX checksum differs from the pinned Phase A export")
    options = ort.SessionOptions()
    options.intra_op_num_threads = threads
    session = ort.InferenceSession(str(weights), sess_options=options, providers=["CPUExecutionProvider"])
    embeddings = {}
    for index, key in enumerate(keys, 1):
        image = read_image(Path(proto.crops[key]["path"]))
        embeddings[key] = normalize_embedding(session.run(["output"], {"input": preprocess_dinov2(image)})[0])
        if index % 1000 == 0:
            log(f"Phase A reference embeddings: {index}/{len(keys)}")
    return embeddings


def hard_view(args, log):
    proto = Protocol.load(_outside(args.protocol))
    keys = proto.keys_for("heldout")
    embeddings = phase_a_embeddings(proto, keys, args.weights, args.threads, log)
    trials = hard_impostors(proto, embeddings, neighbours=args.neighbours)
    payload = {"schema": "phase_b_hard_impostors_v1", "reference": "Phase A DINOv2-S ONNX CLS cosine, Phase A preprocessing",
               "reference_sha256": file_sha256(args.weights), "neighbours": args.neighbours,
               "genuine": sum(trial.same for trial in trials), "impostor": sum(not trial.same for trial in trials),
               "trials": [trial_to_list(trial) for trial in trials]}
    payload["trials_sha256"] = hashlib.sha256(json.dumps(payload["trials"]).encode()).hexdigest()
    write_private_json(_outside(args.out), payload)
    log(f"hard view: {payload['genuine']} genuine, {payload['impostor']} impostor")
    return 0


class FrozenMethod:
    def __init__(self, path: Path, cache: FeatureCache):
        self.payload = json.loads(Path(path).read_text())
        if self.payload.get("schema") != "phase_b_method_v1":
            raise ValueError("unknown method schema")
        self.path, self.cache = Path(path), cache
        self.sha256 = file_sha256(path)
        self.specs = [parse_group(text)[0] for text in self.payload["specs"]]
        self.pooling = self.payload["pooling"]
        for name in ("whitening", "head", "checkpoint", "fusion"):
            entry = self.payload.get(name)
            if entry and file_sha256(entry["path"]) != entry["sha256"]:
                raise ValueError(f"{name} file changed since the method was frozen")
        self.whitening = None
        if self.payload.get("whitening"):
            with np.load(self.payload["whitening"]["path"]) as arrays:
                self.whitening = Whitening(arrays["mean"], arrays["projection"])
        self.head = load_head(Path(self.payload["head"]["path"]), self.payload["head"]["sha256"])[0] if self.payload.get("head") else None

    def check_coverage(self, keys):
        """Raise before any scoring (and before the lock) if a crop has no cached features."""
        for spec in self.specs:
            missing = self.cache.missing(spec, keys)
            if missing:
                raise ValueError(f"{self.payload['name']}: {len(missing)} crops have no cached features for {spec.cache_id}")

    def embeddings(self, keys):
        return dict(zip(keys, self._finish(assemble(self.cache, self.specs, keys, self.pooling))))

    def embed_images(self, images, device=None):
        """Embeddings for BGR crops that are not in the cache, through the frozen pipeline.

        Features are rounded to float16 first so a new image is treated exactly
        like a cached one; the backbone (or hash-pinned checkpoint) is loaded once
        per checkpoint and shared across TTA members.
        """
        from .features import POOLINGS, embed_batch, load_backbone, pick_device
        device = pick_device(device)
        checkpoint = self.payload.get("checkpoint")
        models, parts = {}, []
        column = POOLINGS.index(self.pooling)
        for spec in self.specs:
            key = (spec.backbone, spec.size, spec.checkpoint)   # only views of one model at one input size share it
            if key not in models:
                models[key] = load_backbone(spec, checkpoint_path=Path(checkpoint["path"]) if spec.checkpoint else None)
            features = embed_batch(spec, images, models[key], device).astype(np.float16).astype(np.float32)
            parts.append(l2(features[:, column]))
        return self._finish(l2(np.mean(parts, axis=0)))

    def _finish(self, matrix):
        if self.whitening is not None:
            matrix = l2(self.whitening.apply(matrix))
        if self.head is not None:
            matrix = apply_head(self.head, matrix)
        return matrix

    def scores(self, trials, sift_scores=None):
        keys = sorted({key for trial in trials for key in (trial.left, trial.right)})
        cosine = cosine_scores(self.embeddings(keys), trials)
        fusion = self.payload.get("fusion")
        if not fusion:
            return cosine
        if sift_scores is None:
            raise ValueError("method fuses SIFT but no SIFT scores were supplied")
        sift = np.array([sift_scores[f"{trial.left}|{trial.right}"] for trial in trials])
        return apply_logistic(fusion["model"], np.c_[cosine, sift])


def _guard(work_dir: Path, args, methods, log):
    lock = work_dir / LOCK_NAME
    entry = {"at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
             "methods": {method.payload["name"]: method.sha256 for method in methods}, "out": str(args.out)}
    if lock.exists():
        state = json.loads(lock.read_text())
        if not args.override_guard or len(args.reason.strip()) < 10:
            raise ValueError("held-out dogs were already scored for this work directory; the protocol allows one run. "
                             "Re-running needs --override-guard and a --reason of at least ten characters, which is logged.")
        entry["override_reason"] = args.reason.strip()
        state["runs"].append(entry)
        log(f"WARNING: held-out run #{len(state['runs'])}; reason logged: {entry['override_reason']}")
    else:
        state = {"first_run": entry, "runs": [entry]}
    write_private_json(lock, state, overwrite=True)
    return state


def _scored(scores, trials):
    return [ScoredTrial(float(score), trial.same, trial.dog_a, trial.dog_b, trial.near_duplicate, True)
            for score, trial in zip(scores, trials)]


def _views(calibration, test, *, replicates, seed):
    views = {}
    for policy in ("all_genuine", "exclude_near_duplicate_genuine"):
        cal = [item for item in calibration if policy == "all_genuine" or not item.near_duplicate]
        held = [item for item in test if policy == "all_genuine" or not item.near_duplicate]
        report = verification_report([i.score for i in cal], [i.same for i in cal], [i.score for i in held], [i.same for i in held])
        views[policy] = add_cluster_intervals(report, cal, held, replicates=replicates, seed=seed)
    return views


def heldout(args, log):
    proto = Protocol.load(_outside(args.protocol))
    cache = FeatureCache(_outside(args.cache))
    work_dir = _outside(args.work_dir)
    if not work_dir.is_dir():
        raise ValueError("work directory must exist")
    if args.out.exists():
        raise ValueError("refusing to overwrite the held-out report")
    methods = [FrozenMethod(path, cache) for path in args.method]
    hard_payload = json.loads(Path(args.hard).read_text())
    sift = json.loads(Path(args.sift).read_text())["scores"] if args.sift else {}
    trial_sets = {"validation": proto.trials("validation"), "heldout": proto.trials("heldout"),
                  "heldout_hard": [trial_from_list(item) for item in hard_payload["trials"]]}
    needed = sorted({key for trials in trial_sets.values() for trial in trials for key in (trial.left, trial.right)})
    for method in methods:
        method.check_coverage(needed)
    lock_state = _guard(work_dir, args, methods, log)
    report = {"schema": "phase_b_heldout_v1", "protocol_sha256": file_sha256(args.protocol),
              "hard_impostors_sha256": hard_payload["trials_sha256"], "lock": lock_state,
              "thresholds": "calibrated on validation-dog pairs (never train dogs), applied once to held-out pairs",
              "methods": {}}
    for method in methods:
        log(f"scoring {method.payload['name']} ({method.sha256[:12]})")
        scored = {name: _scored(method.scores(trials, sift.get(name)), trials) for name, trials in trial_sets.items()}
        result = {"method": method.payload, "method_file_sha256": method.sha256, "views": {}}
        for view in ("heldout", "heldout_hard"):
            log(f"  intervals: {view}")
            result["views"][view] = _views(scored["validation"], scored[view], replicates=args.bootstrap, seed=proto.settings.seed)
        report["methods"][method.payload["name"]] = result
    write_private_json(args.out, report)
    log(f"held-out report written: {args.out}")
    return 0


def validate(args, log):
    from .scoring import evaluate_trials
    proto = Protocol.load(_outside(args.protocol))
    method = FrozenMethod(args.method, FeatureCache(_outside(args.cache)))
    trials = proto.trials("validation")
    sift = json.loads(Path(args.sift).read_text())["scores"]["validation"] if args.sift else None
    scores = method.scores(trials, sift)
    metrics = evaluate_trials(scores, trials)
    payload = {"stage": "validate", "cohort": "validation", "method": method.payload["name"], "method_file_sha256": method.sha256,
               "metrics": {view: value.row() for view, value in metrics.items()},
               "scores": {"validation": {f"{trial.left}|{trial.right}": float(score) for trial, score in zip(trials, scores)}}}
    write_private_json(_outside(args.out), payload)
    log(f"{method.payload['name']}: {payload['metrics']['exclude_near_duplicate_genuine']}")
    return 0


def run(args, log):
    return {"freeze": freeze, "validate": validate, "hard-impostors": hard_view, "heldout": heldout}[args.command](args, log)

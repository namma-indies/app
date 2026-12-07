"""Phase B synthetic tests: generated pixels, tiny untrained models, no downloads."""

import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

torch = pytest.importorskip("torch")
timm = pytest.importorskip("timm")

from noseprint.challenge import Trial
from noseprint.phase_b import features, heads, heldout, protocol, scoring, sweep, train

TINY = "resnet10t"   # untrained timm CNN, test only; never a licence-reviewed research backbone


@pytest.fixture(autouse=True)
def tiny_backbone(monkeypatch):
    monkeypatch.setitem(features.BACKBONES, TINY, {"licence": "test-only", "family": "cnn", "norm": "imagenet"})
    monkeypatch.setattr(features, "pick_device", lambda preferred=None: torch.device("cpu"))


def dog_image(rng, base, size=64):
    noise = rng.integers(-18, 18, base.shape, dtype=np.int16)
    image = np.clip(base.astype(np.int16) + noise, 0, 255).astype(np.uint8)
    shift = int(rng.integers(-3, 4))
    return np.roll(image, shift, axis=1)


@pytest.fixture
def challenge_root(tmp_path):
    rng = np.random.default_rng(7)
    root = tmp_path / "dir_train"
    for dog in range(60):
        base = np.full((64, 64, 3), 120, np.uint8)
        for _ in range(25):
            centre = (int(rng.integers(4, 60)), int(rng.integers(4, 60)))
            colour = int(rng.integers(30, 230))
            cv2.circle(base, centre, int(rng.integers(2, 7)), (colour, colour, colour), -1, cv2.LINE_AA)
        folder = root / str(dog)
        folder.mkdir(parents=True)
        for photo in range(2 + dog % 2):
            assert cv2.imwrite(str(folder / f"{dog}_photo{photo}.jpg"), dog_image(rng, base))
    return root


@pytest.fixture
def frozen_protocol(challenge_root, tmp_path):
    payload = protocol.build_protocol(challenge_root, protocol.ProtocolSettings(validation_fraction=0.2))
    path = tmp_path / "protocol.json"
    protocol.write_private_json(path, payload)
    return protocol.Protocol.load(path), path


def test_split_is_deterministic_and_disjoint():
    dogs = [str(index) for index in range(100)]
    train, validation = protocol.split_calibration(dogs, seed=236, validation_fraction=0.2)
    again = protocol.split_calibration(list(reversed(dogs)), seed=236, validation_fraction=0.2)
    assert (train, validation) == again
    assert len(validation) == 20 and not set(train) & set(validation)
    assert protocol.split_calibration(dogs, seed=1, validation_fraction=0.2) != (train, validation)


def test_protocol_matches_phase_a_cohorts_and_pairs(frozen_protocol, challenge_root):
    proto, _ = frozen_protocol
    assert len(proto.cohorts["heldout"]) == 30 and len(proto.cohorts["train"]) == 24 and len(proto.cohorts["validation"]) == 6
    heldout_trials = proto.trials("heldout")
    genuine = [trial for trial in heldout_trials if trial.same]
    assert len(heldout_trials) == 6 * len(genuine)
    assert all(trial.dog_a != trial.dog_b for trial in heldout_trials if not trial.same)
    validation_dogs = set(proto.cohorts["validation"])
    assert all({trial.dog_a, trial.dog_b} <= validation_dogs for trial in proto.trials("validation"))
    assert proto.payload["cohort_sha256"]["test"] != proto.payload["cohort_sha256"]["calibration"]


def test_hard_impostors_keep_ratio_and_avoid_same_dog(frozen_protocol):
    proto, _ = frozen_protocol
    rng = np.random.default_rng(1)
    embeddings = {key: rng.normal(size=16) for key in proto.keys_for("heldout")}
    trials = protocol.hard_impostors(proto, embeddings, neighbours=3)
    genuine = [trial for trial in trials if trial.same]
    impostors = [trial for trial in trials if not trial.same]
    assert len(impostors) == 3 * len(genuine)
    assert all(trial.dog_a != trial.dog_b for trial in impostors)
    pairs = {tuple(sorted((trial.left, trial.right))) for trial in trials}
    assert len(pairs) == len(trials)
    with pytest.raises(ValueError):
        protocol.hard_impostors(proto, {}, neighbours=3)


@pytest.mark.parametrize("color", ["rgb", "gray", "clahe", "gray_clahe"])
@pytest.mark.parametrize("resize", ["full", "center"])
def test_preprocess_shapes_and_flip(color, resize):
    rng = np.random.default_rng(0)
    crop = rng.integers(0, 255, (90, 70, 3), dtype=np.uint8)
    spec = features.FeatureSpec(TINY, size=64, resize=resize, color=color)
    tensor = features.preprocess(crop, spec)
    flipped = features.preprocess(crop, features.FeatureSpec(TINY, size=64, resize=resize, color=color, flip=True))
    assert tensor.shape == (3, 64, 64) and tensor.dtype == np.float32
    np.testing.assert_allclose(tensor[:, :, ::-1], flipped, atol=1e-6)
    if color.startswith("gray"):
        np.testing.assert_allclose(tensor[0] * 0.229 + 0.485, tensor[1] * 0.224 + 0.456, atol=1e-5)


def test_spec_rejects_unlisted_backbone_and_round_trips():
    with pytest.raises(ValueError):
        features.FeatureSpec("some_unreviewed_model")
    spec = features.FeatureSpec(TINY, size=96, resize="center", color="clahe", flip=True, checkpoint="ab" * 32)
    assert sweep.parse_spec(sweep.spec_text(spec)) == spec
    assert sweep.parse_group(f"{TINY}@64+{TINY}@64:full:rgb:flip") == [features.FeatureSpec(TINY, 64), features.FeatureSpec(TINY, 64, flip=True)]


def test_feature_cache_round_trip_and_no_overwrite(tmp_path):
    cache = features.FeatureCache(tmp_path)
    spec = features.FeatureSpec(TINY, size=64)
    matrix = np.random.default_rng(0).normal(size=(5, 3, 8)).astype(np.float32)
    cache.save(spec, [f"d/{i}.jpg" for i in range(5)], matrix, {"count": 5})
    keys, loaded = cache.load(spec)
    assert keys[1] == "d/1.jpg" and np.allclose(loaded, matrix, atol=1e-2)
    with pytest.raises(ValueError):
        cache.save(spec, keys, matrix, {})


def test_pool_tokens_shapes():
    vit = torch.randn(2, 1 + 4 + 9, 6)
    pooled = features.pool_tokens(vit, 5, "vit")
    assert pooled.shape == (2, 3, 6) and torch.allclose(pooled[:, 0], vit[:, 0])
    cnn = torch.rand(2, 6, 3, 3)
    pooled = features.pool_tokens(cnn, 0, "cnn")
    assert pooled.shape == (2, 3, 6) and torch.allclose(pooled[:, 0], pooled[:, 1])


def test_extract_caches_and_detects_changed_pixels(frozen_protocol, tmp_path):
    proto, _ = frozen_protocol
    (tmp_path / "cache").mkdir()
    cache = features.FeatureCache(tmp_path / "cache")
    spec = features.FeatureSpec(TINY, size=64)
    model = timm.create_model(TINY, pretrained=False, num_classes=0)
    keys = proto.keys_for("validation")
    cached_keys, matrix = features.extract(spec, proto.crops, keys, cache, model=model, batch_size=4)
    assert cached_keys == keys and matrix.shape[0] == len(keys) and cache.has(spec)
    # A later extraction for more crops extends the same file instead of skipping it.
    all_keys = proto.keys
    assert cache.missing(spec, all_keys) and not cache.covers(spec, all_keys) and cache.covers(spec, keys)
    again_keys, again = features.extract(spec, proto.crops, all_keys, cache, model=model, batch_size=4)
    assert set(again_keys) == set(all_keys) and cache.covers(spec, all_keys)
    assert np.array_equal(again[: len(keys)], matrix.astype(np.float16).astype(np.float32))
    with pytest.raises(ValueError, match="already cached"):
        cache.extend(spec, keys[:1], matrix[:1], {})
    with pytest.raises(ValueError, match="not in the feature cache"):
        scoring.assemble(cache, [spec], ["no-such-crop"], "mean")
    crops = dict(proto.crops)
    crops[keys[0]] = {**crops[keys[0]], "digest": "0" * 64}
    (tmp_path / "cache2").mkdir()
    cache2 = features.FeatureCache(tmp_path / "cache2")
    with pytest.raises(ValueError, match="changed"):
        features.extract(spec, crops, keys, cache2, model=model, batch_size=4)


def test_quick_metrics_and_whitening():
    rng = np.random.default_rng(3)
    scores = np.r_[rng.normal(2, 1, 500), rng.normal(0, 1, 5000)]
    labels = np.r_[np.ones(500, bool), np.zeros(5000, bool)]
    metrics = scoring.quick_metrics(scores, labels)
    assert 0.85 < metrics.auc < 1 and metrics.fnmr[1e-3] >= metrics.fnmr[1e-2]
    assert metrics.key == (metrics.fnmr[1e-3], metrics.fnmr[1e-2], -metrics.auc)
    matrix = rng.normal(size=(200, 10)) * np.r_[np.ones(5) * 10, np.ones(5)]
    whitening = scoring.Whitening.fit(matrix, dims=4)
    out = whitening.apply(matrix)
    assert out.shape == (200, 4) and np.allclose(np.cov(out.T), np.eye(4), atol=0.2)


def test_margin_heads_and_losses():
    torch.manual_seed(0)
    x = torch.randn(12, 16)
    y = torch.arange(6).repeat_interleave(2)
    for kind in ("arcface", "cosface", "circle"):
        classifier = heads.CosineClassifier(16, 6, kind=kind, scale=10.0, margin=0.3, sub_centers=2)
        logits = classifier(x, y)
        plain = classifier.cosine(x) * 10.0
        assert logits.shape == (12, 6)
        target = logits[torch.arange(12), y]
        assert (target <= plain[torch.arange(12), y] + 1e-5).all()
    assert heads.batch_hard_triplet(x, y) > 0 and torch.isfinite(heads.pairwise_circle_loss(x, y))
    # Circle classifier: the adaptive weights are constants, so a non-target cosine in
    # (-margin, 0) still gets a positive slope and is pushed down, not toward zero.
    circle = heads.CosineClassifier(16, 6, kind="circle", scale=10.0, margin=0.3, sub_centers=1)
    cos = torch.full((12, 6), -0.1, requires_grad=True)
    circle.cosine = lambda _x: cos
    non_target = ~torch.nn.functional.one_hot(y, 6).bool()
    circle(x, y)[non_target].sum().backward()
    assert (cos.grad[non_target] > 0).all()
    assert heads.GeM()(torch.rand(2, 4, 3, 3)).shape == (2, 4)
    assert heads.batch_hard_triplet(x, torch.zeros(12, dtype=torch.long)) == 0


def test_pairwise_circle_loss_reduces_per_anchor():
    torch.manual_seed(1)
    x = torch.randn(9, 8)
    y = torch.tensor([0, 0, 0, 1, 1, 2, 2, 3, 4])  # dog 3 and dog 4 have no positive
    margin, gamma = 0.35, 64.0
    sim = torch.nn.functional.normalize(x) @ torch.nn.functional.normalize(x).T
    expected = []
    for i in range(7):
        pos = [sim[i, j] for j in range(9) if j != i and y[j] == y[i]]
        neg = [sim[i, j] for j in range(9) if y[j] != y[i]]
        lp = torch.stack([-gamma * (1 + margin - s).clamp(min=0) * (s - (1 - margin)) for s in pos])
        ln = torch.stack([gamma * (s + margin).clamp(min=0) * (s - margin) for s in neg])
        expected.append(torch.nn.functional.softplus(torch.logsumexp(lp, 0) + torch.logsumexp(ln, 0)))
    loss = heads.pairwise_circle_loss(x, y, margin, gamma)
    assert torch.allclose(loss, torch.stack(expected).mean(), atol=1e-5)
    x.requires_grad_(True)
    heads.pairwise_circle_loss(x, y, margin, gamma).backward()
    assert torch.isfinite(x.grad).all()
    assert heads.pairwise_circle_loss(x, torch.zeros(9, dtype=torch.long)) == 0


def test_identity_sampler_and_schedule():
    labels = [index // 3 for index in range(30)]
    batches = train.identity_batches(labels, ids_per_batch=4, per_id=2, rng=np.random.default_rng(0))
    assert all(len(batch) == 8 for batch in batches[:-1])
    covered = {labels[index] for batch in batches for index in batch}
    assert covered == set(range(10))
    config = train.TrainConfig(TINY, "dino", warmup_iters=10, delay_epochs=1, epochs=3)
    assert train.lr_factor(0, 0, 10, config) == pytest.approx(0.1)
    assert train.lr_factor(10, 1, 10, config) == pytest.approx(1.0)
    assert train.lr_factor(19, 1, 10, config) < 0.6
    assert train.lr_factor(29, 2, 10, config) < 0.01


def test_paper_recipe_records_deviations():
    class Args:
        backbone, recipe, size, color, seed, no_pretrained = TINY, "paper", 64, "rgb", 1, True
    config = train.TrainConfig.from_args(Args())
    assert config.kind == "cosface" and config.triplet == 1.0 and config.circle_pair == 1.0 and config.pooling == "gem"
    assert config.circle_margin == 0.35 and config.circle_gamma == 64.0
    assert any("IBN" in item for item in config.deviations)
    train.build_augmentation(config)(torch.zeros(3, 64, 64, dtype=torch.uint8))


def test_logistic_fusion_recovers_informative_feature():
    rng = np.random.default_rng(5)
    y = rng.random(2000) < 0.3
    x = np.c_[np.where(y, 1.5, 0) + rng.normal(size=2000), rng.normal(size=2000)]
    model = sweep.fit_logistic(x, y)
    assert abs(model["weights"][0]) > 5 * abs(model["weights"][1])
    fused = sweep.apply_logistic(model, x)
    assert scoring.quick_metrics(fused, y).auc > 0.8


def test_embed_images_loads_one_model_per_backbone_and_size(tmp_path, monkeypatch):
    specs = [f"{TINY}@64:full:rgb", f"{TINY}@64:full:rgb:flip", f"{TINY}@48:full:rgb"]
    path = tmp_path / "method.json"
    path.write_text(json.dumps({"schema": "phase_b_method_v1", "name": "two-sizes", "specs": specs, "pooling": "mean"}))
    (tmp_path / "cache").mkdir()
    loaded = []

    def fake_load(spec, *, pretrained=True, checkpoint_path=None):
        loaded.append((spec.backbone, spec.size, spec.checkpoint))
        return timm.create_model(TINY, pretrained=False, num_classes=0)

    monkeypatch.setattr(features, "load_backbone", fake_load)
    method = heldout.FrozenMethod(path, features.FeatureCache(tmp_path / "cache"))
    out = method.embed_images([np.zeros((80, 90, 3), np.uint8), np.full((70, 70, 3), 200, np.uint8)], device="cpu")
    assert out.shape[0] == 2 and np.allclose(np.linalg.norm(out, axis=1), 1)
    assert loaded == [(TINY, 64, ""), (TINY, 48, "")]   # the flip view shares the 64 px model


def test_fusion_folds_keep_both_dogs_of_a_pair(frozen_protocol, tmp_path):
    proto, proto_path = frozen_protocol
    trials = proto.trials("validation")
    rng = np.random.default_rng(3)
    scores = {f"{t.left}|{t.right}": float((1.0 if t.same else 0.0) + rng.normal(scale=0.4)) for t in trials}
    sift = {pair: float(rng.random()) for pair in scores}
    (tmp_path / "scores.json").write_text(json.dumps({"scores": {"validation": scores}}))
    (tmp_path / "sift.json").write_text(json.dumps({"scores": {"validation": sift}}))
    args = SimpleNamespace(protocol=proto_path, scores=tmp_path / "scores.json", sift=tmp_path / "sift.json",
                           out=tmp_path / "fusion.json")
    assert sweep.fusion(args, lambda _m: None) == 0
    payload = json.loads((tmp_path / "fusion.json").read_text())
    rows = payload["rows"]
    omitted = payload["cross_fold_pairs_omitted"]
    assert omitted > 0
    assert rows["fused_two_fold"]["all_genuine"]["genuine"] == rows["cosine_only"]["all_genuine"]["genuine"]
    assert rows["fused_two_fold"]["all_genuine"]["impostor"] == rows["cosine_only"]["all_genuine"]["impostor"] - omitted
    assert rows["cosine_only_within_folds"]["all_genuine"]["impostor"] == rows["fused_two_fold"]["all_genuine"]["impostor"]


def test_finetune_freeze_and_single_heldout_run(frozen_protocol, tmp_path, monkeypatch):
    proto, proto_path = frozen_protocol
    run_dir = tmp_path / "run"
    cache_dir = tmp_path / "cache"
    cache_dir.mkdir()
    logs = []
    argv = ["finetune", "--protocol", str(proto_path), "--run-dir", str(run_dir), "--backbone", TINY, "--recipe", "dino",
            "--size", "64", "--epochs", "2", "--workers", "0", "--ids-per-batch", "4", "--per-id", "2", "--device", "cpu",
            "--no-pretrained"]
    from noseprint.phase_b.cli import main
    assert main(argv) == 0
    assert main(argv) == 0   # resumes without error from last.pt
    summary = json.loads((run_dir / "summary.json").read_text())
    history = [json.loads(line) for line in (run_dir / "history.jsonl").read_text().splitlines()]
    assert len(history) == 2 and all("train_img_per_s" in record for record in history)
    sha = summary["best_sha256"]
    spec_text = f"{TINY}@64:full:rgb:ckpt={sha}"
    assert main(["extract", "--protocol", str(proto_path), "--cache", str(cache_dir), "--backbone", TINY, "--size", "64",
                 "--checkpoint", str(run_dir / "best.pt"), "--checkpoint-sha", sha, "--device", "cpu"]) == 0
    method = tmp_path / "method.json"
    assert main(["freeze", "--name", "tiny", "--group", spec_text, "--pooling", "cls", "--checkpoint", str(run_dir / "best.pt"),
                 "--protocol", str(proto_path), "--cache", str(cache_dir), "--out", str(method)]) == 0
    payload = json.loads(method.read_text())
    assert payload["checkpoint"]["sha256"] == sha and len(payload["method_sha256"]) == 64
    hard = tmp_path / "hard.json"
    rng = np.random.default_rng(2)
    trials = protocol.hard_impostors(proto, {key: rng.normal(size=4) for key in proto.keys_for("heldout")}, neighbours=2)
    hard_payload = {"trials": [protocol.trial_to_list(trial) for trial in trials], "trials_sha256": "x" * 64}
    hard.write_text(json.dumps(hard_payload))
    work = tmp_path / "work"
    work.mkdir()
    base = ["heldout", "--protocol", str(proto_path), "--cache", str(cache_dir), "--method", str(method), "--hard", str(hard),
            "--work-dir", str(work), "--bootstrap", "20"]
    assert main(base + ["--out", str(tmp_path / "heldout-1.json")]) == 0
    report = json.loads((tmp_path / "heldout-1.json").read_text())
    views = report["methods"]["tiny"]["views"]
    assert set(views) == {"heldout", "heldout_hard"}
    assert views["heldout"]["exclude_near_duplicate_genuine"]["roc_auc"] is not None
    assert views["heldout"]["all_genuine"]["roc_auc_ci95"] is not None
    with pytest.raises(SystemExit):
        main(base + ["--out", str(tmp_path / "heldout-2.json")])
    with pytest.raises(SystemExit):
        main(base + ["--out", str(tmp_path / "heldout-2.json"), "--override-guard", "--reason", "short"])
    assert main(base + ["--out", str(tmp_path / "heldout-3.json"), "--override-guard", "--reason", "synthetic test of the guard"]) == 0
    lock = json.loads((work / heldout.LOCK_NAME).read_text())
    assert len(lock["runs"]) == 2 and lock["runs"][1]["override_reason"] == "synthetic test of the guard"
    # verify: a reviewer-supplied pair scored with the frozen method, 1:N against validation photos; no lock change.
    genuine = next(trial for trial in proto.trials("validation") if trial.same)
    left, right = (Path(proto.crops[key]["path"]) for key in (genuine.left, genuine.right))
    height, width = cv2.imread(str(left)).shape[:2]
    out = tmp_path / "verify.json"
    assert main(["verify", str(left), str(right), "--box-a", "0", "0", str(width), str(height), "--box-b", "0", "0", str(width),
                 str(height), "--nose-confirmed", "--occlusion-a", "clear", "--occlusion-b", "clear", "--protocol", str(proto_path),
                 "--cache", str(cache_dir), "--method", str(method), "--gallery", "validation", "--device", "cpu",
                 "--out", str(out)]) == 0
    payload = json.loads(out.read_text())
    entry = payload["methods"]["tiny"]
    gallery = payload["gallery"]["images"]
    # The two originals are validation crops here, so they must have been dropped from their own gallery.
    assert gallery == len(proto.keys_for("validation")) - 2 and payload["gallery"]["excluded_as_supplied_photographs"] == 2
    assert payload["captures"]["left"]["bbox_xywh"] == [0, 0, width, height]
    assert set(entry["thresholds"]) == {"0.001", "0.01"} and set(entry["pair"]["passes"]) == {"0.001", "0.01"}
    assert all(isinstance(flag, bool) for flag in entry["pair"]["passes"].values())
    for side in ("left_as_probe", "right_as_probe"):
        rank = entry["rank"][side]
        assert 1 <= rank["rank"] <= gallery + 1 and rank["rank"] == rank["distractor_images_above"] + 1
        assert rank["best_distractor_score"] < 1 - 1e-4   # no self-match left in the gallery
        assert rank["distractor_dogs_above"] <= rank["distractor_images_above"]
    assert abs(entry["pair"]["score"] - entry["rank"]["left_as_probe"]["true_partner_score"]) < 1e-6
    assert entry["input"]["crop_height_width"] == [[height, width], [height, width]]
    assert json.loads((work / heldout.LOCK_NAME).read_text()) == lock

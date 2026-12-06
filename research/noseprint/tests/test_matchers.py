import hashlib
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from noseprint import matchers
from noseprint.matchers import DinoV2Matcher, SiftFeatures, SiftMatcher, normalize_embedding, preprocess_dinov2


def test_sift_finds_geometric_repeat_and_rejects_different_texture(texture):
    matcher = SiftMatcher()
    image = texture(1)
    transform = cv2.getRotationMatrix2D((240, 160), 4, 0.96)
    repeat = cv2.warpAffine(image, transform, (480, 320), borderMode=cv2.BORDER_REFLECT)
    left, right, impostor = [matcher.describe(crop) for crop in (image, repeat, texture(42))]
    genuine = matcher.compare(left, right)
    different = matcher.compare(left, impostor)
    assert 0.1 < genuine <= 1.0
    assert genuine > different + 0.05
    assert matcher.compare(left, left) > 0.9


def test_sift_blank_and_degenerate_features_are_zero():
    matcher = SiftMatcher()
    blank = matcher.describe(np.full((320, 480, 3), 128, np.uint8))
    assert matcher.compare(blank, blank) == 0
    rng = np.random.default_rng(4)
    points = np.c_[np.linspace(0, 1, 12), np.zeros(12)].astype(np.float32)
    features = SiftFeatures(points, rng.normal(size=(12, 128)).astype(np.float32))
    assert matcher.compare(features, features) == 0


def test_dino_preprocessing_preserves_aspect_and_rgb_channel_order():
    # A square warp would include red side bands. The defined centre crop does not.
    image = np.zeros((256, 512, 3), np.uint8)
    image[:, :128] = (0, 0, 255)
    image[:, 384:] = (0, 0, 255)
    result = preprocess_dinov2(image)
    assert result.shape == (1, 3, 224, 224)
    assert result.dtype == np.float32
    np.testing.assert_allclose(result[0, :, 100, 100], -np.array([0.485, 0.456, 0.406]) /
                               np.array([0.229, 0.224, 0.225]), rtol=1e-6)
    blue = np.full((300, 300, 3), (255, 0, 0), np.uint8)
    assert preprocess_dinov2(blue)[0, 2, 0, 0] > 2
    assert preprocess_dinov2(blue)[0, 0, 0, 0] < -2


@pytest.mark.parametrize("output", [np.zeros((1, 384)), np.zeros((1, 385)), np.zeros((1, 257, 384)),
                                    np.full((1, 384), np.nan)])
def test_invalid_global_embeddings_are_not_silent_scores(output):
    with pytest.raises(ValueError):
        normalize_embedding(output)


def test_dino_unit_norm_and_cosine():
    embedding = normalize_embedding(np.arange(384)[None])
    assert np.linalg.norm(embedding) == pytest.approx(1)
    assert DinoV2Matcher.compare(embedding, embedding) == pytest.approx(1)
    assert DinoV2Matcher.compare(embedding, -embedding) == pytest.approx(-1)


def test_unlicensed_or_unpinned_weights_are_refused_before_runtime_import(tmp_path):
    path = tmp_path / "arbitrary.onnx"
    path.write_bytes(b"not the licensed model")
    with pytest.raises(ValueError, match="checksum"):
        DinoV2Matcher(path)


def test_onnx_adapter_contract_with_fake_session(tmp_path, monkeypatch, texture):
    path = tmp_path / "fake.onnx"
    path.write_bytes(b"test double")
    monkeypatch.setattr(matchers, "DINO_SHA256", hashlib.sha256(path.read_bytes()).hexdigest())
    calls = []

    class Session:
        def __init__(self, *args, **kwargs):
            assert kwargs["providers"] == ["CPUExecutionProvider"]

        def get_inputs(self):
            return [SimpleNamespace(name="input", type="tensor(float)")]

        def get_outputs(self):
            return [SimpleNamespace(name="output")]

        def run(self, names, inputs):
            assert names == ["output"]
            assert inputs["input"].shape == (1, 3, 224, 224)
            calls.append(True)
            return [np.arange(384, dtype=np.float32)[None]]

    import sys
    monkeypatch.setitem(sys.modules, "onnxruntime", SimpleNamespace(InferenceSession=Session, SessionOptions=SimpleNamespace))
    matcher = DinoV2Matcher(path)
    assert matcher.describe(texture()).shape == (384,)
    assert calls == [True]


@pytest.mark.weights
@pytest.mark.skipif(os.environ.get("NOSEPRINT_RUN_WEIGHT_TESTS") != "1", reason="local weights smoke is opt-in; no download")
def test_optional_real_onnx_smoke(texture):
    value = os.environ.get("NOSEPRINT_DINOV2_WEIGHTS")
    if not value or not Path(value).is_file() or importlib.util.find_spec("onnxruntime") is None:
        pytest.skip("set a pinned local ONNX path and install optional requirements")
    matcher = DinoV2Matcher(Path(value))
    vector = matcher.describe(texture())
    assert vector.shape == (384,)
    assert np.isfinite(vector).all()
    assert matcher.compare(vector, vector) == pytest.approx(1, abs=1e-5)

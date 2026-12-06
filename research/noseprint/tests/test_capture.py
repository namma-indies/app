import cv2
import numpy as np
import pytest

from noseprint.capture import QualityConfig, check_capture


def test_sharp_reviewed_crop_passes_at_native_resolution(texture, annotation):
    result = check_capture(texture(), annotation)
    assert result.accepted
    assert result.crop.shape == (320, 480, 3)
    assert result.metrics["native_width"] == 480
    assert result.metrics["laplacian_variance"] > 60
    assert result.report()["localization"] == "human_bbox_v1"


def test_strong_blur_fails(texture, annotation):
    blurry = cv2.GaussianBlur(texture(), (41, 41), 12)
    result = check_capture(blurry, annotation)
    assert "blurry_or_textureless" in result.reasons
    assert not result.accepted
    assert result.crop is None


def test_small_image_is_not_rescued_by_upsampling(texture):
    image = texture(width=240, height=160)
    result = check_capture(image, {"bbox_xywh": [0, 0, 240, 160], "nose_confirmed": True, "occlusion": "clear"})
    assert "nose_too_small" in result.reasons


@pytest.mark.parametrize("value, reason", [("occluded", "occluded"), ("unknown", "occlusion_not_reviewed"),
                                           (None, "occlusion_not_reviewed")])
def test_occlusion_requires_explicit_review(texture, annotation, value, reason):
    result = check_capture(texture(), {**annotation, "occlusion": value})
    assert reason in result.reasons
    assert result.crop is None


def test_all_measurable_failures_are_reported(texture, annotation):
    result = check_capture(np.zeros_like(texture()), {**annotation, "nose_confirmed": False, "occlusion": "occluded"})
    assert set(result.reasons) == {"nose_not_confirmed", "occluded", "blurry_or_textureless", "underexposed"}


def test_glare_is_a_separate_reason(texture, annotation):
    image = texture()
    image[:160] = 255
    result = check_capture(image, annotation)
    assert "glare_or_overexposed" in result.reasons


@pytest.mark.parametrize("box", [[0, 0, 999, 320], [-1, 0, 480, 320], [0, 0, 0, 320],
                                 [False, 0, 480, 320], [0, 0, 1.5, 320], None])
def test_invalid_localization_never_clamps_silently(texture, annotation, box):
    result = check_capture(texture(), {**annotation, "bbox_xywh": box})
    assert not result.accepted
    assert result.crop is None


def test_missing_annotations_and_unreadable_images_fail(texture):
    assert check_capture(texture(), None).reasons == ["missing_annotation"]
    assert check_capture(None, {}).reasons == ["unreadable_image"]


@pytest.mark.parametrize("kwargs", [{"min_width": 0}, {"min_laplacian_variance": float("nan")},
                                    {"max_shadow_fraction": 1.1}])
def test_quality_configuration_validation(kwargs):
    with pytest.raises(ValueError):
        QualityConfig(**kwargs)

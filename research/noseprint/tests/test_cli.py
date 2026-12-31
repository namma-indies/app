import json
import os
import stat
import subprocess
import sys

import cv2

from noseprint.cli import main


def test_quality_saves_only_reviewed_passes_and_private_outputs(tmp_path, texture):
    path = tmp_path / "synthetic.png"
    cv2.imwrite(str(path), texture())
    output, crop = tmp_path / "quality.json", tmp_path / "crop.png"
    assert main(["quality", str(path), "--box", "0", "0", "480", "320", "--nose-confirmed", "--occlusion", "clear",
                 "--out", str(output), "--save-crop", str(crop)]) == 0
    assert json.loads(output.read_text())["accepted"]
    assert stat.S_IMODE(output.stat().st_mode) == 0o600
    assert stat.S_IMODE(crop.stat().st_mode) == 0o600
    assert cv2.imread(str(crop)).shape == (320, 480, 3)


def test_verify_reports_quality_failure_before_loading_any_weights(tmp_path, texture, capsys):
    path = tmp_path / "synthetic.png"
    cv2.imwrite(str(path), texture())
    assert main(["verify", str(path), str(path), "--box-a", "0", "0", "480", "320",
                 "--box-b", "0", "0", "480", "320"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["scores"] == {}
    assert "occlusion_not_reviewed" in report["captures"][0]["reasons"]


def test_end_to_end_sift_cli_with_synthetic_cohort(cohort, tmp_path):
    root, annotations = cohort
    annotation_path, output = tmp_path / "review.json", tmp_path / "metrics.json"
    annotation_path.write_text(json.dumps(annotations))
    assert main(["evaluate", str(root), "--annotations", str(annotation_path), "--matcher", "sift", "--out", str(output)]) == 0
    report = json.loads(output.read_text())
    assert report["protocols"]["dog_holdout"]["sift"]["verification"]["roc_auc"] is not None


def test_core_import_does_not_require_optional_runtime():
    result = subprocess.run([sys.executable, "-c", "import sys; import noseprint.cli; assert 'onnxruntime' not in sys.modules"],
                            capture_output=True, text=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert result.returncode == 0, result.stderr

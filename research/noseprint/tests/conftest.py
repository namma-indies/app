"""All test pictures are generated arrays. No real photographs or downloads."""

import socket

import cv2
import numpy as np
import pytest


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refused(*args, **kwargs):
        raise AssertionError("bench tests must not open network connections")
    monkeypatch.setattr(socket.socket, "connect", refused)


@pytest.fixture
def texture():
    def generate(seed=0, width=480, height=320):
        rng = np.random.default_rng(seed)
        image = np.full((height, width, 3), 140, dtype=np.uint8)
        for _ in range(220):
            center = (int(rng.integers(4, width - 4)), int(rng.integers(4, height - 4)))
            color = int(rng.integers(25, 235))
            cv2.circle(image, center, int(rng.integers(2, 9)), (color, color, color), -1, cv2.LINE_AA)
        return image
    return generate


@pytest.fixture
def annotation():
    return {"bbox_xywh": [0, 0, 480, 320], "nose_confirmed": True, "occlusion": "clear"}


@pytest.fixture
def cohort(tmp_path, texture):
    root = tmp_path / "captures"
    root.mkdir()
    manifest = {"schema_version": 1, "sessions": {}, "frames": {}}
    for dog in range(4):
        for session in range(2):
            directory = root / f"dog_{dog}" / f"2026-01-{session + 1:02}"
            directory.mkdir(parents=True)
            key = directory.relative_to(root).as_posix()
            manifest["sessions"][key] = {"condition": "sedated" if session == 0 else "awake",
                                         "capture_seconds": 12}
            for frame in range(2):
                # Unique synthetic pixels for each original capture.
                image = texture(seed=dog * 10 + session * 2 + frame)
                path = directory / f"frame_{frame}.png"
                assert cv2.imwrite(str(path), image)
                manifest["frames"][path.relative_to(root).as_posix()] = {
                    "bbox_xywh": [0, 0, 480, 320], "nose_confirmed": True, "occlusion": "clear"}
    return root, manifest

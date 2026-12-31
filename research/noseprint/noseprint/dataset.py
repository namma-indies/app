"""Local folder inventory and reviewed annotations; never talks to the app."""

import hashlib
import json
import math
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

from .capture import CaptureResult, QualityConfig, check_capture, read_image


IMAGE_SUFFIXES = {".jpg", ".jpeg", ".png", ".webp"}


@dataclass
class Frame:
    path: Path
    relative: str
    dog: str
    session: str
    quality: CaptureResult
    pixel_sha256: str | None


@dataclass
class Session:
    dog: str
    name: str
    metadata: dict = field(default_factory=dict)
    frames: list[Frame] = field(default_factory=list)

    @property
    def key(self):
        return f"{self.dog}/{self.name}"

    @property
    def accepted(self):
        return [frame for frame in self.frames if frame.quality.accepted]


@dataclass
class Dataset:
    sessions: list[Session]
    fingerprint: str

    @property
    def frames(self):
        return [frame for session in self.sessions for frame in session.frames]


def pixel_digest(image):
    digest = hashlib.sha256(str(image.shape).encode())
    digest.update(image.tobytes())
    return digest.hexdigest()


def _key_parts(key, count):
    if not isinstance(key, str):
        raise ValueError("annotation keys must be relative POSIX paths")
    path = PurePosixPath(key)
    parts = path.parts
    if path.is_absolute() or len(parts) != count or path.as_posix() != key or any(
        part in (".", "..") or part.startswith(".") or "\\" in part for part in parts
    ):
        raise ValueError("annotation key must have exactly dog/session[/frame] components")
    return parts


def _metadata(value):
    if not isinstance(value, dict):
        raise ValueError("session metadata must be an object")
    result = {key: value[key] for key in ("condition", "phone_model", "lighting", "capture_seconds") if key in value}
    if result.get("condition", "unknown") not in ("awake", "sedated", "unknown"):
        raise ValueError("condition must be awake, sedated or unknown")
    duration = result.get("capture_seconds")
    if duration is not None and (type(duration) not in (int, float) or not math.isfinite(duration) or duration < 0):
        raise ValueError("capture_seconds must be a finite nonnegative duration")
    return result


def load_dataset(root: Path, annotations: dict, config=QualityConfig()):
    if not root.is_dir():
        raise ValueError("dataset root must be a local directory")
    if not isinstance(annotations, dict) or annotations.get("schema_version") != 1:
        raise ValueError("annotations require schema_version 1")
    frame_annotations = annotations.get("frames", {})
    session_annotations = annotations.get("sessions", {})
    if not isinstance(frame_annotations, dict) or not isinstance(session_annotations, dict):
        raise ValueError("frames and sessions annotations must be objects")
    for key in frame_annotations:
        _key_parts(key, 3)
    sessions = {}
    # Explicit attempts include sessions with no saved frame, including timeouts.
    for key, metadata in session_annotations.items():
        dog, name = _key_parts(key, 2)
        sessions[key] = Session(dog, name, _metadata(metadata))
    seen_frames = set()
    seen_pixels = {}
    for dog_path in sorted(root.iterdir()):
        if dog_path.name.startswith(".") or not dog_path.is_dir():
            continue
        if dog_path.is_symlink():
            raise ValueError("dataset dog directories must not be symlinks")
        for session_path in sorted(dog_path.iterdir()):
            if session_path.name.startswith(".") or not session_path.is_dir():
                continue
            if session_path.is_symlink():
                raise ValueError("dataset session directories must not be symlinks")
            key = f"{dog_path.name}/{session_path.name}"
            session = sessions.setdefault(key, Session(dog_path.name, session_path.name))
            for path in sorted(session_path.iterdir()):
                if path.name.startswith(".") or path.suffix.lower() not in IMAGE_SUFFIXES:
                    continue
                if path.is_symlink() or not path.is_file():
                    raise ValueError("dataset frames must be regular files, not symlinks")
                relative = path.relative_to(root).as_posix()
                seen_frames.add(relative)
                image = read_image(path)
                digest = pixel_digest(image) if image is not None else None
                if digest is not None:
                    earlier = seen_pixels.setdefault(digest, key)
                    if earlier != key:
                        raise ValueError("exact duplicate image pixels occur across sessions or dogs; repair dataset leakage")
                quality = check_capture(image, frame_annotations.get(relative), config)
                # Reload selected crops one at a time during feature extraction;
                # a real cohort's full-resolution photographs do not fit in RAM.
                quality.crop = None
                session.frames.append(Frame(path, relative, session.dog, session.name, quality, digest))
    if set(frame_annotations) - seen_frames:
        raise ValueError("annotations refer to absent frames; fix paths rather than silently losing attempts")
    if not sessions:
        raise ValueError("dataset has no sessions; use dog_id/session/frame.jpg directories")
    inventory = [(frame.relative, frame.pixel_sha256) for session in sorted(sessions.values(), key=lambda s: s.key)
                 for frame in session.frames]
    fingerprint = hashlib.sha256(json.dumps({"annotations": annotations, "inventory": inventory},
                                           sort_keys=True, allow_nan=False).encode()).hexdigest()
    return Dataset(sorted(sessions.values(), key=lambda session: session.key), fingerprint)


def capture_summary(sessions):
    frames = [frame for session in sessions for frame in session.frames]
    rejected = [frame for frame in frames if not frame.quality.accepted]
    failures = sum(not session.accepted for session in sessions)
    return {
        "sessions": len(sessions), "failed_sessions": failures,
        "failure_to_capture_rate": failures / len(sessions) if sessions else None,
        "frames": len(frames), "rejected_frames": len(rejected),
        "frame_rejection_rate": len(rejected) / len(frames) if frames else None,
        "empty_sessions": sum(not session.frames for session in sessions),
        "rejection_reasons": dict(Counter(reason for frame in rejected for reason in frame.quality.reasons)),
    }

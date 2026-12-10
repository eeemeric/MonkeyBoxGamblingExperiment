"""
Camera, motion detection and the face gate that starts a trial.

Same cycle as the original script: wait for motion, then wait for a face.
"""
import json
import logging
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

import cv2

from mnky_bx.face_recognition_system.recognition_engine import RecognitionEngine

logger = logging.getLogger(__name__)


class CameraError(RuntimeError):
    """The camera could not be opened or stopped delivering frames."""


class OpenCVSource:
    """USB or built-in camera through cv2.VideoCapture (Windows, macOS, Linux)."""

    def __init__(self, device_id=0, width=640, height=480, fps=30):
        self.cap = cv2.VideoCapture(device_id)
        if not self.cap.isOpened():
            raise CameraError(f"Could not open camera {device_id}")
        self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        self.cap.set(cv2.CAP_PROP_FPS, fps)

    def read(self):
        ok, frame = self.cap.read()
        return frame if ok else None

    def close(self):
        self.cap.release()


class Picamera2Source:
    """Raspberry Pi camera through picamera2."""

    def __init__(self, width=640, height=480, **_):
        from picamera2 import Picamera2
        self.cam = Picamera2()
        # picamera2's "RGB888" is stored in memory as B, G, R, which is what OpenCV expects.
        self.cam.configure(self.cam.create_video_configuration(
            main={"size": (width, height), "format": "RGB888"}))
        self.cam.start()

    def read(self):
        return self.cam.capture_array()

    def close(self):
        self.cam.stop()
        self.cam.close()


def open_source(camera_config: dict):
    """Open the Pi camera if picamera2 is installed, otherwise a cv2 camera.

    camera_config is the "camera" section of kiosk_config.json; set "backend" to
    "picamera2" or "opencv" to choose explicitly.
    """
    cfg = {k: camera_config[k] for k in ("device_id", "width", "height", "fps") if k in camera_config}
    backend = camera_config.get("backend", "auto")
    if backend == "auto":
        try:
            import picamera2  # noqa: F401
            backend = "picamera2"
        except ImportError:
            backend = "opencv"
    if backend not in ("picamera2", "opencv"):
        raise ValueError(f"Unknown camera backend: {backend}")
    logger.info(f"Camera backend: {backend}")
    return Picamera2Source(**cfg) if backend == "picamera2" else OpenCVSource(**cfg)


@dataclass
class FaceResult:
    """Outcome of one wait: status is 'confirmed', 'no_motion', 'no_face' or 'stopped'."""
    status: str
    identity: Optional[str] = None
    frame: object = None


class CameraSystem:
    """
    Waits for motion and then a confirmed face.

    Usage:
        camera = CameraSystem.from_config(project_root)
        result = camera.wait_for_face()
        if result.status == "confirmed":
            run_trial(result.identity)
    """

    STABILIZE_FRAMES = 30     # frames used to learn the background
    MAX_FAILED_READS = 100    # consecutive empty reads before giving up

    def __init__(self, source, engine, motion_threshold=5000, motion_timeout_s=300, face_timeout_s=10):
        self.source = source
        self.engine = engine
        self.motion_threshold = motion_threshold
        self.motion_timeout_s = motion_timeout_s
        self.face_timeout_s = face_timeout_s

    @classmethod
    def from_config(cls, project_root, source=None):
        """Build from config/kiosk_config.json and config/face_recognition_config.json."""
        config_dir = Path(project_root) / "config"
        face_config = config_dir / "face_recognition_config.json"
        engine = RecognitionEngine.from_config(face_config, project_root)
        det = json.loads(face_config.read_text(encoding="utf-8")).get("detection", {})
        if source is None:
            kiosk = json.loads((config_dir / "kiosk_config.json").read_text(encoding="utf-8"))
            source = open_source(kiosk.get("camera", {}))
        keys = ("motion_threshold", "motion_timeout_s", "face_timeout_s")
        return cls(source, engine, **{k: det[k] for k in keys if k in det})

    def _read(self):
        for _ in range(self.MAX_FAILED_READS):
            frame = self.source.read()
            if frame is not None:
                return frame
            time.sleep(0.02)
        raise CameraError("Camera stopped delivering frames")

    def _wait(self, test, timeout_s, should_stop):
        """Read frames until test(frame). Returns (status, frame)."""
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if should_stop is not None and should_stop():
                return "stopped", None
            frame = self._read()
            if test(frame):
                return "ok", frame
        return "timeout", None

    def wait_for_face(self, should_stop: Optional[Callable[[], bool]] = None) -> FaceResult:
        """Run one motion -> face cycle. should_stop is polled once per frame."""
        background = cv2.createBackgroundSubtractorMOG2(history=500, varThreshold=50, detectShadows=False)
        for _ in range(self.STABILIZE_FRAMES):
            if should_stop is not None and should_stop():
                return FaceResult("stopped")
            background.apply(self._read())

        def moved(frame):
            return cv2.countNonZero(background.apply(frame)) > self.motion_threshold

        status, _ = self._wait(moved, self.motion_timeout_s, should_stop)
        if status != "ok":
            return FaceResult("stopped" if status == "stopped" else "no_motion")

        self.engine.reset()
        status, frame = self._wait(self.engine.process, self.face_timeout_s, should_stop)
        if status != "ok":
            return FaceResult("stopped" if status == "stopped" else "no_face")
        return FaceResult("confirmed", self.engine.identity(), frame)

    def close(self):
        self.source.close()

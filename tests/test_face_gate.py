"""Tests for the face gate: RecognitionEngine, CameraSystem and ExperimentBase."""
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np
import pytest
from skimage import data

from mnky_bx.core.experiment_base import ExperimentBase
from mnky_bx.face_recognition_system.macaque_face import UNKNOWN, FaceConfirmer, FaceDetector
from mnky_bx.face_recognition_system.recognition_engine import RecognitionEngine
from mnky_bx.hardware.camera.camera_system import CameraError, CameraSystem, FaceResult

ROOT = Path(__file__).resolve().parent.parent
BLANK = np.full((480, 640, 3), 100, np.uint8)


def face_frame():
    """A 480 x 640 frame with a real (human) face: skimage's bundled astronaut photo."""
    frame = BLANK.copy()
    frame[:, 64:576] = cv2.cvtColor(data.astronaut(), cv2.COLOR_RGB2BGR)[:480]
    return frame


class FakeSource:
    """Plays a list of frames, then repeats the last one."""

    def __init__(self, frames):
        self.frames, self.i, self.closed = frames, 0, False

    def read(self):
        frame = self.frames[min(self.i, len(self.frames) - 1)]
        self.i += 1
        return frame

    def close(self):
        self.closed = True


class FakeIdentifier:
    def __init__(self, labels):
        self.labels = iter(labels)

    def predict(self, crops):
        return [next(self.labels)], np.array([0.9])


class FullFrameDetector:
    def detect(self, frame):
        return [(0, 0, frame.shape[1], frame.shape[0])]


def camera(frames, **kw):
    engine = RecognitionEngine(FaceDetector(species="human"), FaceConfirmer(3, 5))
    return CameraSystem(FakeSource(frames), engine, **{"motion_timeout_s": 1, "face_timeout_s": 5, **kw})


def test_real_face_is_confirmed():
    result = camera([BLANK] * 30 + [face_frame()]).wait_for_face()
    assert result.status == "confirmed"
    assert result.identity == UNKNOWN            # no trained identifier


def test_still_scene_is_no_motion():
    assert camera([BLANK], motion_timeout_s=0.3).wait_for_face().status == "no_motion"


def test_motion_without_face():
    moved = np.full_like(BLANK, 220)
    assert camera([BLANK] * 30 + [moved], face_timeout_s=0.3).wait_for_face().status == "no_face"


def test_user_can_stop():
    assert camera([BLANK]).wait_for_face(should_stop=lambda: True).status == "stopped"


def test_dead_camera_raises(monkeypatch):
    monkeypatch.setattr(CameraSystem, "MAX_FAILED_READS", 2)
    with pytest.raises(CameraError):
        camera([None]).wait_for_face()


@pytest.mark.parametrize("votes, expected", [
    (["a", "a", "b"], "a"), (["a", "b", "c"], UNKNOWN), ([UNKNOWN] * 3, UNKNOWN)])
def test_identity_is_majority_vote(votes, expected):
    engine = RecognitionEngine(FullFrameDetector(), FaceConfirmer(3, 5), FakeIdentifier(votes))
    assert [engine.process(BLANK) for _ in votes] == [False, False, True]
    assert engine.identity() == expected
    engine.reset()
    assert engine.identity() == UNKNOWN


def test_shipped_config_builds_macaque_engine():
    cam = CameraSystem.from_config(ROOT, source=FakeSource([BLANK]))
    assert cam.engine.detector.species == "macaque" and cam.engine.detector.min_neighbors == 8
    assert cam.engine.confirmer.required == 3 and cam.face_timeout_s == 10


@pytest.mark.parametrize("rule", ["one_eye", "both_eyes"])
def test_verify_rules_reject_a_non_face(rule):
    assert not FaceDetector(verify_rule=rule)._verify_face(np.full((80, 80), 128, np.uint8))


def test_bad_verify_rule():
    with pytest.raises(ValueError):
        FaceDetector(verify_rule="nose_only")


def test_opencv5_gives_a_helpful_error(monkeypatch):
    monkeypatch.delattr(cv2, "CascadeClassifier")
    with pytest.raises(ImportError, match="<5"):
        FaceDetector()


def test_works_without_cv2_data(monkeypatch):
    """Raspberry Pi OS's apt build of OpenCV has no cv2.data."""
    monkeypatch.delattr(cv2, "data")
    FaceDetector(species="macaque")
    if not Path("/usr/share/opencv4/haarcascades").exists():
        monkeypatch.setattr(Path, "home", lambda: Path("/nonexistent"))
        with pytest.raises(FileNotFoundError):
            FaceDetector(species="human")


# ---------------------------------------------------------------- experiment
class FakeCamera:
    def __init__(self, statuses):
        self.statuses, self.closed = list(statuses), False

    def wait_for_face(self, should_stop=None):
        return FaceResult(self.statuses.pop(0), "subject_id_01")

    def close(self):
        self.closed = True


class OneSceneExperiment(ExperimentBase):
    def get_scene(self, name):
        return None

    def evaluate_trial_outcome(self):
        self.trial_success = True


@pytest.fixture
def make_experiment(tmp_path, monkeypatch):
    monkeypatch.setenv("SDL_VIDEODRIVER", "dummy")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    conditions = tmp_path / "conditions.json"
    conditions.write_text(json.dumps({"blocks": {"b": {"conditions": [
        {"condition_id": 1, "frequency": 1.0, "trial_type": "t"}]}}}))

    def make(camera):
        database = SimpleNamespace(record_trial=lambda **kw: None)
        return OneSceneExperiment({}, logging.getLogger("test"), database, None, conditions, camera)
    return make


def test_trials_run_only_after_a_face(make_experiment):
    cam = FakeCamera(["no_motion", "no_face", "confirmed", "confirmed", "stopped"])
    exp = make_experiment(cam)
    exp.run_session()
    assert exp.trial_number == 2 and cam.closed
    assert exp.condition_manager.trial_history[0]["metadata"]["detected_subject"] == "subject_id_01"


def test_no_trial_without_a_face(make_experiment):
    exp = make_experiment(FakeCamera(["no_face", "stopped"]))
    exp.run_session()
    assert exp.trial_number == 0

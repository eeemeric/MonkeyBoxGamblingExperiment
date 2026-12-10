"""
Face recognition core: turns a stream of camera frames into "a face is
confirmed, and it is probably this subject".
"""
import json
import logging
from collections import Counter
from pathlib import Path

from mnky_bx.face_recognition_system.macaque_face import (
    UNKNOWN, FaceConfirmer, FaceDetector, FaceIdentifier)

logger = logging.getLogger(__name__)

DETECTOR_KEYS = ("species", "verify", "verify_rule", "scale", "min_face", "min_neighbors")


class RecognitionEngine:
    """
    Detect, confirm and (if a trained model exists) identify faces.

    Usage:
        engine = RecognitionEngine.from_config(Path("config/face_recognition_config.json"))
        engine.reset()
        while not engine.process(frame):
            ...
        engine.identity()      # "subject_id_01" or "unknown"
    """

    def __init__(self, detector, confirmer, identifier=None):
        self.detector = detector
        self.confirmer = confirmer
        self.identifier = identifier
        self._votes = []

    @classmethod
    def from_config(cls, config_path, project_root=None):
        """Build from face_recognition_config.json; paths are relative to project_root."""
        config_path = Path(config_path).resolve()
        root = Path(project_root) if project_root else config_path.parent.parent
        config = json.loads(config_path.read_text(encoding="utf-8"))
        det = config.get("detection", {})
        detector = FaceDetector(**{k: det[k] for k in DETECTOR_KEYS if k in det})
        confirmer = FaceConfirmer(det.get("confirm_required", 3), det.get("confirm_window", 5))

        identifier = None
        model_file = config.get("identification", {}).get("model_file")
        if model_file and (root / model_file).exists():
            identifier = FaceIdentifier.load(root / model_file)
        else:
            logger.warning("No trained face identifier; subjects will be reported as 'unknown'")
        return cls(detector, confirmer, identifier)

    def reset(self):
        """Forget previous frames; call before waiting for a new face."""
        self.confirmer.reset()
        self._votes.clear()

    def process(self, frame) -> bool:
        """Process one frame. Returns True once a face is confirmed."""
        boxes = self.detector.detect(frame)
        if boxes and self.identifier is not None:
            x, y, w, h = boxes[0]  # largest face
            labels, _ = self.identifier.predict([frame[y:y + h, x:x + w]])
            self._votes.append(labels[0])
        return self.confirmer.update(len(boxes))

    def identity(self, min_fraction=0.6) -> str:
        """Subject named by at least min_fraction of the face frames, else 'unknown'."""
        # Only frames the confirmer still remembers may vote.
        votes = self._votes[-sum(self.confirmer.history):] if any(self.confirmer.history) else []
        if not votes:
            return UNKNOWN
        label, n = Counter(votes).most_common(1)[0]
        return label if n / len(votes) >= min_fraction else UNKNOWN

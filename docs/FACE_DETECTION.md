# Macaque face detection and identification

`mnky_bx/face_recognition_system/macaque_face.py` detects macaque faces in camera frames and identifies which enrolled subject they belong to. It replaces the human face detector in the original script (`docs/original_scripts/MonkeyBoxGamblingExperiment.py`), which uses OpenCV's `haarcascade_frontalface_default.xml`. That cascade, like dlib/`face_recognition`, is trained on human faces and does not find monkey faces.

It is connected to the experiments through `recognition_engine.py` (detect, confirm, identify) and `camera_system.py` (camera, then motion, then face). Settings are in `config/face_recognition_config.json`.

## What is in this branch

| Path | Purpose |
|---|---|
| `mnky_bx/face_recognition_system/macaque_face.py` | `FaceDetector`, `FaceConfirmer`, `FaceIdentifier` and the session-folder helpers |
| `mnky_bx/face_recognition_system/models/` | Macaque face, eye and nose cascades from Witham (2018), BSD-3-Clause-style license (`LICENSE_MacaqueFaces.md`) |
| `tests/test_face_recognition.py` | Unit tests |
| `tools/evaluate_face_pipeline.py` | Benchmark on the public MacaqueFaces data |

## Install

```bash
pip install -r requirements.txt
```

Use OpenCV 4: OpenCV 5 removed `CascadeClassifier`, so an unpinned `pip install opencv-python` does not work. On a Raspberry Pi, `sudo apt install python3-opencv python3-picamera2 python3-skimage python3-sklearn` can be used instead.

## Relation to the MATLAB code

The cascades and the method come from Witham's MATLAB package ([MacaqueFaces](https://github.com/clwitham/MacaqueFaces)). No MATLAB is needed to run this module. It differs from the MATLAB code in three ways:

| Step | MATLAB | This module |
|---|---|---|
| Image | original frame | histogram-equalized, downscaled by `scale` |
| Face check | both eyes and a nose | one eye and a nose; set `verify_rule` to `"both_eyes"` for the MATLAB rule |
| Classifier | PCA (95% of variance) + diagonal LDA | shrinkage LDA, with an `unknown` label |

## How it works

1. **Detection:** `FaceDetector(species="macaque")` runs Witham's LBP frontal-face cascade on a downscaled frame. With `verify=True`, a candidate counts as a face only if an eye and a nose are also found inside it. `species="human"` uses the OpenCV human cascade, so the same code works for the human pilot.
2. **Confirmation:** `FaceConfirmer(required=3, window=5)` returns `True` only once a face has appeared in 3 of the last 5 frames, so one false detection cannot start a trial.
3. **Identification:** `FaceIdentifier` computes uniform local-binary-pattern histograms (5 x 5 blocks x 59 bins = 1,475 features, as in Witham 2018) and classifies them with shrinkage LDA. Its labels are subject IDs (`subject_id_01`, ...). A face is returned as `unknown` if it does not look enough like the subject it was named as, or if two subjects are hard to tell apart (posterior below `reject_prob`). The first cutoff is learned from the training crops so that about 10% (`false_unknown`) of the enrolled animals' own faces also come back as `unknown`. Models saved before this check existed must be retrained.

## Usage

### In an experiment

Pass a camera to any `ExperimentBase` subclass. Every trial then waits for motion and a confirmed face:

```python
from mnky_bx.hardware.camera.camera_system import CameraSystem

camera = CameraSystem.from_config(project_root)   # Pi camera or USB camera
GamblingExperiment(config, logger, database, hardware, camera=camera).run_session()
```

Without `camera`, trials run back to back as before. The identity is stored in each trial's metadata as `detected_subject`.

### Live: gate trials on a confirmed face

```python
from mnky_bx.face_recognition_system.macaque_face import FaceDetector, FaceConfirmer

detector = FaceDetector(species="macaque")      # "human" for the human pilot
confirm = FaceConfirmer(required=3, window=5)

while running:
    frame = camera.read()                        # BGR or grayscale numpy array
    faces = detector.detect(frame)               # [(x, y, w, h), ...], largest first
    if confirm.update(len(faces)):
        confirm.reset()
        run_trial()
```

### Enrollment: train the identifier

Put face crops of each animal in `subjects/<subject_id>/face_images/`, as `.jpg` or `.png`. `not_recognized/` is skipped. Then run:

```python
from mnky_bx.face_recognition_system.macaque_face import FaceIdentifier, load_subject_crops

crops, labels = load_subject_crops("subjects")
FaceIdentifier().fit(crops, labels).save("subjects/face_identifier.pkl")
```

Use at least 50 crops per animal, taken on several days.

### Offline: label a session

```python
from mnky_bx.face_recognition_system.macaque_face import (
    FaceIdentifier, annotate_session, trial_identities)

ident = FaceIdentifier.load("subjects/face_identifier.pkl")
annotate_session("subjects/subject_id_01/gambling_experiment/session_001",
                 identifier=ident,
                 save_unrecognized_to="subjects/not_recognized/face_images")
print(trial_identities("subjects/subject_id_01/gambling_experiment/session_001/recognition_log.json"))
```

`annotate_session` reads `trial_images/<trial>/<frame>.jpg` and writes `recognition_log.json`, with one entry per frame:

```json
{"trial": "trial_001", "frame": "frame_001.jpg",
 "faces": [{"x": 212, "y": 98, "w": 160, "h": 160, "identity": "subject_id_01", "prob": 0.97}]}
```

`trial_identities` assigns each trial the identity of the largest face in at least 60% of its identified frames, counting `unknown` frames against the name. Otherwise it returns `unassigned` for that trial.

For SQLite files from the original script, `annotate_legacy_database(db_path, identifier=...)` reads the `trial_pictures` table and writes a new `trial_faces` table. It leaves the existing tables untouched.

## Benchmark (public MacaqueFaces data)

`python tools/evaluate_face_pipeline.py --mf MacaqueFaces --false-positives 4,36,39,46,51,54,56,59,61,65,67,70,75,76,77,79,80,81,82,83,97`

**Detection** was run on Witham's test video of six rhesus monkeys, sampled at 2 fps (61 frames). Precision is the share of detections that were real faces.

| Detector | Detections | Precision |
|---|---|---|
| Macaque cascade | 98 | 79% (77/98) |
| Macaque cascade + eye/nose check | 28 | 100% (28/28) |

The eye/nose check removes false positives, but it also rejects about two thirds of the true faces. Tune `verify` and `min_neighbors` on the box's own frames.

**Identification** used 34 animals, with training and test images held out from each other:

| Training images per animal | Two animals (mean of 100 random pairs) | All 34 animals |
|---|---|---|
| 10 | 96.1% | 84.5% |
| 25 | 98.1% | 91.2% |
| 50 | 98.8% | 94.5% |

The table above ignores the `unknown` label. With it, on animals that were **not enrolled** (last 50 images of each animal, 30 random groups):

| Enrolled animals | Training images per animal | Enrolled named correctly | Enrolled given a wrong name | Strangers called `unknown` |
|---|---|---|---|---|
| 2 | 25 | 91% | 0.1% | 71% |
| 2 | 50 | 90% | 0.0% | 83% |
| 4 | 25 | 90% | 0.9% | 73% |
| 4 | 50 | 90% | 0.3% | 84% |
| 12 | 25 | 89% | 1.1% | 79% |
| 12 | 50 | 89% | 0.4% | 88% |

These are single faces; combining several frames does better. The method was chosen using the same 34 animals, so expect somewhat lower numbers on new ones. Use at least 50 crops per animal.

## Tests

```bash
pytest tests/test_face_recognition.py -v
MACAQUEFACES_DIR=/path/to/MacaqueFaces pytest tests/test_face_recognition.py -v   # adds a real-image check
```

## Not done yet

- **The launcher does not start experiments yet.** `run_experiment` in `launcher.py` is a TODO, so nothing creates the `CameraSystem` yet.
- **Untested on the box's own camera.** Witham's cascades were trained on video of breeding groups. Check detection on the Arducam's 640 x 480 frames, and tune `verify`, `min_neighbors` and `min_face`.
- **Untested on a Raspberry Pi.** Detection took about 85 ms per 1080p frame on a desktop. 640 x 480 frames at `scale=0.5` have about 25x fewer pixels, but measure it on the Pi.
- **Identifier needs real crops.** Train it on crops of our own animals, and check the `unknown` rate against frames where we know which animal it is.

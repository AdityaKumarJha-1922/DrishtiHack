"""Smoke tests – no camera needed."""
import os
import sys
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODEL_PATH = os.path.join(PROJECT_ROOT, "models", "face_landmarker.task")
TEST_IMAGE = os.path.join(PROJECT_ROOT, "data", "camera_test.jpg")
SAMPLE_FACE = os.path.join(PROJECT_ROOT, "data", "sample_face.jpg")


def test_import_mediapipe():
    import mediapipe as mp
    assert hasattr(mp, "Image")


def test_import_opencv():
    import cv2
    assert hasattr(cv2, "VideoCapture")


def test_import_numpy():
    import numpy as np
    assert hasattr(np, "ndarray")


def test_import_scipy():
    import scipy
    assert hasattr(scipy, "__version__")


def test_import_matplotlib():
    import matplotlib
    assert hasattr(matplotlib, "__version__")


def test_model_file_exists():
    assert os.path.isfile(MODEL_PATH), f"Model not found at {MODEL_PATH}"


def test_model_loads():
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.IMAGE,
        output_facial_transformation_matrixes=True,
        num_faces=1,
    )
    detector = vision.FaceLandmarker.create_from_options(options)
    detector.close()


@pytest.mark.skipif(
    not os.path.isfile(TEST_IMAGE),
    reason="camera_test.jpg not found – run tools/check_camera.py first",
)
def test_detect_on_test_image():
    """Verify FaceLandmarker runs on the test image without error.

    If a face is present, also validate 478 landmarks and a transform matrix.
    If no face is present (e.g. empty room), the pipeline still must not crash.
    """
    import mediapipe as mp
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.IMAGE,
        output_facial_transformation_matrixes=True,
        num_faces=1,
    )
    detector = vision.FaceLandmarker.create_from_options(options)
    image = mp.Image.create_from_file(TEST_IMAGE)
    result = detector.detect(image)

    # Pipeline must return a valid result object
    assert hasattr(result, "face_landmarks")
    assert hasattr(result, "facial_transformation_matrixes")

    # If a face IS detected, validate landmark count and matrix
    if result.face_landmarks:
        assert len(result.face_landmarks[0]) == 478, (
            f"Expected 478 landmarks, got {len(result.face_landmarks[0])}"
        )
        assert result.facial_transformation_matrixes, "No transformation matrix"
    detector.close()


@pytest.mark.skipif(
    not os.path.isfile(SAMPLE_FACE),
    reason="sample_face.jpg not found – download from MediaPipe assets first",
)
def test_detect_on_sample_face():
    """Full pipeline validation using an image known to contain a face."""
    import mediapipe as mp
    from mediapipe.tasks import python
    from mediapipe.tasks.python import vision

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.IMAGE,
        output_facial_transformation_matrixes=True,
        num_faces=1,
    )
    detector = vision.FaceLandmarker.create_from_options(options)
    image = mp.Image.create_from_file(SAMPLE_FACE)
    result = detector.detect(image)

    assert result.face_landmarks, "No face detected in sample image"
    assert len(result.face_landmarks[0]) == 478, (
        f"Expected 478 landmarks, got {len(result.face_landmarks[0])}"
    )
    assert result.facial_transformation_matrixes, "No transformation matrix"
    import numpy as np
    mat = np.array(result.facial_transformation_matrixes[0])
    assert mat.shape == (4, 4), f"Expected (4,4) matrix, got {mat.shape}"
    detector.close()

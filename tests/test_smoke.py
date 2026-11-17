"""Smoke tests – no camera needed."""
import os
import sys
import pytest

PROJECT_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
MODEL_PATH = os.path.join(PROJECT_ROOT, "models", "face_landmarker.task")
TEST_IMAGE = os.path.join(PROJECT_ROOT, "data", "camera_test.jpg")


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

    assert result.face_landmarks, "No face detected in test image"
    assert len(result.face_landmarks[0]) == 478, (
        f"Expected 478 landmarks, got {len(result.face_landmarks[0])}"
    )
    assert result.facial_transformation_matrixes, "No transformation matrix"
    detector.close()

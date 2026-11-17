"""MediaPipe Face Landmarker smoke check – IMAGE mode on a still, then VIDEO mode on live camera."""
import os
import sys
import time
import cv2
import numpy as np
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

MODEL_PATH = os.path.join(os.path.dirname(__file__), "..", "models", "face_landmarker.task")
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
TEST_IMAGE = os.path.join(DATA_DIR, "camera_test.jpg")
LANDMARKS_OUT = os.path.join(DATA_DIR, "landmarks_test.jpg")

# Iris landmark indices (from official MediaPipe face mesh spec):
#   Left iris:  468 (center), 469 (top), 470 (left), 471 (bottom), 472 (right)
#   Right iris: 473 (center), 474 (top), 475 (left), 476 (bottom), 477 (right)
LEFT_IRIS = [468, 469, 470, 471, 472]
RIGHT_IRIS = [473, 474, 475, 476, 477]
ALL_IRIS = LEFT_IRIS + RIGHT_IRIS

VIDEO_DURATION = 3  # seconds


def draw_iris_landmarks(image_bgr, face_landmarks_list):
    """Draw iris landmarks on a copy of the image and return it."""
    out = image_bgr.copy()
    h, w = out.shape[:2]
    for face_landmarks in face_landmarks_list:
        for idx in ALL_IRIS:
            if idx < len(face_landmarks):
                lm = face_landmarks[idx]
                cx, cy = int(lm.x * w), int(lm.y * h)
                cv2.circle(out, (cx, cy), 3, (0, 255, 0), -1)
                cv2.putText(out, str(idx), (cx + 4, cy - 4),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.35, (0, 255, 0), 1)
    return out


def run_image_mode():
    """Test FaceLandmarker in IMAGE mode on the test image."""
    print("=== IMAGE MODE ===")
    if not os.path.exists(TEST_IMAGE):
        print(f"  SKIP: {TEST_IMAGE} not found. Run check_camera.py first.")
        return

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.IMAGE,
        output_facial_transformation_matrixes=True,
        num_faces=1,
    )
    detector = vision.FaceLandmarker.create_from_options(options)

    image = mp.Image.create_from_file(TEST_IMAGE)
    t0 = time.perf_counter()
    result = detector.detect(image)
    dt = (time.perf_counter() - t0) * 1000

    if result.face_landmarks:
        n_landmarks = len(result.face_landmarks[0])
        print(f"  Landmarks per face: {n_landmarks}")
        print(f"  Iris indices used: left={LEFT_IRIS}, right={RIGHT_IRIS}")
        iris_present = n_landmarks >= 478
        print(f"  Iris landmarks present (>=478): {iris_present}")
    else:
        print("  WARNING: No face detected in test image!")
        n_landmarks = 0

    if result.facial_transformation_matrixes:
        mat = result.facial_transformation_matrixes[0]
        print(f"  Transformation matrix shape: {np.array(mat).shape}")
    else:
        print("  WARNING: No transformation matrix returned.")

    print(f"  Processing time: {dt:.1f} ms")

    # Draw and save
    img_bgr = cv2.imread(TEST_IMAGE)
    if img_bgr is not None and result.face_landmarks:
        out = draw_iris_landmarks(img_bgr, result.face_landmarks)
        os.makedirs(DATA_DIR, exist_ok=True)
        cv2.imwrite(LANDMARKS_OUT, out)
        print(f"  Saved annotated image: {LANDMARKS_OUT}")

    detector.close()


def run_video_mode():
    """Test FaceLandmarker in VIDEO mode on live camera for VIDEO_DURATION seconds."""
    print(f"\n=== VIDEO MODE ({VIDEO_DURATION}s live) ===")

    base_options = python.BaseOptions(model_asset_path=MODEL_PATH)
    options = vision.FaceLandmarkerOptions(
        base_options=base_options,
        running_mode=vision.RunningMode.VIDEO,
        output_facial_transformation_matrixes=True,
        num_faces=1,
    )
    detector = vision.FaceLandmarker.create_from_options(options)

    cap = cv2.VideoCapture(0)
    if not cap.isOpened():
        print("  ERROR: Cannot open camera.")
        detector.close()
        return

    # Warm up
    for _ in range(5):
        cap.read()

    frame_count = 0
    detected_count = 0
    total_ms = 0.0
    start = time.perf_counter()
    timestamp_ms = 0

    while time.perf_counter() - start < VIDEO_DURATION:
        ret, frame = cap.read()
        if not ret:
            continue

        rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        mp_image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)

        t0 = time.perf_counter()
        result = detector.detect_for_video(mp_image, timestamp_ms)
        dt = (time.perf_counter() - t0) * 1000

        total_ms += dt
        frame_count += 1
        timestamp_ms += 33  # ~30 fps increments

        if result.face_landmarks:
            detected_count += 1

    cap.release()
    detector.close()

    if frame_count > 0:
        avg_ms = total_ms / frame_count
        print(f"  Frames processed: {frame_count}")
        print(f"  Face detected: {detected_count}/{frame_count} frames")
        print(f"  Avg processing time: {avg_ms:.1f} ms/frame")
        print(f"  Detection rate: {detected_count/frame_count*100:.0f}%")
    else:
        print("  WARNING: No frames captured!")


def main():
    print(f"Model: {os.path.abspath(MODEL_PATH)}")
    print(f"Model exists: {os.path.exists(MODEL_PATH)}")
    print()
    run_image_mode()
    run_video_mode()

    # Print the minimal VIDEO-mode snippet for ENV_REPORT
    print("\n=== Minimal VIDEO mode snippet ===")
    print("""
import mediapipe as mp
from mediapipe.tasks import python
from mediapipe.tasks.python import vision

base_options = python.BaseOptions(model_asset_path="models/face_landmarker.task")
options = vision.FaceLandmarkerOptions(
    base_options=base_options,
    running_mode=vision.RunningMode.VIDEO,
    output_facial_transformation_matrixes=True,
    num_faces=1,
)
detector = vision.FaceLandmarker.create_from_options(options)
# detector.detect_for_video(mp_image, timestamp_ms)
""")


if __name__ == "__main__":
    main()

"""Camera check tool – tests resolutions + FPS, saves a test frame."""
import os
import sys
import time
import cv2

RESOLUTIONS = [(1920, 1080), (1280, 720), (640, 480)]
DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")
OUT_PATH = os.path.join(DATA_DIR, "camera_test.jpg")
FPS_DURATION = 3  # seconds


def test_camera(backend, backend_name):
    """Open camera with *backend*, try each resolution, measure FPS."""
    print(f"\n--- Backend: {backend_name} ---")
    results = []
    saved = False

    for w, h in RESOLUTIONS:
        cap = cv2.VideoCapture(0, backend)
        if not cap.isOpened():
            print(f"  Could not open camera with {backend_name}")
            return results, False

        cap.set(cv2.CAP_PROP_FRAME_WIDTH, w)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, h)
        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        print(f"  Requested {w}x{h} → got {actual_w}x{actual_h}")

        # Warm-up
        for _ in range(5):
            cap.read()

        # Measure FPS
        frame_count = 0
        last_frame = None
        start = time.perf_counter()
        while time.perf_counter() - start < FPS_DURATION:
            ret, frame = cap.read()
            if ret:
                frame_count += 1
                last_frame = frame
        elapsed = time.perf_counter() - start
        fps = frame_count / elapsed if elapsed > 0 else 0
        print(f"  Measured FPS: {fps:.1f} ({frame_count} frames / {elapsed:.2f}s)")

        # Save first successful frame
        if not saved and last_frame is not None:
            os.makedirs(DATA_DIR, exist_ok=True)
            cv2.imwrite(OUT_PATH, last_frame)
            print(f"  Saved test frame to {OUT_PATH}")
            saved = True

        results.append({
            "requested": f"{w}x{h}",
            "actual": f"{actual_w}x{actual_h}",
            "fps": round(fps, 1),
        })
        cap.release()

    return results, saved


def main():
    backends = [(cv2.CAP_ANY, "Default")]
    if sys.platform == "win32":
        backends.append((cv2.CAP_DSHOW, "DirectShow"))

    all_results = {}
    any_saved = False

    for backend, name in backends:
        results, saved = test_camera(backend, name)
        all_results[name] = results
        any_saved = any_saved or saved

    # Summary
    print("\n=== Summary ===")
    for name, results in all_results.items():
        print(f"{name}:")
        for r in results:
            print(f"  {r['requested']} → {r['actual']}, {r['fps']} FPS")

    if any_saved:
        print(f"\nTest frame saved to: {os.path.abspath(OUT_PATH)}")
    else:
        print("\nWARNING: No frame could be saved.")


if __name__ == "__main__":
    main()

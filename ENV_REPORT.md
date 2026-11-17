# ENV_REPORT – Nayan Mitra

## System
- **OS:** Windows 10 (NT 10.0.26200)
- **Machine:** Acer Aspire A715 (NVIDIA RTX 3050)
- **Python:** 3.10.10

## Packages (pinned)
| Package | Version |
|---------|---------|
| mediapipe | 1.2.3 |
| opencv-python | 5.0.0.93 |
| opencv-contrib-python | 5.0.0.93 |
| numpy | 2.2.6 |
| scipy | 1.15.3 |
| matplotlib | 3.10.9 |
| pytest | 9.2.0 |

## Model
- **URL:** `https://storage.googleapis.com/mediapipe-models/face_landmarker/face_landmarker/float16/1/face_landmarker.task`
- **File:** `models/face_landmarker.task`
- **Size:** 3,758,596 bytes (3.6 MB)

## Camera
| Requested | Actual | FPS (Default/MSMF) | FPS (DirectShow) |
|-----------|--------|---------------------|------------------|
| 1920×1080 | 1280×720 | 30.2 | 30.0 |
| 1280×720 | 1280×720 | 30.1 | 10.0 |
| 640×480 | 640×480 | 30.1 | 30.1 |

- **Best backend:** Default (MSMF) – consistent 30 FPS at all resolutions
- **Max native resolution:** 1280×720

## FaceLandmarker Results
- **Landmark count:** 478 (includes 10 iris landmarks)
- **Iris indices:** Left=[468,469,470,471,472] Right=[473,474,475,476,477]
- **Transformation matrix shape:** (4, 4)
- **Processing time:** ~8.7 ms/frame (IMAGE), ~3.9 ms/frame (VIDEO)

## Minimal VIDEO-mode Snippet
```python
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
# result = detector.detect_for_video(mp_image, timestamp_ms)
```

## Warnings / Notes
- XNNPACK delegate logs at startup (harmless, CPU inference)
- Camera does not support 1920×1080 (falls back to 1280×720)
- `data/` is gitignored; `sample_face.jpg` needed for full test suite

# Nayan Mitra (नयन मित्र)

**Measure how a person uses their eyes, with only a laptop camera — offline, in their language.**

Built for ZEISS BeyondCode'26, Theme 3: *No-Device Vision Intelligence*.

**Demo Video:** [Watch the final submission demo](https://drive.google.com/file/d/1T-wgvBKCEK1naxjq33YBeOZIXX-mM3BB/view?usp=sharing)

The patient props the camera at their real work spot (reading, sewing, a shop counter, a phone) and looks at a small dot beside the camera for 5 seconds. From the camera image Nayan Mitra measures:

- **Working distance and focusing demand.** How far the work is held, in cm and dioptres.
- **Eye-in-head gaze angle.** Where the eyes point relative to the head.
- **Lens point.** Where each eye's gaze crosses a spectacle lens, in mm below and toward the nose from the straight-ahead pupil.
- **Near point and far point.** From simple focus tests with a printed card, giving a *tentative* reading add.

The output is a lens map with a zone per task, a one-page card, and a 160-character SMS a remote optometrist can read and parse back into data.

> **Status: hackathon pilot.** This is a pre-consultation profile, **not a diagnosis or prescription**, and not a medical device.
>
> - Geometry is verified on synthetic data (a virtual head through a virtual camera).
> - Real-world accuracy has **not** been validated yet; no validation data has been collected.
> - The constants (such as an 11.7 mm average iris) are documented assumptions.

---

## Using it on your own computer

### Requirements

- **One of these computers:**
  - **Windows 10 or 11.** This is where the project was built and tested (Windows 11).
  - **A Mac with Apple Silicon (M1 or later) on macOS 13 Ventura or newer.** Supported but **not yet tested on a real Mac**; see [macOS](#macos-apple-silicon) below.
  - **Not Intel Macs:** the pinned MediaPipe 1.2.3 has no Intel-Mac build.
- **Python 3.10** (64-bit). The pinned packages were tested with 3.10.10.
- **A webcam that delivers at least 1280×720.** The app refuses lower resolutions.
- **Helper props:** an A4 sheet and a tape measure for the one-time camera calibration, and a printer for the focus card.
- **Internet only during setup.** After setup everything runs offline.

The steps below are for **Windows**. Mac users: skip to [macOS (Apple Silicon)](#macos-apple-silicon).

### 1. Get the code and install

```powershell
git clone https://github.com/AdityaKumarJha-1922/ZeissHack26.git
cd ZeissHack26
py -3.10 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

The face model `models/face_landmarker.task` (MediaPipe) is included in the repo.

### 2. Optional voice models (not in the repo; download once)

| Folder | What it does | Without it |
|---|---|---|
| `models/piper/` | Hindi spoken prompts (Piper voice `hi_IN-priyamvada-medium`, 63 MB) | Hindi prompts are on screen only |
| `models/vosk-en/`, `models/vosk-hi/` | Say "stop" / "ruko" to end a focus trial | Use the STOP button or the spacebar |

English prompts use the Windows voices that ship with Windows (e.g. "Microsoft Ravi – English (India)"); nothing to download.

Run these in PowerShell, from the repo folder:

```powershell
# Hindi voice for spoken prompts (Piper)
New-Item -ItemType Directory -Force models\piper | Out-Null
$base = "https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/priyamvada/medium"
Invoke-WebRequest "$base/hi_IN-priyamvada-medium.onnx"      -OutFile models\piper\hi_IN-priyamvada-medium.onnx
Invoke-WebRequest "$base/hi_IN-priyamvada-medium.onnx.json" -OutFile models\piper\hi_IN-priyamvada-medium.onnx.json

# Offline "stop" / "ruko" voice commands (Vosk)
foreach ($m in @(@("vosk-model-small-en-us-0.15","vosk-en"), @("vosk-model-small-hi-0.22","vosk-hi"))) {
  Invoke-WebRequest "https://alphacephei.com/vosk/models/$($m[0]).zip" -OutFile "$($m[0]).zip"
  Expand-Archive "$($m[0]).zip" -DestinationPath models -Force
  Move-Item "models\$($m[0])" "models\$($m[1])"
  Remove-Item "$($m[0]).zip"
}
```

### 3. Check the installation

```powershell
.venv\Scripts\python.exe -m pytest -q
```
```powershell
.venv\Scripts\python.exe tools\check_camera.py
```

The tests need no camera. They should all pass; tests for missing optional models are skipped. `check_camera.py` checks which resolutions and frame rates your webcam delivers.

### 4. Run the patient app

```powershell
.venv\Scripts\python.exe -m app
```
```powershell
.venv\Scripts\python.exe -m app --demo
```

The first command uses the live camera, full screen. The second replays a saved **synthetic** session with no camera at all.

Useful options: `--windowed`, `--camera 1`, `--silent`, `--demo path\to\session.json`.

Flow: choose language (हिन्दी / English) → look at the camera → pick daily tasks by picture → near and far focus tests → result: a plain-words page for the patient and an eye-doctor page with the lens map, the SMS (**Copy message**) and a QR code of it.

- **No typing anywhere.**
- **Where you are:**
  - The top bar shows the six steps (🗣 language, 📷 camera, 👁 look, 📖 tasks, 🔍 focus, 📋 result): current ringed in yellow, finished with a ✅.
  - **Listen again** (🔊) repeats the spoken prompt.
- **Coaching:** the camera view shows a face outline and one hint at a time ("come a little closer", "more light"), and counts down 3-2-1 before each capture.
- **Focus tests:** **STOP** is a big red bar across the bottom; you can also press SPACE or say "stop" / "ruko".
- **Keys:** SPACE = main button (STOP during a focus test), ESC = back, R = repeat the spoken prompt, F11 = full screen, **F2 = helper panel**, Ctrl+Q = quit.
- **Helper panel** (F2, or hold the app title for 2 s): text size, camera choice, set up the camera again, voice test, demo. Patients never see it.
- **First run, once per camera and resolution:** the helper holds the A4 sheet flat at 30, 40 or 50 cm; the app detects it and saves `data/camera_calibration.json`. After that, the patient never sees this step (redo it from the helper panel).
- **Focus tests:** print [`print/focus_card.pdf`](print/focus_card.pdf) at **100 % / Actual size**, check that its bar measures 50 mm, and cut out one card. Stick one of its "look-here" dots right beside the camera lens.
- **Screenshot check:** `.venv\Scripts\python.exe tools\ui_snapshots.py` renders all 24 screens per language and size (हिन्दी/English × 1366×768 and 1920×1080) into `data\ui_snapshots\<lang>_<WxH>_<NN>_<screen>.png`: language, camera_error, a4_distance, a4, zero, zero_countdown, zero_ok, tasks_empty, tasks_need_one, task_intro, capture, capture_ok, tasks_done, capture_fail, near_intro, near_trial, far_intro, far_trial, card_wait, card, card_doctor, full_card, card_error, helper_panel. Use `--langs hi --sizes 1366x768 --only language,card` to limit the run (the window covers the screen while it runs).

Results go to `data/session_<time>.json` and `data/reports/` (lens map, card and SMS). `data/` is gitignored, so measurements of people never end up in git.

### macOS (Apple Silicon)

> **Not yet tested on a real Mac.** What *was* checked from Windows:
> - every package resolves for Apple Silicon and Python 3.10;
> - the Mac-specific code paths (emoji icons, `say` voices, fonts) pass unit tests.
>
> Please report what happens on your Mac (see [Reporting a bug](#reporting-a-bug)).

#### 1. Python 3.10 with Tkinter

Either:
- the **python.org installer** for Python 3.10 (macOS 64-bit universal2), which includes Tkinter; or
- Homebrew: `brew install python@3.10 python-tk@3.10`. Homebrew's Python needs the separate `python-tk` package for the app window.

#### 2. Get the code and install

Use **`requirements-macos.txt`**. It is the same as `requirements.txt` except `vosk==0.3.44`, the newest Vosk with a Mac build.

```bash
git clone https://github.com/AdityaKumarJha-1922/ZeissHack26.git
cd ZeissHack26
python3.10 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements-macos.txt
```

#### 3. Optional voice models (same files as on Windows)

```bash
# Hindi voice for spoken prompts (Piper)
mkdir -p models/piper
base=https://huggingface.co/rhasspy/piper-voices/resolve/main/hi/hi_IN/priyamvada/medium
curl -L -o models/piper/hi_IN-priyamvada-medium.onnx      "$base/hi_IN-priyamvada-medium.onnx"
curl -L -o models/piper/hi_IN-priyamvada-medium.onnx.json "$base/hi_IN-priyamvada-medium.onnx.json"

# Offline "stop" / "ruko" voice commands (Vosk)
for pair in vosk-model-small-en-us-0.15:vosk-en vosk-model-small-hi-0.22:vosk-hi; do
  zip=${pair%%:*}; dir=${pair##*:}
  curl -L -o "$zip.zip" "https://alphacephei.com/vosk/models/$zip.zip"
  unzip -q "$zip.zip" -d models && mv "models/$zip" "models/$dir" && rm "$zip.zip"
done
```

#### 4. Allow the camera (and microphone)

macOS asks once per app. The "app" is the program you start Python from: Terminal, iTerm or VS Code.

- If no permission prompt appears and the camera stays black, open **System Settings → Privacy & Security → Camera** and switch that app on.
- Do the same under **Microphone** if you use the "stop"/"ruko" voice commands.
- Restart the terminal after changing either setting.

#### 5. Check and run

```bash
.venv/bin/python -m pytest -q
```
```bash
.venv/bin/python tools/check_camera.py
```
```bash
.venv/bin/python -m app
```
```bash
.venv/bin/python -m app --demo
```

The last two start the live-camera app and the camera-free synthetic replay.

#### What is different on a Mac

| | Windows | macOS |
|---|---|---|
| Install file | `requirements.txt` | `requirements-macos.txt` |
| Run Python | `.venv\Scripts\python.exe` | `.venv/bin/python` |
| English spoken prompts | Windows voice (e.g. Microsoft Ravi, English India) | macOS `say` voice, first found of en_IN (Rishi, Veena), en_GB, en_US |
| Hindi spoken prompts | Piper (if downloaded) | Piper (if downloaded); otherwise the macOS Hindi voice **Lekha**, if installed |
| Task pictures | Segoe UI Emoji | Apple Color Emoji |
| Hindi font | Nirmala UI | Kohinoor Devanagari |
| Full screen / quit | F11 / Ctrl+Q | Ctrl+Cmd+F / Cmd+Q |
| Focus card | print `print/focus_card.pdf` | same PDF; `tools/make_focus_card.py` (regenerating it) needs Windows fonts |

More macOS voices (e.g. Rishi, or Lekha for Hindi): **System Settings → Accessibility → Spoken Content → System Voice → Manage Voices**. After that, the app finds them by locale.

The camera calibration is per camera and resolution, so do the A4 step once on the Mac. A Mac's built-in camera must deliver at least 1280×720; `check_camera.py` shows what it delivers.

### Other tools

| Command | What it does |
|---|---|
| `python tools\live_demo.py` | Developer view (OpenCV): live distance, angles, lens point; `C` capture a task, `S` save the session |
| `python tools\focus_demo.py` | Near/far point tests on their own, using the newest saved session |
| `python tools\session_card.py [session.json]` | Lens map, dioptre strip, card PNGs and SMS for a saved session |
| `python tools\validate.py --person P01 --repeats 5` | Guided accuracy check against a tape measure and known camera drops |
| `python tools\make_report.py` | Pilot validation report: Bland-Altman plots, error and repeatability table, said-vs-measured chart |
| `python tools\make_focus_card.py` | Regenerates `print/focus_card.pdf` |
| `python tools\make_demo_session.py` | Regenerates the synthetic demo session `app/demo/demo_session.json` |

Run them from the repo folder with `.venv\Scripts\python.exe` on Windows, or `.venv/bin/python` (and `/` instead of `\` in paths) on a Mac. [DEMO.md](DEMO.md) has a 60-second demo script, a pre-demo checklist, and how to record a backup video.

### SMS format (for a remote optometrist)

```
NM1;NP=48;FP=>70;T=reading:37,20,9,1.75/sewing:29,28,13,2.25;F=FS;NOT RX
```

Read it as follows:
- `NP` = near point in cm; `FP` = far point (`>70` means the text stayed clear to 70 cm).
- Each task is `name:distance cm,eye angle ° down,lens drop mm,tentative add D`.
- `F` = flags (FS = frame too shallow, SS = likely short sight, NB = near point beyond arm's length).
- `NOT RX` = not a prescription.

`core.report.parse_sms()` turns the line back into a dict. The full specification is in [HANDOFF.md](HANDOFF.md) §15.

---

## Project layout

```
core/      measurement core: camera calibration, landmarks, distance, gaze geometry,
           capture, focus tests, report/SMS          (no UI)
app/       patient app (Tkinter): screens, camera worker, speech, translations (app/lang/*.json)
tools/     developer and validation scripts
tests/     pytest suite; runs without a camera (synthetic head in tests/synthetic.py)
models/    face_landmarker.task (+ optional piper/ and vosk-*/ downloads)
print/     printable focus card
data/      your sessions, calibration and reports (gitignored)
HANDOFF.md design document: coordinate conventions, constants and their sources,
           JSON schemas, APIs, known failure modes, test accuracy
DEMO.md    live demo script and checklist
```

Read [HANDOFF.md](HANDOFF.md) before changing anything in `core/`. It defines the one coordinate convention every function uses.

---

## Collaborating

### Getting access

- **Team members:** ask the repo owner (@AdityaKumarJha-1922) to add you under *Settings → Collaborators*, then clone as above.
- **Everyone else:** fork the repo on GitHub, clone your fork, and open a pull request from it.

### Workflow

1. Update first: `git checkout main` then `git pull`.
2. Work on a branch, never directly on `main`: `git checkout -b feature/short-name` (or `fix/…`, `docs/…`).
3. Make the change, **with tests**. Every test must run without a camera:
   - geometry: use the synthetic head in `tests/synthetic.py`;
   - capture logic: use fake sources and trackers as in `tests/test_capture_session.py`;
   - the app: use demo mode as in `tests/test_app.py`.
4. Run the suite: `.venv\Scripts\python.exe -m pytest -q`. All tests must pass.
5. Push your branch and open a pull request against `main`. Say what changed, how you tested it, and what you could not test (for example, on a real camera).
6. Another team member reviews and merges.

### Ground rules

- **No invented clinical numbers.** Every physical or anatomical value lives in [`core/constants.py`](core/constants.py) (or the module's constants block) with a comment giving its source or saying it is an assumption.
- **One coordinate convention.** Camera and head frames are defined once, at the top of [`core/gaze.py`](core/gaze.py). State the frame of every vector you add.
- **Never commit personal data.** No session JSONs, photos or videos of people. `data/` is gitignored for this reason; keep it that way.
- **Don't commit large or downloaded models.** Piper and Vosk models are gitignored; document download steps instead.
- **Keep `HANDOFF.md` current** when you change a JSON schema, a public function, a constant or a known limitation.
- **New dependencies:** pin the version in `requirements.txt`. Prefer free, open, offline-capable packages; check the licence.
- **Be honest about accuracy.** Report what was measured, on how many people, and call small samples a pilot.

### Good first contributions

- **Add a language.** Copy `app/lang/en.json` to `app/lang/<code>.json` (for example `mr.json`), translate the `strings`, and set `font` and the `tts` voice. The language appears in the app automatically, and `tests/test_app.py` reports missing keys or broken `{placeholders}`.
- **Review the Hindi text.** `app/lang/hi.json` was written by a non-native speaker; corrections are welcome.
- **Collect pilot validation data.** Use `tools/validate.py --person P0x --repeats 5`, then share the summary from `tools/make_report.py`, not the raw data of identifiable people.
- **Test on other webcams and laptops** and report the results, including the A4 calibration and the frame rate.

### Reporting a bug

Open a GitHub issue with:
- what you did, what you expected, and what happened;
- the console output;
- your Windows version, webcam and resolution (the `[camera] requested … obtained …` line).

Don't attach images of people's faces.

---

## Licences

- **Nayan Mitra's own code has no licence file yet,** so default copyright applies; the team should choose one before outside reuse.
- **Third-party components keep their own licences**, among them:
  - MediaPipe (Apache-2.0)
  - OpenCV
  - **piper-tts (GPL-3.0)**
  - Piper Hindi voices pratham / priyamvada (trained on a CC BY-NC-SA 4.0 dataset, **non-commercial**)
  - Vosk models
- Check them before any commercial use.

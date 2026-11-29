# Nayan Mitra — live demo

A 60-second script, a pre-demo checklist, and how to record a backup video.

**Final Submission Demo Video:** [Watch on Google Drive](https://drive.google.com/file/d/1T-wgvBKCEK1naxjq33YBeOZIXX-mM3BB/view?usp=sharing)

## What we can honestly claim

This is a **pilot**. Say so on stage.

- **Synthetic tests:** a virtual head placed in front of a virtual camera, 1 296 poses. The geometry recovers distance within 0.12 % and eye angles and lens points exactly (HANDOFF.md §7). That proves the maths, not real-world accuracy.
- **Real people:** as of 2026-11-17, **no validation data has been collected** (`tools/make_report.py` reports 0 people). The camera, A4 calibration and live view have been seen working on the project laptop, with no numbers recorded.
- **Before the demo:** run the protocol below and quote the report's sample-size line **word for word**. Example: *"Pilot: 3 people, 42 distance measurements."* Never round it up or drop the word "pilot".

```bash
.venv\Scripts\python.exe tools\validate.py --person P01 --repeats 5
```
```bash
.venv\Scripts\python.exe tools\make_report.py
```

The report goes to `data/validation_report/report.md`, with the Bland-Altman plots, the error and repeatability tables, and the said-vs-measured chart. For said-vs-measured, ask each person how far they hold their reading before measuring. Write it in `data/said_vs_measured.csv`; the template is `tools/said_vs_measured_template.csv`.

---

## The 60-second script

Two app windows are open before you start (see the checklist):

- **A** — live camera: `python -m app`, sitting on the language screen.
- **B** — demo replay: `python -m app --demo`, already clicked through to the card screen. It shows a yellow **DEMO** badge.

The volunteer sits about 50 cm from the laptop, glasses off, with a book.

| Time | Do | Say |
|---|---|---|
| 0:00–0:08 | Window A. Tap **हिन्दी**; the Hindi prompt plays. | "Reading glasses are usually given without anyone asking *how* a person uses their eyes. Nayan Mitra measures it with just a laptop or phone camera, offline, in their language." |
| 0:08–0:18 | **इसी को इस्तेमाल करें** (use saved camera setup) → volunteer looks into the camera → **शुरू करें** → ✅. | "One second looking straight ahead sets this person's reference." |
| 0:18–0:32 | Tap 📖 → **शुरू करें**. Volunteer holds the book where they read and looks at the dot beside the camera for 5 s → ✅ shows the distance. | "Five seconds at their real reading spot gives us working distance, focusing demand, and where their gaze crosses a spectacle lens." |
| 0:32–0:40 | **Alt+Tab** to window B (card screen, DEMO badge). | "Here is a complete profile. This one is a replayed **synthetic** session, so the demo doesn't depend on the camera." |
| 0:40–0:52 | Point at the lens-map zones and the red gap on the strip. Tap **संदेश कॉपी करें** (copy message). | "Each task becomes a zone on the lens, and the red bar shows where focusing falls short. This single SMS goes to a remote optometrist and parses straight back into data." |
| 0:52–1:00 | Point at the footer. | "It's a pre-consultation profile, not a prescription. Accuracy so far: *[quote the sample-size line]*. This is a pilot, and validation is our next step." |

If no validation has been run yet, the last line is: *"We have not measured real-world accuracy yet; what you saw is verified on synthetic data. That's our next step."*

Cut first if short of time: the 0:08–0:18 step. Window A can sit on the task screen from a run-through, if the same volunteer is used.

---

## Pre-demo checklist

### Day before

- [ ] All tests pass: `.venv\Scripts\python.exe -m pytest -q` (≈160, about 30 s).
- [ ] Model files are present:
  - [ ] `models/face_landmarker.task` (required)
  - [ ] `models/piper/hi_IN-priyamvada-medium.onnx` and `.onnx.json` (Hindi voice)
  - [ ] `models/vosk-en/`, `models/vosk-hi/` (optional, voice STOP)
- [ ] Rehearse the script three times with a timer, including the Alt+Tab.
- [ ] Record the backup video (below).
- [ ] Props:
  - [ ] a book
  - [ ] a white A4 sheet and a tape measure (for re-calibrating at the venue)
  - [ ] the focus card: print `print/focus_card.pdf` at **100 % / Actual size** and check that its bar measures 50 mm. Cut out one card, and stick a look-here dot from the same page right beside the camera lens.
  - [ ] a stand or box to raise the laptop to eye level

### At the venue, 10 minutes before

- [ ] **Power:** laptop on mains, Windows power mode "Best performance".
- [ ] **Camera free:** close Teams, Zoom, the Camera app and browser tabs that use the camera. Only one program can hold it.
- [ ] **Resolution:** start window A and check the console prints `[camera] requested 1280x720, obtained 1280x720`. The app refuses anything below 1280×720.
- [ ] **Calibration file:** `data/camera_calibration.json` must contain `cam0_1280x720`. Check with:
  ```bash
  .venv\Scripts\python.exe -c "import json;print(list(json.load(open('data/camera_calibration.json'))))"
  ```
  If the key is missing or a different camera is used, do the A4 step in the app (helper screen: hold the sheet at 40 cm). It takes about 30 s.
- [ ] **Lighting:** the light should face the volunteer (lamp or window behind the laptop), never a bright window behind the volunteer. The live view's border must be **green** with the volunteer seated. Red means a turned head, closed eyes, motion blur or poor light.
- [ ] **Position:** volunteer about 50 cm away, glasses off for the reference step, camera at eye level for that step.
- [ ] **Sound:** volume up. Tap हिन्दी once and confirm the voice speaks; it loads in the background, so give it about 10 s after launch.
- [ ] **Demo fallback ready:** window B is open on the card screen. If the camera fails in window A, its camera screen offers **डेमो चलाएँ / Run demo**. `python -m app --demo` never touches the camera.
- [ ] **No interruptions:** Focus assist / Do not disturb on, Windows Update paused, screen sleep off.
- [ ] **Projector:** "Duplicate" display, apps full screen (F11 toggles).

---

## Backup video

Record the whole 60-second script once it runs cleanly, so that a failed camera or projector doesn't end the demo.

1. **Screen recording:** use OBS Studio (free, open source).
   - Add a **Display Capture** source. It records the whole screen, so the Alt+Tab from window A to B stays in the recording.
   - Add **Desktop Audio** so the spoken prompts are captured.
   - Output: 1280×720 or 1920×1080, 30 fps, MKV, then *File → Remux* to MP4.
   - **Do not add OBS's "Video Capture Device" (webcam) source.** The app needs the camera to itself.
   - Built-in alternative: Xbox Game Bar (**Win+Alt+R** start/stop, saves to `Videos\Captures`). Game Bar records a single app window, so it may not follow the switch to window B. Use OBS for this script.
2. **Room view:** film the volunteer and laptop with a phone at the same time, so the audience sees that a real person and camera produce the numbers.
3. **Check and store:**
   - Watch the recording once with the sound on.
   - Keep copies on the laptop and on a USB stick. Test playback offline (Films & TV or VLC).
   - Keep it under 2 minutes, and add a title frame with the recording date.
4. **On stage:** keep the video open and paused behind the app windows. If you switch to it, say that it is a recording.

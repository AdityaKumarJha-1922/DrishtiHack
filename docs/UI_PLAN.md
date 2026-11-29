# Nayan Mitra — UI improvement plan

Goal: make the patient app (`app/`) intuitive for a first-time, possibly non-reading, older user, and quick for the helper who sets it up. **No change to measurement logic in `core/`.**

## Who does what

| Model | Strengths | Gets |
|---|---|---|
| **Opus** (expensive) | Architecture, tricky Tk/thread code, reviewing screenshots and diffs | Phase 0 foundation (must come first) and Phase 2 review. Never bulk edits. |
| **GLM 5.4** | Building a screen from a clear spec | Phase 1 screen redesigns, one file each, so they can run in parallel |
| **GLM 5.3 Flash** (cheap) | Mechanical, well-defined edits | Translations, icon map, tests, docs |

Order:
1. **O1 → O2 → O3** (Opus, one after another). ✅ done.
2. **G0** (GLM 5.4): shared components. Merge it before the rest.
3. **G1–G6** (GLM 5.4, in parallel; each touches different files).
4. **F1–F4** (Flash; each after the G task it follows).
5. **O4** (Opus review).

Do not start Phase 1 before O2 is merged: today all screens live in one 919-line `app/main.py`, so parallel edits would conflict.

---

## Rules for every task (all models read this)

1. **Read only what your card lists.** Don't open `core/` unless the card says so. Don't reformat files you don't change.
2. **Keep these contracts** (tests and tools depend on them):
   - `NayanApp(root, worker, speaker, *, camera_index, out_dir, size, fullscreen, voice_stop, demo_source)`.
   - Attributes `screen_name`, `primary_cmd`, `back_cmd`, `tasks`, `trials`, `result`, `languages`, `english`.
   - Methods `choose_language()`, `show_task_intro()`, `finish_tasks()`, `show_focus()`, `next_person()`, `quit(confirm=False)`.
   - Screen names used in tests: `language`, `camera_demo`, `zero`, `zero_ok`, `tasks`, `task_intro`, `capture_ok`, `capture_fail`, `near_intro`, `near_trial`, `far_intro`, `far_trial`, `card`. If a card renames one, update `tests/test_app.py` in the same change.
3. **Every user-visible string goes through translations:** `self.t("key")`, with the key in `app/lang/en.json`. Hindi goes in `app/lang/hi.json` (Flash task F1 fills any you skip). Never hard-code text.
4. **Text is drawn by Tk, never by Pillow** (Pillow breaks Hindi). Pictures are emoji images from `app/icons.py`.
5. **Never touch the camera or tracker from the UI thread.** Only `app/worker.py` does; the UI reads `worker.latest()`.
6. **Done means:**
   - `.venv\Scripts\python.exe -m pytest -q` passes.
   - `.venv\Scripts\python.exe tools\ui_snapshots.py` (after O3) renders your screens without errors.
   - You list which screens you checked in Hindi and in English.
7. **Small diffs, one commit per task**, on a branch `ui/<task-id>` (e.g. `ui/G3`). Commit message starts with the task id.

## Code map (after O2)

| File | What is in it | Who edits it |
|---|---|---|
| `app/main.py` | App shell: window chrome, `new_screen`, `actions`, `live_view`, `run_job`, `later`, polling, keys, and one-line navigation methods that forward to the screens | Opus; a G task may add one forwarding line |
| `app/screens/language.py` | Step 1 | G5 |
| `app/screens/camera.py` | Step 2: camera start-up and errors, A4 calibration (helper) | G5 |
| `app/screens/reference.py` | Step 3: zero reference | G5 |
| `app/screens/tasks.py` | Step 4: task picker, task intro, capture, capture result | G2 |
| `app/screens/focus.py` | Step 5: near and far tests | G3 |
| `app/screens/result.py` | Step 6: card, SMS, full card, next person | G4 |
| `app/ui/theme.py` | Colours, fonts, button styles (the tokens below) | O1/Opus only |
| `app/ui/widgets.py` | `LiveView`; new shared widgets go here | G1 (LiveView), Opus |
| `app/config.py` | Paths and behaviour constants | anyone, small edits |
| `tools/ui_snapshots.py` | Screenshots of every screen (see O3) | add a step when you add a screen |

A screen is a function `show_x(app, ...)` that uses the app's helpers and moves on by calling the app's navigation methods (`app.show_tasks()`), never another screen module directly. Details: `app/screens/__init__.py`.

---

## Audit of the current UI (O1, from `tools/ui_snapshots.py`, 24 screens × hi/en × 1366×768/1920×1080)

What works and must be kept:
- Black background and yellow main button read well. Hindi is shaped correctly everywhere.
- The main button is always bottom-right, Back bottom-left, and SPACE/ESC work.
- Task pictures are recognisable.

Problems, worst first:
1. **No sense of place.** The step bar is six tiny dots with no icons or names, so a patient can't tell how far along they are or what comes next.
2. **Instructions are long grey paragraphs.** Near/far intros wrap to two full-width lines of `MUTED` text at body size. The most important text on the screen is the least visible.
3. **Helper material is shown to the patient:**
   - "Camera setup (helper)" sits in the patient flow, and the demo-mode camera screen is a pointless extra stop.
   - The "no voice on this computer" line and the raw camera error string are tiny, technical, and on patient screens.
   - The session file name sits on the result screen.
4. **Content hugs the top; the lower half of most screens is empty.** This affects camera, `zero_ok`, `capture_ok`, `card_wait`, the task grid and `capture_fail`. Nothing is centred vertically.
5. **The live view gives no guidance.** A green/red border is the only feedback: no face guide, no "come closer", no "more light", no countdown. The capture starts the instant Start is pressed, and the only progress sign is a 10 px bar.
6. **The focus-trial distance number is drawn over the face** (over the placeholder in demo mode, over the patient in live mode). It should sit beside the image.
7. **STOP is a normal-sized button bottom-right**, with "Never clear" next to it at similar weight. A patient reaching for STOP can hit the wrong one.
8. **Task tiles are small at 1366×768** (about 20 % of the width each) and float at the top. The "Done" action is in the bottom bar, far from the grid.
9. **"Listen again" is small and top-right,** although for a non-reader it is the most useful button on every screen.
10. **Success screens auto-advance with no visible timer,** so a slow reader sees the screen change by surprise.
11. **The result screen mixes patient and optometrist content:** the lens map and SMS are for the doctor, while there's nothing in plain words for the patient.

---

## Design principles

- **One instruction per screen,** said aloud, shown as a picture, and written in large text. In that order of importance.
- **The patient never sees a setup option.** Camera calibration, demo, settings and technical messages live behind a helper mode (G6). Helper screens look different (see `HelperBand`).
- **Always show where you are:** a `StepBar` with icons and short names.
- **Every wait shows progress** (countdown, ring or bar), and **every error offers a fix:** a retry, a hint, and the demo fallback.
- **Big targets:** the main action is at least 12 % of the screen height, STOP at least 20 %. SPACE/ENTER always triggers the main action.
- **High contrast** (white on black, yellow main action, green ok, red stop). State is never shown by colour alone; it always has an icon and a word.
- **Centre the content.** Each screen's content is vertically centred in the area between the top bar and the action bar.

## Design tokens

Already in `app/ui/theme.py`; use the names, never raw hex.

**Colours**

| Token | Hex | Use |
|---|---|---|
| `BG` | #000000 | background |
| `FG` | #FFFFFF | instructions, titles |
| `MUTED` | #C8C8C8 | secondary text only (never the main instruction) |
| `PANEL` | #1E1E1E | tiles, live view, text boxes |
| `YELLOW` | #FFD400 | main action, current step |
| `GREEN` | #00C853 | done, good position (always with ✅ or a word) |
| `RED` | #FF3B30 | stop, error, bad position (always with ❌/🛑 or a word) |
| `SECONDARY` | #333333 | secondary buttons |
| `DARK` | #000000 | text on yellow or green |

Add **`HELPER`** = `#1565C0` (blue band for helper-only screens) when building G5/G6. Put it in `theme.py`.

**Type scale** (multiples of `app.base` = screen height ÷ 34, at least 16 px; about 23 px at 768 and 32 px at 1080):

| Role | Size | Weight | Colour |
|---|---|---|---|
| Display (language names, STOP, big distance) | 2.4 | bold | per use |
| Title (one per screen) | 1.55 | bold | `FG` |
| Instruction (the one line that says what to do) | 1.2 | bold | `FG` |
| Body (extra detail, max 2 lines) | 1.0 | normal | `MUTED` |
| Button | 1.25 (main 1.45) | bold | per button kind |
| Caption (smallest patient-visible text) | 0.8 | normal | `MUTED` |
| Helper-only text | 0.6 | normal | `MUTED`, inside `HelperBand` only |

Lines of instruction text wrap at **60 % of the screen width**, not 90 %.

**Spacing:** `S1 = 0.3·base`, `S2 = 0.6·base`, `S3 = 1.0·base`, `S4 = 2.0·base`. Use S3 between blocks and S2 inside a block.

**Sizes**

| Element | Size |
|---|---|
| Top bar | about 8 % of the height |
| Action bar | 14 % |
| Main button | at least 12 % of the height |
| STOP | at least 20 % of the height and 60 % of the width |
| Task tile | at least 18 % of the height, icon 55 % of the tile |
| Hero icon on a message screen | 5·base |
| Live view | 16:9, at most 62 % of the height, never overlapped by text except its own bottom caption |

## Components

New ones go in `app/ui/widgets.py`, with one class each and no screen logic.

| Component | Spec |
|---|---|
| `BigButton` | Today's `app.button`. Keep the API; kinds `primary`, `secondary`, `stop`, `ok`, plus `helper` (blue). Icon left, text bold. |
| `IconTile` | Square tile (`PANEL`): emoji icon on top, label under it, optional badge (✅) and sub-label (e.g. "38 cm"). Yellow ring when focused, green ring when done. |
| `StepBar` | Replaces the dots: six icons (🗣 📷 👁 📖 🔍 📋) with short labels under them. Done = green ✅ overlay, current = yellow ring and bold label, future = dim. Labels come from new keys `step_language` … `step_result`. |
| `InstructionBanner` | The one instruction line (Instruction size, `FG`), with a 🔊 button at its left that repeats the prompt. Replaces the long grey body as the main text. |
| `LiveView` | As today, plus (G1) a face-oval guide, a one-line hint, a `Countdown`, a `ProgressRing`, and a side slot for the big distance number. |
| `ProgressRing` | Circular progress drawn on a canvas (yellow arc on dark ring) with seconds left in the middle. Replaces the 10 px bar. |
| `Countdown` | 3-2-1 in Display size over the live view, spoken; then the capture starts. |
| `Toast` | Short message that slides in above the action bar for 3 s (green ok / red error, with icon). Replaces `body_flash`. |
| `HelperBand` | Thin blue band across the top of helper-only screens: "🔧 for the helper". All technical text goes here. |
| `HelperPanel` | G6's settings overlay. |

## Screen wireframes

Each screen has, top to bottom: top bar (title, `StepBar`, big 🔊) → content, vertically centred → action bar (Back left, secondary middle, main right).

- **Language (1):** two (or more) huge language tiles side by side, each showing the name in its own script, with a 🔊 "hear it" button under it. Above them, the question in every language, at Instruction size. No Back button.
- **Camera (2), patient view:** while the camera starts, a spinner with "Getting ready…" and nothing else. If calibration exists, skip straight to Reference: no "use it?" question for the patient.
- **Camera, helper view:** the A4 screens and the camera error, all with `HelperBand`.
  - A4: distance tiles (30 / 40 / 50 cm) → live view with the sheet outline and an "accepted ✓" tick.
  - Camera error: a friendly line for the patient ("The camera is not ready"); the raw error appears only in the band; "Try again" and "Demo" buttons.
- **Reference (3):**
  - Left: a vertical checklist of three picture steps (👓❌ glasses off, 📷 at eye level, 👁 look at the dot). The live view ticks them where it can (face found, head straight).
  - Right: the live view with the face oval.
  - Main button "Start" → `Countdown` → `ProgressRing` (1 s) → full-screen ✅ "Done" for 1.5 s, with a visible shrinking timer bar.
- **Tasks (4):**
  - A grid of `IconTile`s (2 rows × 4), centred, with "Done ✅" as the last tile and also as the main button.
  - The instruction line asks "Touch what you do every day"; the counter "2 done" sits under the title.
- **Task intro (4):** big task picture left, live view right, `InstructionBanner` "Put the camera where you do this; look at the dot". Start → `Countdown`.
- **Capture (4):**
  - Live view as large as possible, `ProgressRing` (5 s) beside it, an up-arrow ⬆ at the top centre pointing to the camera, and the hint line.
  - The only other button is Back (cancel).
- **Capture result (4):**
  - Success: the task picture with ✅ and "Reading · 37 cm" in Display size, auto-return after 3.5 s with a visible timer bar, and a Next button.
  - Failure: the picture with ❌, the reason as an Instruction, a "Try again" main button, and Back.
- **Focus intro (5):**
  - A three-panel picture strip showing how to move: card beside the camera, then an arrow (closer for near, away for far), then 🛑.
  - Trial dots (● ○ ○), Start as the main button, and Skip as a small helper-style button.
- **Focus trial (5):**
  - Live view on the left (60 % width). The big distance in Display size on the right, with the direction arrow under it.
  - **STOP across the full width of the action bar,** at least 20 % of the height.
  - "Never clear" / "Still clear" as a small secondary button above it, left-aligned, away from STOP.
  - A pulsing 🎤 when voice stop is active.
- **Result (6):** two big tabs at the top, "For you" (default) and "For the eye doctor".
  - **For you:** one row per task: picture + plain sentence, e.g. "Reading: glasses can help" or "Sewing: you see this clearly". These come from the existing gap and add fields only.
  - **For the eye doctor:** lens map, SMS box, QR, Copy, Full card.
  - The disclaimer is always visible above the action bar. The main button is "Next person".
  - The session file name goes to `HelperBand`.
- **Helper panel (G6):** a full-screen overlay with `HelperBand` and large toggles: text size A− / A+, camera index, recalibrate, run demo, test voice, close.

---

## Phase 0 — Opus

Status: **O1, O2 and O3 are done** (branch `ui/foundation`). The spec sections above are the result of O1.

### O1 · UI audit and final design spec  ✅ done
- **Touch:** this file only (the "Design principles" section and a new "Design tokens" section).
- **Do:**
  1. Run `.venv\Scripts\python.exe -m app --demo --windowed`; click through every screen in Hindi and English.
  2. List the problems.
  3. Write tokens: colours, type scale (relative to screen height), spacing, button sizes.
  4. Write the component list: `BigButton`, `IconTile`, `StepBar`, `LiveView`, `InstructionBanner`, `Toast`, `ProgressRing`, `HelperPanel`.
  5. Write a one-paragraph wireframe per screen.
- **Done when:** a GLM can build any screen from this file alone.

### O2 · Split `app/main.py` (no visual change)  ✅ done
- Result: see "Code map". Checked by snapshotting all 96 screen images before and after; the only pixel differences were live numbers and timestamps. All 173 tests pass. Also fixed the "invalid command name … _poll" errors on quit (timers are now cancelled).
- **Touch:** `app/main.py` and new files under `app/`.
- **Do:** move the code into:
  - `app/ui/theme.py`: tokens and fonts;
  - `app/ui/widgets.py`: `LiveView` and button/label helpers;
  - `app/screens/` with one module per flow step: `language.py`, `camera.py`, `reference.py`, `tasks.py`, `focus.py`, `result.py`.
  Each screen module gets a small base class or functions that receive the `NayanApp`. `NayanApp` keeps the contracts listed in the rules.
- **Done when:** the tests pass unchanged and the screens look identical.

### O3 · Snapshot tool  ✅ done
- Result: `tools/ui_snapshots.py` captures 24 screens per language and size (about 1 minute for all four runs). Use `--langs en --sizes 1366x768 --only tasks,capture_ok` to check just your screens. **The window briefly covers the screen; don't touch the mouse or keyboard while it runs.** When you add a screen, add a step to its `run()`.
- **Touch:** new `tools/ui_snapshots.py`, `.gitignore`.
- **Do:** drive every screen in demo mode (as `tests/test_app.py` does) in Hindi and English, at 1366×768 and 1920×1080. Include the error states (capture failed, camera error). Save PNGs to `data/ui_snapshots/<lang>_<size>_<screen>.png`.
- **Done when:** one command renders every screen, so later tasks can be checked by looking at images.

---

## Phase 1 — GLM 5.4 (G0 first, then G1–G6 in parallel)

### G0 · Shared components (`app/ui/widgets.py`, `app/ui/theme.py`, `app/main.py` chrome only)
- **Build in `widgets.py`,** exactly as specified in "Components": `StepBar`, `InstructionBanner`, `Toast`, `HelperBand`, `IconTile`, `ProgressRing`, `Countdown`. Each is a class taking the parent widget plus explicit sizes/fonts/colours, with no app logic.
- **Theme:** add the `HELPER` colour and a `helper` button kind to `theme.py`.
- **Wire into `app/main.py`:**
  - the `StepBar` replaces the dots in `_refresh_chrome`;
  - `app.toast(text, kind)` replaces the body of `body_flash` (keep the method name);
  - `app.helper_band(parent, text)` and `app.instruction(parent, text)` helpers that build those widgets;
  - make the 🔊 button at least 1.5× its current size.
- **Translations:** new text keys (`step_language` … `step_result`, `helper_band`) in `en.json` only; F1 adds Hindi.
- **Don't change any screen module.**
- **Done when:** tests pass, `tools/ui_snapshots.py` shows the new step bar on every screen, and the other components are unused but importable. Add a small test that builds each component in a Tk window.

### G1 · Live-view coaching (`app/ui/widgets.py` LiveView, `app/worker.py`)
- **Face oval overlay** that turns green when the face is placed well.
- **One plain hint at a time,** from `LiveFrame.reason` and distance: "come closer", "move back", "turn to face the camera", "keep eyes open", "hold still", "more light".
- **For "more light":** add `brightness` (mean grey level of the face area) to `LiveFrame` in the worker.
- **A 3-2-1 spoken countdown** before every capture, and a **progress ring** instead of the thin bar.

### G2 · Task picker and capture (`app/screens/tasks.py`)
- **Larger tiles:** a captured tile shows a ✅ and its distance ("38 cm").
- **A counter** of how many tasks are done, and a clear **Done** tile in the grid.
- **An "Other work" tile** (generic icon, stored as `other`).
- **Capture screen:** a big up-arrow toward the camera dot, the countdown and ring from G1, and a friendly success screen with the task picture.

### G3 · Focus tests (`app/screens/focus.py`)
- **Full-width STOP button,** at least 20 % of the screen height.
- **Trial dots** (● ○ ○).
- **A pulsing microphone icon** when voice stop is active.
- **An animated arrow** showing the direction to move (closer for near, away for far).
- **Big live distance** in cm, a short "Good" screen between trials, and a clear skip for helpers.

### G4 · Result screen (`app/screens/result.py`)
- **Two tabs, both reachable with one tap:**
  - **"For you" (patient):** each task's picture with a plain-words result, e.g. "Reading: glasses can help" / "पढ़ना: चश्मा मदद कर सकता है". These sentences are derived only from the existing gap and add fields, with no new claims.
  - **"For the eye doctor":** the lens map, the SMS, Copy, and Full card.
- **A QR code of the SMS text,** so a phone can scan it. Use the `qrcode` package: pin it in both requirements files; it works offline.
- **The disclaimer is always visible.**

### G5 · Start and setup flow (`app/screens/language.py`, `camera.py`, `reference.py`)
- **Language tiles** each have a "🔊 hear it" button that plays that language's greeting.
- **Camera calibration screens** become helper-only, entered from G6's helper panel or automatically when no calibration exists, and get a helper style (different colour band, "for the helper" label).
- **Reference screen:** an illustration row (glasses off → camera at eye level → look at dot) with the step currently checked highlighted live.

### G6 · Helper panel and kiosk behaviour (new `app/screens/helper.py`, `app/main.py` hooks)
- **Open it** by holding the logo for 2 s, or with F2.
- **It contains:** text size A− / A+ (scales `base`), camera index, recalibrate camera, run demo, test voice, volume hint.
- **Idle reset:** after 3 minutes with no input on the result screen, return to the language screen.
- **Never shown to patients by default.**

---

## Phase 1 — GLM 5.3 Flash (mechanical)

### F1 · Translations (after each G task)
- **Touch:** `app/lang/hi.json`, `app/lang/en.json` only.
- **Do:** for every key in `en.json` missing from `hi.json`, add a simple, polite Hindi translation; keep every `{placeholder}` identical.
- **Done when:** `pytest tests/test_app.py -q` passes. List new keys at the end of your reply so a Hindi speaker can review them.

### F2 · Icon map (after O1)
- **Touch:** `app/icons.py` (the `ICON` and `TASKS` dicts) only.
- **Do:** make icons match the O1 component list, one emoji per meaning, no duplicates for different meanings.
- **Done when:** `pytest -q` passes.

### F3 · Tests for new screens (after each G task)
- **Touch:** `tests/test_app.py` only.
- **Do:** extend the demo-flow test to step through the new or renamed screens and states that G task added (e.g. helper panel opens on F2, result tabs switch). Follow the existing `pump()` / `primary_cmd()` pattern; no camera, no sound.

### F4 · Docs (after O4)
- **Touch:** `README.md` (the "Run the patient app" section) and `HANDOFF.md` (§19 Flow and controls).
- **Do:** update keys, screens and options to match the new UI. Add a screenshot list pointing at `tools/ui_snapshots.py`.

---

## Phase 2 — Opus

### O4 · Review and integrate
- **Merge in this order:** `ui/G*` branches into `main` one at a time, running tests after each.
- **Review** each diff (`git diff main...ui/G3`), not whole files.
- **Run** `tools/ui_snapshots.py` and inspect the PNGs: overflow, clipped icons, Hindi rendering, contrast.
- **Fix** cross-screen inconsistencies.
- **Finally,** one live-camera run-through on the laptop.

**Round 1 (G0 + F1–F4): ✅ merged into `main`.**
- **Review:** each commit touched only its card's files. The widgets are solid: Tk images are kept alive, timers are cleaned up, and `Countdown` stops itself when its canvas goes.
- **Fixed in review:**
  - G0 had loosened `test_all_languages_complete` to ignore missing keys; it's strict again (see the note on F1).
  - `app.toast()` now replaces a toast still on screen instead of stacking (with a test).
  - G0's code uses F2's `ICON["tasks"]` / `ICON["helper"]` instead of literal emoji.
- **Checked:**
  - 174 tests pass;
  - all 96 snapshots (step bar, toast, bigger 🔊);
  - live camera at 1366×768 in Hindi: step bar and toast over the real camera, 15.5 fps, same as before G0.
- **Still open, belonging to G5/G6:** the "no voice on this computer" line and the "Camera setup (helper)" screens are still shown to the patient.

**Round 2 (G1–G6 + F1/F3/F4): ✅ built by Opus on branch `ui/round2`, merged into `main`.** One commit per task:
- each task's strings were added in English and Hindi together (F1), so the strict language test stayed green;
- tests (F3) were added with each task: coaching-hint rules, face box/brightness, task tiles, full-width STOP (≥ 20 % of the height), result tabs and statuses, the helper panel (SPACE blocked, A+ rebuild), and the idle reset.

Checked:
- 20 app tests and the full suite pass;
- all 96 snapshots reviewed in Hindi and English at both sizes; one layout fix: the eye-doctor tab overflowed, so its buttons now sit side by side and the map and QR are smaller;
- live camera at 1366×768: hints react (head turned → "turn to face the camera"), checklist ticks, the reference calibration works, 15 fps.

Not checked: a full live run of tasks and focus trials with a person, and touch screens.

**Rule for the next rounds:** never loosen a test to make a task pass. If a G task adds English keys, its branch may fail `test_all_languages_complete` until F1 adds the Hindi; run F1 on the same branch before asking for review.

---

## Paste-in prompts for Zcode

Same shape for every task: replace `<ID>`. The model reads the card itself, so the prompt stays tiny.

```
You are working in the Nayan Mitra repo. Read docs/UI_PLAN.md: the "Rules for every task" section,
"Design principles", "Design tokens" (if present), and task card <ID>. Do task <ID> only, on a branch
ui/<ID>. Touch only the files the card lists. When done, run the tests, list what you changed, what you
checked in Hindi and English, and anything you could not check.
```

For F1 (cheap model), shorter:

```
Repo: Nayan Mitra. Follow docs/UI_PLAN.md task F1 exactly. Touch only app/lang/hi.json and en.json.
Run: .venv\Scripts\python.exe -m pytest tests/test_app.py -q. Reply with the list of new Hindi strings.
```

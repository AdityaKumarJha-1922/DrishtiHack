"""App: translations, voice selection, and the whole demo flow driven through Tk (no camera, no sound)."""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest

from app import i18n
from app.icons import TASKS, emoji_image
from app.tts import SilentSpeaker, VoiceInfo, find_espeak, pick_voice
from core.capture import Session
from core.report import parse_sms

DEMO = Path(__file__).resolve().parents[1] / "app" / "demo" / "demo_session.json"


# ---------------------------------------------------------------- translations

def test_all_languages_complete():
    langs = i18n.available_languages()
    codes = [l.code for l in langs]
    assert {"en", "hi"} <= set(codes)
    ref = next(l for l in langs if l.code == "en")
    for lang in langs:
        # Strict on purpose: a missing key would show English on a Hindi screen. A task that adds
        # English keys may leave this failing on its own branch until F1 adds the translations.
        assert i18n.check_language(lang, ref) == [], lang.code
        assert lang.font and lang.name and lang.tts.get("windows_languages")


def test_every_task_has_a_label():
    en = i18n.load_language(i18n.LANG_DIR / "en.json")
    for task_id, _ in TASKS:
        assert f"task_{task_id}" in en.strings


def test_translator_fallback_and_format():
    en = i18n.Language("en", "English", "Segoe UI", strings={"a": "A {x}", "b": "B"})
    xx = i18n.Language("xx", "X", "Segoe UI", strings={"a": "XA {x}"})
    t = i18n.Translator(xx, en)
    assert t("a", x=1) == "XA 1" and t("b") == "B" and t("missing") == "missing"


def test_check_language_reports_problems():
    ref = i18n.Language("en", "English", "f", strings={"a": "{cm} cm", "b": "x"})
    bad = i18n.Language("xx", "X", "f", strings={"a": "{n} cm", "c": "y"})
    problems = " ".join(i18n.check_language(bad, ref))
    assert "missing 'b'" in problems and "placeholders" in problems and "unknown key 'c'" in problems


def test_new_language_is_just_a_file(tmp_path):
    src = json.loads((i18n.LANG_DIR / "en.json").read_text(encoding="utf-8"))
    src.update(code="mr", name="मराठी", order=3)
    (tmp_path / "en.json").write_text((i18n.LANG_DIR / "en.json").read_text(encoding="utf-8"), encoding="utf-8")
    (tmp_path / "mr.json").write_text(json.dumps(src, ensure_ascii=False), encoding="utf-8")
    assert [l.code for l in i18n.available_languages(tmp_path)] == ["en", "mr"]


# ---------------------------------------------------------------- voices

def test_pick_voice_order_and_language():
    voices = [VoiceInfo("Zira", ("409",)), VoiceInfo("Heera", ("4009",)), VoiceInfo("Kalpana", ("439",))]
    assert pick_voice(voices, ["4009", "409"]).name == "Heera"
    assert pick_voice(voices, ["439"]).name == "Kalpana"
    assert pick_voice(voices[:2], ["439"]) is None
    assert pick_voice([VoiceInfo("Multi", ("409", "9"))], ["9"]).name == "Multi"


def test_find_espeak_uses_path(monkeypatch):
    monkeypatch.setattr("shutil.which", lambda name: r"C:\x\espeak-ng.exe" if name == "espeak-ng" else None)
    assert find_espeak() == r"C:\x\espeak-ng.exe"


def test_piper_model_path(tmp_path):
    from app.tts import piper_model_path

    assert piper_model_path("", tmp_path) is None
    (tmp_path / "v.onnx").write_bytes(b"x")
    assert piper_model_path("v", tmp_path) is None            # config json missing
    (tmp_path / "v.onnx.json").write_text("{}")
    assert piper_model_path("v", tmp_path) == tmp_path / "v.onnx"


def test_hindi_piper_voice_speaks(monkeypatch):
    """Real Piper Hindi model, playback intercepted: switch is instant, audio is produced."""
    from app.tts import Speaker, piper_available, piper_model_path

    hi = i18n.load_language(i18n.LANG_DIR / "hi.json")
    if not piper_available() or piper_model_path(hi.tts.get("piper_voice", "")) is None:
        pytest.skip("piper-tts or models/piper/<voice>.onnx not installed")
    import sounddevice as sd

    played = []
    monkeypatch.setattr(sd, "play", lambda data, sr: played.append((len(data), sr)))
    monkeypatch.setattr(sd, "stop", lambda: None)
    s = Speaker(enable_windows=False, espeak_path=None)
    t = time.perf_counter()
    assert s.set_language(hi.tts, wait=False).startswith("voice: Piper")
    assert time.perf_counter() - t < 0.2 and s.speaks
    s.say(hi.strings["btn_stop"])
    end = time.monotonic() + 60
    while not played and time.monotonic() < end:
        time.sleep(0.05)
    s.close()
    assert played, "no audio"
    samples, sr = played[0]
    assert sr == 22050 and 0.2 < samples / sr < 3.0


SAY_LISTING = """\
Alex                en_US    # Most people recognize me by my voice.
Lekha               hi_IN    # नमस्ते, मेरा नाम लेखा है।
Rishi               en_IN    # Hello, my name is Rishi. I am an Indian-English voice.
Eddy (English (UK)) en_GB    # Hello! My name is Eddy.
"""


def test_mac_say_voice_parsing_and_choice():
    from app.tts import parse_say_voices, pick_mac_voice

    voices = parse_say_voices(SAY_LISTING)
    assert ("Lekha", "hi_IN") in voices and ("Eddy (English (UK))", "en_GB") in voices
    en = i18n.load_language(i18n.LANG_DIR / "en.json")
    hi = i18n.load_language(i18n.LANG_DIR / "hi.json")
    assert pick_mac_voice(voices, en.tts["mac_locales"]) == "Rishi"         # en_IN preferred
    assert pick_mac_voice(voices, hi.tts["mac_locales"]) == "Lekha"
    assert pick_mac_voice(voices[:1], hi.tts["mac_locales"]) is None


def test_language_font_per_platform(monkeypatch):
    monkeypatch.setattr(i18n.sys, "platform", "darwin")
    assert i18n.load_language(i18n.LANG_DIR / "hi.json").font == "Kohinoor Devanagari"
    monkeypatch.setattr(i18n.sys, "platform", "win32")
    assert i18n.load_language(i18n.LANG_DIR / "hi.json").font == "Nirmala UI"


def test_emoji_bitmap_strike_path():
    """The fixed-size path used for Apple/Noto colour emoji: draw big, crop, scale, centre."""
    from PIL import Image

    from app import icons

    if not Path(icons.EMOJI_FONT).is_file():
        pytest.skip("no colour emoji font on this machine")
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    icons._draw_emoji(img, "📖", 64, strikes=(160,))
    x0, y0, x1, y1 = img.getbbox()
    assert max(x1 - x0, y1 - y0) == pytest.approx(64 * 0.78, abs=2)
    assert abs((x0 + x1) / 2 - 32) <= 2 and abs((y0 + y1) / 2 - 32) <= 2


def test_emoji_icons_render():
    img = emoji_image("📖", 64, "✅")
    assert img.size == (64, 64) and img.getbbox() is not None


# ---------------------------------------------------------------- shared UI components (G0)

def test_ui_components_build(tk_root):
    """G0: every shared component builds in a Tk window and answers its basic calls."""
    import tkinter as tk

    from app.ui.widgets import (Countdown, HelperBand, IconTile, InstructionBanner,
                                ProgressRing, StepBar, Toast)

    font = ("Segoe UI", -18, "bold")
    top = tk.Toplevel(tk_root)
    try:
        steps = StepBar(top, [("🗣️", "Language"), ("📷", "Camera"), ("📖", "Tasks")], size=33, font=font)
        steps.set_step(1)                                   # Language done, Camera current, Tasks to come
        assert [l.cget("text") for l in steps.labels] == ["Language", "Camera", "Tasks"]
        assert steps.labels[1].cget("fg") != steps.labels[2].cget("fg")   # current vs future

        said = []
        banner = InstructionBanner(top, "Put the camera where you do this work.", font=font, wrap=400,
                                   icon_size=24, on_speak=lambda: said.append(1))
        banner.btn.invoke()
        assert said == [1] and banner.label.cget("text").startswith("Put the camera")

        band = HelperBand(top, "for the helper", "raw camera error", font=font, icon_size=24, wrap=300)
        band.set_detail("other error")
        assert band.detail.cget("text") == "other error"

        clicks = []
        tile = IconTile(top, "📖", "Reading", size=120, font=font, sub="38 cm", font_sub=font,
                        command=lambda: clicks.append(1))
        tile.set_state("done")
        tile.invoke()
        assert clicks == [1] and tile.itemcget(tile.badge_item, "state") == "normal"

        ring = ProgressRing(top, size=90, font=font, seconds=4)
        ring.set_progress(0.5)
        assert ring.itemcget(ring.arc_item, "extent") == "-179.95" and ring.itemcget(ring.text_item, "text") == "2"
        ring.set_progress(None)
        assert ring.itemcget(ring.text_item, "state") == "hidden"

        cd = Countdown(tk.Canvas(top, width=90, height=90, highlightthickness=0), font=font, step_ms=10)
        ticks, done = [], []
        cd.start(lambda: done.append(1), ticks.append)
        pump(tk_root, lambda: done, timeout=5)
        assert ticks == [3, 2, 1]

        toast = Toast(top, "Please do at least one task first.", "error", font=font, icon_size=24, wrap=300,
                      ms=10 ** 6)
        assert toast.winfo_exists()
        toast.close()
        assert not toast.winfo_exists()
    finally:
        top.destroy()


# ---------------------------------------------------------------- live-view coaching (G1)

def test_coaching_hint_priorities():
    from app.ui.coaching import HINT_KEYS, coaching_hint
    from app.worker import LiveFrame

    centred = (540.0, 150.0, 740.0, 450.0)                   # face box in a 1280x720 frame
    ok = LiveFrame(found=True, ok=True, reason="ok", face_box=centred, brightness=130, distance_cm=50)
    assert coaching_hint(ok, (35, 75)) is None
    assert coaching_hint(LiveFrame(found=False)) == "hint_face"
    dark = LiveFrame(found=True, ok=True, reason="ok", face_box=centred, brightness=30)
    assert coaching_hint(dark) == "hint_light"
    turned = LiveFrame(found=True, reason="head_yaw", face_box=centred, brightness=130)
    assert coaching_hint(turned) == "hint_turn"
    corner = LiveFrame(found=True, ok=True, reason="ok", face_box=(0.0, 0.0, 200.0, 300.0), brightness=130)
    assert coaching_hint(corner) == "hint_center"
    near = LiveFrame(found=True, ok=True, reason="ok", face_box=centred, brightness=130, distance_cm=25)
    far = LiveFrame(found=True, ok=True, reason="ok", face_box=centred, brightness=130, distance_cm=90)
    assert coaching_hint(near, (35, 75)) == "hint_back" and coaching_hint(far, (35, 75)) == "hint_closer"
    assert coaching_hint(near) is None                       # no target: any distance is fine
    assert coaching_hint(LiveFrame(found=True, reason="blink", face_box=centred, brightness=130)) == "hint_eyes"
    assert coaching_hint(LiveFrame(found=True, reason="blur", face_box=centred, brightness=130)) == "hint_still"
    en = i18n.load_language(i18n.LANG_DIR / "en.json")
    assert all(k in en.strings for k in HINT_KEYS)


def test_face_box_and_brightness():
    import numpy as np

    from app.worker import face_box_and_brightness

    frame = np.zeros((720, 1280, 3), np.uint8)
    frame[100:300, 200:400] = 200
    box, level = face_box_and_brightness(frame, np.array([[200.0, 100.0], [399.0, 299.0]]))
    assert box == (200.0, 100.0, 399.0, 299.0) and level == pytest.approx(200, abs=1)


# ---------------------------------------------------------------- full demo flow

@pytest.fixture(scope="module")
def _tk_interp():
    """One Tk interpreter for the module: creating a second one in the same
    process intermittently fails to load tk.tcl on Windows (the app itself
    only ever creates one)."""
    tk = pytest.importorskip("tkinter")
    try:
        root = tk.Tk()
    except tk.TclError as exc:
        pytest.skip(f"no display: {exc}")
    root.withdraw()
    yield root
    root.destroy()


@pytest.fixture
def tk_root(_tk_interp):
    """A fresh top-level window per test; the app destroys it on quit."""
    import tkinter as tk

    top = tk.Toplevel(_tk_interp)
    yield top
    if top.winfo_exists():
        top.destroy()


def pump(root, cond, timeout=20.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        root.update()
        if cond():
            return True
        time.sleep(0.01)
    raise AssertionError("timed out waiting for the app")


@pytest.mark.parametrize("lang_code", ["hi", "en"])
def test_demo_flow_end_to_end(tk_root, tmp_path, lang_code):
    from app.main import NayanApp
    from app.ui.widgets import Toast
    from app.worker import DemoWorker

    worker = DemoWorker(Session.load(str(DEMO)), speed=25).start()
    speaker = SilentSpeaker()
    app = NayanApp(tk_root, worker, speaker, out_dir=str(tmp_path), size=(1280, 800), fullscreen=False,
                   demo_source=str(DEMO), countdown_ms=10)
    try:
        assert app.screen_name == "language"
        assert app.stepbar._step == 0                       # G0: step bar marks Language as current
        app.choose_language(next(l for l in app.languages if l.code == lang_code))
        assert app.screen_name == "zero"                    # G5: demo / calibrated camera go straight to Look
        assert app.stepbar._step == 2                       # G0: Look
        app.primary_cmd()                                   # Start
        pump(tk_root, lambda: app.screen_name == "zero_ok")
        assert worker.person is not None
        app.primary_cmd()                                   # Next
        assert app.screen_name == "tasks"
        assert app.stepbar._step == 3                       # G0: Tasks
        app.finish_tasks()                                  # no task yet: must refuse
        app.finish_tasks()                                  # a second tap replaces the toast (O4)
        assert app.screen_name == "tasks"
        toasts = [w for w in app.content.winfo_children() if isinstance(w, Toast)]   # G0: refusal is a Toast
        assert len(toasts) == 1 and toasts[0].winfo_exists()
        pump(tk_root, lambda: not any(isinstance(w, Toast) and w.winfo_exists()
                                      for w in app.content.winfo_children()), timeout=6)   # it leaves by itself

        for task_id in ["reading", "sewing", "shop", "phone"]:
            app.show_task_intro(task_id)
            app.primary_cmd()                               # Start capture
            pump(tk_root, lambda: app.screen_name in ("capture_ok", "capture_fail"))
            assert app.screen_name == "capture_ok", task_id
            app.primary_cmd()                               # Next
        assert list(app.tasks) == ["reading", "sewing", "shop", "phone"]
        assert app.screen_name == "tasks"                   # G2: done tiles show ✅ and the distance
        reading = app.tiles["reading"]
        assert reading.state == "done" and reading.itemcget(reading.sub_item, "text").strip()
        assert app.tiles["__done__"].state == "focused"

        app.primary_cmd()                                   # Done -> near test
        for kind in ("near", "far"):
            for n in range(3):
                pump(tk_root, lambda: app.screen_name == f"{kind}_intro")
                app.primary_cmd()                           # Start trial
                assert app.screen_name == f"{kind}_trial"
                pump(tk_root, lambda: len(app.trials[kind]) == n + 1)
        pump(tk_root, lambda: app.screen_name == "card", timeout=60)
        assert app.stepbar._step == 5                       # G0: Result

        sms = app.result["sms_text"]
        d = parse_sms(sms)
        assert [t["name"] for t in d["tasks"]] == ["reading", "sewing", "shop", "phone"]
        assert d["near"] == {"status": "measured", "cm": 48} and d["far"]["status"] == "clear"
        for key in ("lens_map", "card", "strip", "session"):
            assert Path(app.result[key]).is_file()
        statuses = dict(app.result["statuses"])            # G4: patient tab, from the gap fields only
        assert statuses["reading"] == "near_gap" and statuses["shop"] == "clear"
        assert app.result_tab == "you"
        app.show_result_tab("doctor")
        assert app.result_tab == "doctor" and app.screen_name == "card"
        saved = json.loads(Path(app.result["session"]).read_text(encoding="utf-8"))
        assert saved["notes"]["app"]["language"] == lang_code and "focus_tests" in saved["notes"]

        app.primary_cmd()                                   # Next person
        assert app.screen_name == "language" and app.tasks == {}
        assert speaker.said, "prompts were sent to the speaker"
    finally:
        app.quit(confirm=False)


def test_stop_button_ends_demo_trial_early(tk_root, tmp_path):
    from app.main import NayanApp
    from app.worker import DemoWorker

    worker = DemoWorker(Session.load(str(DEMO)), speed=1).start()
    app = NayanApp(tk_root, worker, SilentSpeaker(), out_dir=str(tmp_path), size=(1280, 800), fullscreen=False)
    try:
        app.choose_language(app.english)
        app.show_focus("near")
        app.primary_cmd()                                   # Start trial (demo moves 45 -> 48 cm over 3 s)
        pump(tk_root, lambda: worker.busy)
        tk_root.update()                                    # G3: STOP is the widest, tallest button
        stop_btn = max(app.bottom.winfo_children(), key=lambda w: w.winfo_width())
        assert stop_btn.winfo_height() >= 0.2 * app.H * 0.95 and stop_btn.winfo_width() >= 0.6 * app.W
        app.primary_cmd()                                   # STOP (also what SPACE does)
        pump(tk_root, lambda: len(app.trials["near"]) == 1, timeout=5)
        t = app.trials["near"][0]
        assert t.outcome == "stop" and t.signal == "key" and 440 <= t.distance_mm <= 485
    finally:
        app.quit(confirm=False)


def test_helper_panel_text_size_and_idle_reset(tk_root, tmp_path):
    """G6: F2 opens the helper panel, SPACE does not reach the screen behind it, A+ rebuilds the same
    screen bigger, and the result screen returns to the start after the idle time."""
    from app.main import NayanApp
    from app.screens import helper
    from app.worker import DemoWorker

    worker = DemoWorker(Session.load(str(DEMO)), speed=25).start()
    app = NayanApp(tk_root, worker, SilentSpeaker(), out_dir=str(tmp_path), size=(1280, 800), fullscreen=False,
                   countdown_ms=10)
    try:
        app.choose_language(app.english)
        app.show_tasks()
        base = app.base
        app.root.event_generate("<F2>")
        tk_root.update()
        app.open_helper()                                   # (event delivery needs focus; call directly too)
        assert app.helper_panel is not None
        pressed = []
        app.primary_cmd = lambda: pressed.append(1)
        app._key_primary()
        assert pressed == []                                # SPACE blocked while the panel is open
        helper.set_text_scale(app, +1)
        assert app.text_scale == 1.15 and app.base > base and app.screen_name == "tasks"
        assert app.helper_panel is not None                 # reopened after the rebuild
        app.close_helper()
        assert app.helper_panel is None

        app.show_task_intro("reading")
        app.primary_cmd()
        pump(tk_root, lambda: app.screen_name == "capture_ok")
        app.idle_reset_s = 0.3
        app.show_focus("near")
        app.show_card()
        pump(tk_root, lambda: app.screen_name == "card", timeout=60)
        pump(tk_root, lambda: app.screen_name == "language", timeout=5)
        assert app.tasks == {}
    finally:
        app.quit(confirm=False)

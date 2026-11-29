"""Offline spoken prompts.

Backends, tried in this order for each language (config in the language file,
see app/i18n.py, key "tts"):

1. Piper neural TTS (``piper-tts``), if ``piper_voice`` is set and the model
   ``models/piper/<piper_voice>.onnx`` (+ ``.onnx.json``) exists. Used for
   Hindi: hi_IN-priyamvada-medium. Played with sounddevice.
2. Windows voices through SAPI (comtypes). Both the classic SAPI voices and
   the newer "OneCore" voices are searched, matched by language id.
   On the project laptop: English (India) Ravi/Heera, English (US)
   David/Zira/Mark - no Hindi Windows voice.
3. macOS ``say`` (built into macOS), voice picked by locale from
   ``mac_locales`` (e.g. en_IN, hi_IN); more voices can be added in System
   Settings > Accessibility > Spoken Content > System Voice > Manage Voices.
4. espeak-ng command line (``espeak-ng -v hi``), if installed.
5. Silent: prompts are only shown on screen (the app works the same).

All speech runs on one background thread; a new prompt interrupts the
previous one. Piper voices can be loaded and warmed up ahead of time with
``preload`` (the first synthesis takes several seconds; later ones are
~15x faster than real time on the project laptop) and synthesized prompts are
cached, since the same prompts repeat for every patient.
"""
from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

PIPER_DIR = Path(__file__).resolve().parents[1] / "models" / "piper"
SAPI_CATEGORIES = (  # OneCore first: better voices, includes English (India)
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech_OneCore\Voices",
    r"HKEY_LOCAL_MACHINE\SOFTWARE\Microsoft\Speech\Voices",
)
SVSF_ASYNC = 1
SVSF_PURGE = 2
PIPER_CACHE_SIZE = 64


@dataclass
class VoiceInfo:
    name: str
    languages: Tuple[str, ...]  # lower-case hex LCIDs, e.g. ("4009",)
    token: object = None


def pick_voice(voices: Sequence[VoiceInfo], wanted: Iterable[str]) -> Optional[VoiceInfo]:
    """First voice matching the wanted language ids, in the order they are wanted."""
    for lang in [w.lower() for w in wanted]:
        for v in voices:
            if lang in v.languages:
                return v
    return None


def find_espeak() -> Optional[str]:
    """Path of espeak-ng(.exe) on PATH or in the default install folders."""
    exe = shutil.which("espeak-ng") or shutil.which("espeak")
    if exe:
        return exe
    for base in (os.environ.get("ProgramFiles", r"C:\Program Files"), os.environ.get("ProgramFiles(x86)", "")):
        cand = os.path.join(base, "eSpeak NG", "espeak-ng.exe") if base else ""
        if cand and os.path.isfile(cand):
            return cand
    return None


_SAY_LINE = re.compile(r"^(?P<name>.+?)\s+(?P<locale>[a-z]{2,3}_[A-Za-z0-9]{2,4})\s+#")


def parse_say_voices(listing: str) -> List[Tuple[str, str]]:
    """Parse the output of ``say -v ?`` into (voice name, locale) pairs."""
    out = []
    for line in listing.splitlines():
        m = _SAY_LINE.match(line.strip())
        if m:
            out.append((m.group("name").strip(), m.group("locale")))
    return out


def pick_mac_voice(voices: Sequence[Tuple[str, str]], locales: Iterable[str]) -> Optional[str]:
    """First voice whose locale is wanted, in the order wanted (case-insensitive)."""
    for loc in [l.lower() for l in locales]:
        for name, vloc in voices:
            if vloc.lower() == loc:
                return name
    return None


def mac_voices() -> List[Tuple[str, str]]:
    """Installed macOS voices (empty list on other systems)."""
    if sys.platform != "darwin" or not shutil.which("say"):
        return []
    try:
        listing = subprocess.run(["say", "-v", "?"], capture_output=True, text=True, timeout=10).stdout
    except Exception:
        return []
    return parse_say_voices(listing)


def piper_model_path(voice: str, piper_dir: Path = PIPER_DIR) -> Optional[Path]:
    """``models/piper/<voice>.onnx`` if it and its .onnx.json exist."""
    if not voice:
        return None
    onnx = Path(piper_dir) / f"{voice}.onnx"
    return onnx if onnx.is_file() and onnx.with_suffix(".onnx.json").is_file() else None


def piper_available() -> bool:
    try:
        import piper  # noqa: F401
        import sounddevice  # noqa: F401
    except Exception:
        return False
    return True


class PiperEngine:
    """One loaded Piper voice with a prompt cache (used on the speaker thread)."""

    def __init__(self, model: Path, length_scale: Optional[float] = None) -> None:
        from piper import PiperVoice
        from piper.config import SynthesisConfig

        self.voice = PiperVoice.load(str(model))
        self.config = SynthesisConfig(length_scale=length_scale)
        self.cache: "OrderedDict[str, tuple]" = OrderedDict()
        self.lock = threading.Lock()

    def audio(self, text: str):
        """(int16 numpy array, sample rate) for ``text``, cached. Thread-safe."""
        with self.lock:
            return self._audio(text)

    def _audio(self, text: str):
        import numpy as np

        hit = self.cache.get(text)
        if hit is not None:
            self.cache.move_to_end(text)
            return hit
        chunks = list(self.voice.synthesize(text, self.config))
        if not chunks:
            return None
        out = (np.concatenate([c.audio_int16_array for c in chunks]), chunks[0].sample_rate)
        self.cache[text] = out
        if len(self.cache) > PIPER_CACHE_SIZE:
            self.cache.popitem(last=False)
        return out


class Speaker:
    """Background speaker. ``set_language`` returns a status line; ``say`` never blocks."""

    def __init__(self, enable_windows: bool = True, espeak_path: Optional[str] = "auto",
                 enable_piper: bool = True) -> None:
        self._q: "queue.Queue[tuple]" = queue.Queue()
        self.backend = "silent"
        self.voice_name = ""
        self.pending = False
        self._enable_windows = enable_windows
        self._enable_piper = enable_piper and piper_available()
        self._espeak = find_espeak() if espeak_path == "auto" else espeak_path
        self._proc: Optional[subprocess.Popen] = None
        self._piper: dict = {}          # model path -> PiperEngine
        self._piper_lock = threading.Lock()
        self._engine: Optional[PiperEngine] = None
        self._thread = threading.Thread(target=self._run, daemon=True, name="tts")
        self._thread.start()

    # -- public API (any thread) ---------------------------------------------
    def preload(self, tts_cfgs: Iterable[dict], warm_texts: Sequence[str] = ()) -> None:
        """Load and warm up the Piper voices of these languages on a separate thread,
        so neither the UI nor speech in another language waits for it."""
        cfgs, texts = list(tts_cfgs), list(warm_texts)

        def work():
            for cfg in cfgs:
                engine = self._load_piper(cfg)
                if engine is not None:
                    engine.audio("नमस्ते" if cfg.get("piper_voice", "").startswith("hi") else "Hello")
                    for text in texts:
                        engine.audio(text)

        threading.Thread(target=work, daemon=True, name="tts-preload").start()

    def set_language(self, tts_cfg: dict, timeout: float = 10.0, wait: bool = True) -> str:
        """Switch voice; prompts queued afterwards use it.

        With ``wait=False`` it returns at once and ``pending`` stays True until
        the speech thread has switched (then ``backend``/``speaks`` are valid).
        A Piper voice never waits for its model to load; the first prompt does,
        on the speech thread.
        """
        self.pending = True
        if self._enable_piper and piper_model_path(tts_cfg.get("piper_voice", "")) is not None:
            self.backend, self.voice_name = "piper", f"Piper {tts_cfg['piper_voice']}"
            self._q.put(("lang", tts_cfg, None))
            return f"voice: {self.voice_name}"
        reply: "queue.Queue[str]" = queue.Queue()
        self._q.put(("lang", tts_cfg, reply))
        if not wait:
            return "voice: switching"
        try:
            return reply.get(timeout=timeout)
        except queue.Empty:
            return "voice: no answer from speech engine"

    def say(self, text: str) -> None:
        if text:
            self._q.put(("say", text))

    def stop(self) -> None:
        self._q.put(("stop",))

    def close(self) -> None:
        self._q.put(("quit",))

    @property
    def speaks(self) -> bool:
        return self.backend != "silent"

    # -- worker thread -------------------------------------------------------
    def _load_piper(self, cfg: dict) -> Optional[PiperEngine]:
        if not self._enable_piper:
            return None
        model = piper_model_path(cfg.get("piper_voice", ""))
        if model is None:
            return None
        key = str(model)
        with self._piper_lock:
            if key not in self._piper:
                try:
                    self._piper[key] = PiperEngine(model, cfg.get("piper_length_scale"))
                except Exception:
                    self._piper[key] = None
            return self._piper[key]

    def _run(self) -> None:
        sapi = None
        voices: List[VoiceInfo] = []
        if self._enable_windows:
            try:
                import comtypes
                import comtypes.client

                comtypes.CoInitialize()
                sapi = comtypes.client.CreateObject("SAPI.SpVoice")
                voices = self._windows_voices(comtypes.client)
            except Exception:
                sapi = None
        espeak_voice = ""
        mac_list = mac_voices()
        mac_voice, mac_rate = "", None
        while True:
            msg = self._q.get()
            kind = msg[0]
            try:
                if kind == "quit":
                    self._stop_all(sapi)
                    return
                if kind == "lang":
                    cfg, reply = msg[1], msg[2]
                    self._stop_all(sapi)
                    self._engine = self._load_piper(cfg)
                    v = pick_voice(voices, cfg.get("windows_languages", [])) if sapi is not None else None
                    if self._engine is not None:
                        self.backend, self.voice_name = "piper", f"Piper {cfg['piper_voice']}"
                    elif v is not None:
                        sapi.Voice = v.token
                        sapi.Rate = int(cfg.get("rate", 0))
                        self.backend, self.voice_name = "windows", v.name
                    elif pick_mac_voice(mac_list, cfg.get("mac_locales", [])):
                        mac_voice = pick_mac_voice(mac_list, cfg.get("mac_locales", []))
                        mac_rate = cfg.get("mac_rate")
                        self.backend, self.voice_name = "macsay", f"macOS {mac_voice}"
                    elif self._espeak and cfg.get("espeak_voice"):
                        self.backend, self.voice_name = "espeak", f"espeak-ng {cfg['espeak_voice']}"
                        espeak_voice = cfg["espeak_voice"]
                    else:
                        self.backend, self.voice_name = "silent", ""
                    self.pending = False
                    if reply is not None:
                        reply.put(f"voice: {self.voice_name}" if self.speaks else "voice: none for this language")
                elif kind == "say":
                    if self._q.qsize():          # a newer message is waiting: skip stale prompts
                        continue
                    if self.backend == "piper":
                        import sounddevice as sd

                        out = self._engine.audio(msg[1])
                        if out is not None and not self._q.qsize():
                            sd.stop()
                            sd.play(out[0], out[1])
                    elif self.backend == "windows":
                        sapi.Speak(msg[1], SVSF_ASYNC | SVSF_PURGE)
                    elif self.backend == "macsay":
                        self._kill_espeak()
                        cmd = ["say", "-v", mac_voice] + (["-r", str(int(mac_rate))] if mac_rate else []) + [msg[1]]
                        self._proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                    elif self.backend == "espeak":
                        self._kill_espeak()
                        self._proc = subprocess.Popen(
                            [self._espeak, "-v", espeak_voice, "-s", "140", msg[1]],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                elif kind == "stop":
                    self._stop_all(sapi)
            except Exception:
                pass  # speech must never break the app

    def _stop_all(self, sapi) -> None:
        self._kill_espeak()
        if sapi is not None:
            try:
                sapi.Speak("", SVSF_ASYNC | SVSF_PURGE)
            except Exception:
                pass
        if self._piper:
            try:
                import sounddevice as sd

                sd.stop()
            except Exception:
                pass

    @staticmethod
    def _windows_voices(client) -> List[VoiceInfo]:
        out = []
        for cat_id in SAPI_CATEGORIES:
            try:
                cat = client.CreateObject("SAPI.SpObjectTokenCategory")
                cat.SetId(cat_id, False)
                tokens = cat.EnumerateTokens()
                for i in range(tokens.Count):
                    tok = tokens.Item(i)
                    langs = tuple(x.strip().lower() for x in (tok.GetAttribute("Language") or "").split(";") if x.strip())
                    out.append(VoiceInfo(tok.GetDescription(), langs, tok))
            except Exception:
                continue
        return out

    def _kill_espeak(self) -> None:
        if self._proc is not None and self._proc.poll() is None:
            self._proc.kill()
        self._proc = None


class SilentSpeaker:
    """Drop-in replacement that records prompts instead of speaking (tests)."""

    backend = "silent"
    voice_name = ""
    speaks = False
    pending = False

    def __init__(self) -> None:
        self.said: List[str] = []

    def preload(self, tts_cfgs, warm_texts=()) -> None:
        pass

    def set_language(self, tts_cfg: dict, timeout: float = 0, wait: bool = True) -> str:
        return "voice: none (silent)"

    def say(self, text: str) -> None:
        self.said.append(text)

    def stop(self) -> None:
        pass

    def close(self) -> None:
        pass

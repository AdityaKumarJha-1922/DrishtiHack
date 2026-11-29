"""Translations: one JSON file per language in app/lang/.

Adding a language = adding a file ``app/lang/<code>.json`` with the same keys
as ``en.json`` (missing keys fall back to English; ``tests/test_app.py``
lists them). File layout::

    {
      "code": "mr",                    # ISO 639-1 code
      "name": "मराठी",                  # shown on the language button, in its own script
      "order": 3,                      # position on the language screen
      "font": "Nirmala UI",            # a Windows font that has the script
      "font_macos": "Kohinoor Devanagari",  # optional: the font to use on macOS
      "tts": {"windows_languages": ["44e"],   # Windows voice language ids (hex LCID)
              "mac_locales": ["mr_IN"],       # macOS `say` voices, by locale
              "espeak_voice": "mr",           # espeak-ng voice, fallback
              "rate": -1},                    # SAPI rate -10..10
      "strings": {"key": "text with {placeholders}", ...}
    }
"""
from __future__ import annotations

import json
import re
import string
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional

LANG_DIR = Path(__file__).resolve().parent / "lang"
REFERENCE_CODE = "en"


@dataclass
class Language:
    code: str
    name: str
    font: str
    order: int = 99
    tts: dict = field(default_factory=dict)
    strings: Dict[str, str] = field(default_factory=dict)


def load_language(path: Path) -> Language:
    with open(path, encoding="utf-8") as fh:
        d = json.load(fh)
    font = d.get("font_macos") if sys.platform == "darwin" and d.get("font_macos") else d.get("font", "Segoe UI")
    return Language(code=d["code"], name=d["name"], font=font,
                    order=int(d.get("order", 99)), tts=d.get("tts", {}), strings=d.get("strings", {}))


def available_languages(lang_dir: Path = LANG_DIR) -> List[Language]:
    """All languages in ``lang_dir``, in display order."""
    langs = [load_language(p) for p in sorted(Path(lang_dir).glob("*.json"))]
    return sorted(langs, key=lambda l: (l.order, l.code))


def placeholders(text: str) -> set:
    return {name for _, name, _, _ in string.Formatter().parse(text) if name}


class Translator:
    """``t("key", cm=40)`` -> text in the current language (English fallback)."""

    def __init__(self, language: Language, fallback: Optional[Language] = None) -> None:
        self.language = language
        self.fallback = fallback

    def __call__(self, key: str, **kw) -> str:
        text = self.language.strings.get(key)
        if text is None and self.fallback is not None:
            text = self.fallback.strings.get(key)
        if text is None:
            return key
        return text.format(**kw) if kw else text

    @property
    def font(self) -> str:
        return self.language.font


def check_language(lang: Language, reference: Language) -> List[str]:
    """Problems with a translation: missing/extra keys, placeholder mismatches."""
    problems = []
    for key, ref in reference.strings.items():
        if key not in lang.strings:
            problems.append(f"{lang.code}: missing '{key}'")
        elif placeholders(lang.strings[key]) != placeholders(ref):
            problems.append(f"{lang.code}: '{key}' placeholders {sorted(placeholders(lang.strings[key]))} "
                            f"!= {sorted(placeholders(ref))}")
    for key in lang.strings:
        if key not in reference.strings:
            problems.append(f"{lang.code}: unknown key '{key}'")
    if not re.fullmatch(r"[a-z]{2,3}", lang.code):
        problems.append(f"{lang.code}: code must be an ISO 639 code")
    return problems

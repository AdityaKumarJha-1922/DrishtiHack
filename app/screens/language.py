"""Step 1: choose the language."""
from __future__ import annotations

import tkinter as tk

from app.i18n import Language, Translator
from app.icons import ICON
from app.ui.theme import BG, DARK, FG, YELLOW


def show_language(app) -> None:
    f = app.new_screen("language", 1)
    titles = "   ·   ".join(l.strings.get("lang_title", "") for l in app.languages)
    tk.Label(f, image=app.photo(ICON["language"], app.base * 4), bg=BG).pack(pady=(app.base, 0))
    row = tk.Frame(f, bg=BG)
    for lang in app.languages:
        tk.Label(row, text=lang.strings.get("lang_title", ""), font=(lang.font, -int(app.base * 1.2), "bold"),
                 fg=FG, bg=BG).pack(side="left", padx=app.base)
    row.pack(pady=app.base)
    buttons = tk.Frame(f, bg=BG)
    buttons.pack(pady=app.base)
    for lang in app.languages:
        b = tk.Button(buttons, text=lang.name, command=lambda l=lang: app.choose_language(l),
                      font=(lang.font, -int(app.base * 2.4), "bold"), bg=YELLOW, fg=DARK,
                      activebackground=FG, relief="flat", bd=0, takefocus=0, cursor="hand2",
                      padx=int(app.base * 2), pady=int(app.base * 0.8))
        b.pack(side="left", padx=app.base)
    app.actions()
    app.current_say = titles


def choose_language(app, lang: Language) -> None:
    app.lang = lang
    app.t = Translator(lang, app.english)
    app.speaker.set_language(lang.tts, wait=False)   # never freeze the screen on a voice switch
    app.voice_status = ""
    app.show_camera()

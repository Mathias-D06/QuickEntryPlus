"""Settings in %APPDATA%\\QuickEntryPlus\\settings.json, reloaded when the file is saved.

A missing file is created with the defaults. A file that isn't valid JSON is never overwritten:
the defaults are used and the caller is told, so a typo can't wipe the user's edits. A value of
the wrong type or out of range falls back to its default, with a warning.
"""

from __future__ import annotations

import copy
import json
import logging
import os
import re

from PySide6.QtCore import QFileSystemWatcher, QObject, QTimer, Signal

from .hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, parse
from .keyhook import ptt_vk
from .voice import MODELS

DIR = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "QuickEntryPlus")
PATH = os.path.join(DIR, "settings.json")
DEFAULTS = {
    "toolbar_position": "auto",  # auto (right of the pop-up, below it if no room) | right | below
    "popup_shortcut": "Ctrl+Alt+Space",  # Claude's quick entry shortcut, to reopen the pop-up
    "ask_hotkey": "Ctrl+Alt+Shift+Space",  # opens the answer card's own input bar
    "voice_autosend": False,  # send a dictated question as soon as it is transcribed
    "hotkeys": {"screenshot": "Alt+S", "window": "Alt+W", "voice": "Alt+M"},
    "voice_engine": "whisper",   # whisper (on this PC, offline) | windows (Win+H voice typing)
    "whisper_model": "base",     # tiny | base | small (more accurate, ~4x slower), or *.en
    "transcript_cleanup": True,  # drop filler sounds (um, uh, er) from Whisper transcripts
    "push_to_talk": False,       # hold the key to dictate a question to the answer card
    "push_to_talk_key": "CapsLock",  # Shift+Caps Lock still toggles Caps Lock
    "double_tap": True,          # double-tap the key below to open the answer card
    "double_tap_key": "Ctrl",    # Ctrl | Alt
    "recent_sessions": True,     # keep the last 10 answer-card conversations (sessions.json)
    "open_claude_hotkey": "Ctrl+Alt+Shift+C",  # focus Claude's main window; "" turns it off
    "ask_selection_hotkey": "Ctrl+Alt+Shift+Q",  # ask about the selection; "" turns it off
    "clipboard_chip": True,      # offer to attach something copied in the last 30 seconds
    "animations": True,          # also off when Windows' Animation effects setting is off
    "hydrogen_level": "medium",  # Gemini 4 Hydrogen's reasoning level: low | medium | high | xhigh
    "model_toggle_key": "Alt+G",  # in the bar: switch Claude / Gemini (like the logo); "" = off
    "local_engine": False,       # answer with a model on this PC through Ollama (free, offline)
    "ollama_model": "gemma3:4b",  # small, runs on a laptop CPU or GPU, reads screenshots
    "guest_mode": True,          # Duck.ai in the card when nothing else can answer here
    "guest_links": "panel",      # Duck.ai's links open in: panel | browser (your default one)
    "max_jobs": 3,               # background jobs (Ctrl+Enter) running at once; the rest queue
    "job_timeout_minutes": 15,   # a background job is stopped after this long
    "job_max_turns": 10,         # ... and Claude after this many turns (agy has no such limit)
    "job_web": True,             # background jobs may search and read the web (their only tools)
}
RANGES = {"max_jobs": (1, 5), "job_timeout_minutes": (1, 120), "job_max_turns": (1, 50)}
CHOICES = {"toolbar_position": ("auto", "right", "below"), "voice_engine": ("whisper", "windows"),
           "whisper_model": MODELS, "double_tap_key": ("Ctrl", "Alt"),
           "hydrogen_level": ("low", "medium", "high", "xhigh"),
           "guest_links": ("panel", "browser")}
# "" turns these off (model_toggle_key is only active in the Plus bar, never registered globally)
OPTIONAL_HOTKEYS = ("open_claude_hotkey", "ask_selection_hotkey", "model_toggle_key")
log = logging.getLogger(__name__)


def altgr_clash(combo: str) -> bool:
    """Ctrl+Alt+<letter or digit> without Shift is AltGr+key on many non-English layouts
    (Ctrl+Alt+Q types @ on a German keyboard), so registering it takes that character away."""
    mods, vk = parse(combo)
    return (mods & (MOD_CONTROL | MOD_ALT | MOD_SHIFT) == MOD_CONTROL | MOD_ALT
            and (ord("0") <= vk <= ord("9") or ord("A") <= vk <= ord("Z")))


class Notice(str):
    """A problem whose value was kept anyway (a warning, not a fallback to the default)."""


def validate(raw: dict) -> tuple[dict, list[str]]:
    """Merge raw over the defaults; returns (settings, problems). Unknown keys are ignored."""
    out, problems = copy.deepcopy(DEFAULTS), []
    for key, default in DEFAULTS.items():
        if key not in raw:
            continue
        value = raw[key]
        if key == "voice_engine" and value == "gemini":  # the old API engine: now local Whisper
            value = "whisper"
        if key == "hotkeys":
            if not isinstance(value, dict):
                problems.append("hotkeys must be an object")
                continue
            for action, combo in value.items():
                if action not in default:
                    problems.append(f"unknown hotkey action {action!r}")
                    continue
                if not isinstance(combo, str):
                    problems.append(f"hotkey {action} should be text like \"Alt+S\" or \"\"")
                    continue
                try:
                    if combo:  # "" turns that hotkey off
                        parse(combo)
                    out[key][action] = combo
                except ValueError as e:
                    problems.append(f"hotkey {action}: {e}")
        elif key in ("popup_shortcut", "ask_hotkey") + OPTIONAL_HOTKEYS:
            try:
                if not isinstance(value, str):
                    raise TypeError("should be text like \"Alt+S\" or \"\"")
                if value or key not in OPTIONAL_HOTKEYS:
                    parse(value)
                out[key] = value
                if value and key != "popup_shortcut" and altgr_clash(value):  # kept, but warned
                    problems.append(Notice(
                        f"{key}: {value.strip()} is AltGr+{value.strip()[-1]} on many "
                        "keyboard layouts and blocks typing that character; add Shift"))
            except (ValueError, AttributeError, TypeError) as e:
                problems.append(f"{key}: {e}")
        elif key == "push_to_talk_key":
            try:
                ptt_vk(value)
                out[key] = value
            except (ValueError, AttributeError) as e:
                problems.append(f"{key}: {e}")
        elif type(value) is not type(default) or (key in CHOICES and value not in CHOICES[key]):
            allowed = " | ".join(CHOICES[key]) if key in CHOICES else type(default).__name__
            problems.append(f"{key} should be {allowed}, not {value!r}")
        elif key in RANGES and not RANGES[key][0] <= value <= RANGES[key][1]:
            problems.append(f"{key} should be {RANGES[key][0]} to {RANGES[key][1]}, not {value}")
        elif isinstance(value, str) and not value.strip():
            problems.append(f"{key} is empty")
        elif key == "ollama_model" and (not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,127}",
                                                         value)
                                        or value.lower().endswith("cloud")):
            # never an option for `ollama run`, and never one of Ollama's hosted models
            problems.append(f"ollama_model should be a model on this PC, like gemma3:4b, "
                            f"not {value!r}")
        else:
            out[key] = value
    problems += duplicates(out)
    return out, problems


def duplicates(values: dict) -> list[str]:
    """Two settings on the same combo: only one can work (and popup_shortcut on one of this
    app's own hotkeys would open the Plus bar when the app means to reopen Claude's pop-up)."""
    named = [(k, values[k]) for k in ("popup_shortcut", "ask_hotkey") + OPTIONAL_HOTKEYS]
    named += [(f"hotkeys.{a}", c) for a, c in values["hotkeys"].items()]
    seen: dict[tuple[int, int], str] = {}
    found = []
    for key, combo in named:
        if not combo:
            continue
        try:
            combo_id = parse(combo)
        except ValueError:
            continue
        if combo_id in seen:
            found.append(Notice(f"{seen[combo_id]} and {key} are both {combo}; only one can "
                                "work, so give one a different combo"))
        else:
            seen[combo_id] = key
    return found


class Settings(QObject):
    """settings.values is the current dict; changed fires after a reload."""

    changed = Signal()
    problem = Signal(str)  # a message for the user

    def __init__(self, path: str = PATH):
        super().__init__()
        self.path = path
        self.values = copy.deepcopy(DEFAULTS)

    def start(self) -> None:
        """Load, then watch the file. Separate from __init__ so problem() has listeners."""
        self.load()
        self.watcher = QFileSystemWatcher([self.path], self)
        # editors save in several steps (and some replace the file): settle, then reload once
        self.debounce = QTimer(self, singleShot=True, interval=300)
        self.debounce.timeout.connect(self._reload)
        self.watcher.fileChanged.connect(lambda _: self.debounce.start())

    def __getitem__(self, key):
        return self.values[key]

    def load(self) -> None:
        if not os.path.exists(self.path):
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as f:
                json.dump(DEFAULTS, f, indent=2)
            log.info("created %s", self.path)
        try:
            with open(self.path, encoding="utf-8-sig") as f:
                raw = json.load(f)
            if not isinstance(raw, dict):
                raise ValueError("the file must contain a JSON object")
        except (OSError, ValueError) as e:
            log.warning("settings unreadable: %s", e)
            self.problem.emit(f"settings.json has an error ({e}). Using the defaults.")
            self.values = copy.deepcopy(DEFAULTS)
            return
        self.values, problems = validate(raw)
        for p in problems:
            log.warning("settings: %s", p)
        errors = [p for p in problems if not isinstance(p, Notice)]
        notices = [p for p in problems if isinstance(p, Notice)]
        if errors:
            self.problem.emit("settings.json: " + "; ".join(errors) + ". Using the default "
                              "for those.")
        if notices:
            self.problem.emit("settings.json: " + "; ".join(notices) + ".")

    def _reload(self) -> None:
        old = self.values
        self.load()  # (recreates a deleted file)
        if self.path not in self.watcher.files() and os.path.exists(self.path):
            self.watcher.addPath(self.path)  # re-watch a file the editor replaced
        if self.values != old:
            log.info("settings reloaded")
            self.changed.emit()

"""Quick Entry Plus: wires the pop-up watcher, the docked toolbar and the actions together."""

from __future__ import annotations

import ctypes
import json
import logging
import os
import shutil
import secrets
import subprocess
import sys
import threading
import time
from logging.handlers import RotatingFileHandler

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon, QImage
from PySide6.QtWidgets import QApplication, QMenu, QMessageBox

from . import __version__, askbar, sessions, uia, voice
from . import guest as guest_module
from . import jobs as jobs_module
from .jobs import JobManager
from . import toolbar as toolbar_module
from .askbar import AskWindow, Glyph
from .capture import frame_rect, screen_image, window_image
from .agy_cli import AgySession
from .engines import ANSWERING, Engines, choose, find_ollama, login_command, open_terminal
from .guest import GuestPanel, mic_blocked_by_windows
from .engines import NAMES as ENGINE_NAMES
from .ollama_cli import OllamaSession
from .claude_cli import ATTACHMENTS, ClaudeSession, discard_attachment
from .deliver import NEW_CHAT, VK_RETURN, Deliverer, put_on_clipboard, typing_time
from .hotkeys import Hotkeys, parse, when_released
from .keyhook import TAP_KEYS, KeyHook, SessionWatch, ptt_vk
from . import settings as settings_module
from .settings import Settings
from .tray import Tray, already_running
from .snip import Snipper
from .toolbar import MicIndicator, Toast, Toolbar
from .watcher import PopupWatcher, is_app_window
from .win import (VK_BACK, VK_CONTROL, VK_ESCAPE, VK_LWIN, clipboard_is_private, exe_name,
                  exe_path, find_windows, input_desktop_ok, is_elevated, is_main_window, is_popup,
                  monitor_right, normal_area, press, rect, restore_clipboard,
                  snapshot_clipboard, text_of, type_text, user32)

log = logging.getLogger("qeplus")


class App:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings()
        self.watcher = PopupWatcher()
        self.toolbar = Toolbar()
        self.toast = Toast()
        self.snipper = Snipper()
        self.deliverer = Deliverer()
        self.recorder = voice.Recorder()
        self.transcriber = voice.Transcriber()
        self.hotkeys = Hotkeys(int(self.toolbar.winId()), self.settings["hotkeys"])
        self.warned_conflicts: set[str] = set()
        # the answer card: our own input bar, opened by a hotkey that is always registered
        self.ask = AskWindow(self.settings["hotkeys"])
        self.claude = ClaudeSession()
        self.gemini = AgySession(lambda: self.settings["hydrogen_level"])
        self.local = OllamaSession(lambda: self.settings["ollama_model"])
        self.model = "claude"  # your choice: claude | gemini | local (main() restores the last)
        # which engines work here (checked off the Qt thread; main() starts the first check)
        self.engines = Engines(lambda: (self.settings["local_engine"],
                                        self.settings["ollama_model"]))
        # the question being answered, for one retry: (engine, question, spare copies of its
        # screenshots, retried)
        self.pending: tuple | None = None
        self.handoff = Deliverer()  # Claude Desktop hand-offs (the toolbar keeps its own)
        self.handoff_gen = 0  # cancel_handoff() bumps it: a waiting hand-off step then stops
        self.handoff_waiting: tuple | None = None  # (engine, question, images) at Send/Cancel
        self.handoff_note = ""
        self.notice_kind = ""  # the card's notice: "" | "setup" | "handoff" | "mic" | "clear"
        self.setup_first = False
        # Guest mode: Duck.ai's panel in the card (QtWebEngine starts only when it's shown)
        self.guest = GuestPanel(lambda: self.settings["guest_links"])
        self.ask.set_guest(self.guest)
        self.guest_seen = 0  # card turns Duck.ai has been given (by paste) as context
        # (text, question, images, in_turn, seen, (context, label)) until duck.ai loads
        self.guest_waiting: tuple | None = None
        self.mic_waiting = None  # Duck.ai's microphone request, while the notice asks you
        self.engines.status["duck"] = self.duck_status()
        # background jobs (Ctrl+Enter): they run while the card is closed, then notify
        self.jobs = JobManager(self.settings, self.job_blocked)
        self.jobs_timer = QTimer(interval=1000)  # the Jobs list's times and previews
        self.jobs_timer.timeout.connect(self.refresh_jobs)
        self.tray = None  # main() sets it: job notifications, and the count on its icon
        self.terminals: list[tuple[str, subprocess.Popen]] = []  # sign-in windows still open
        self.terminal_timer = QTimer(interval=1000)
        self.terminal_timer.timeout.connect(self.poll_terminals)
        # global hotkeys that are always on (except while paused)
        self.ask_key = Hotkeys(int(self.ask.winId()), self.global_bindings())
        self.target = "popup"  # where the next transcript goes: popup | ask | ptt
        self.capture_target = "popup"  # where the next screenshot goes: popup | ask (kept apart,
        # so a capture never re-routes a transcript, or the other way round)
        self.before_ask = 0    # the window you were in when you opened the bar
        clear_attachment_files()
        self.keyhook = KeyHook()  # push-to-talk and double-tap; installed only if one is on
        self.mic = MicIndicator()
        self.paused = False
        self.busy = False
        self.draft = ""        # pop-up text taken along with the current capture
        self.moved_draft = ""  # text that went to the main window: cleared from the pop-up later

        self.watcher.shown.connect(self.on_shown)
        self.watcher.moved.connect(lambda: self.dock() if self.toolbar.isVisible() else None)
        self.watcher.hidden.connect(self.on_hidden)
        self.toolbar.triggered.connect(self.on_button)
        self.snipper.captured.connect(self.on_captured)
        self.snipper.cancelled.connect(self.on_cancelled)
        self.deliverer.done.connect(self.on_delivered)
        self.recorder.limit_reached.connect(self.on_recording_limit)
        self.transcriber.finished.connect(self.on_transcript)
        self.transcriber.failed.connect(self.on_transcribe_failed)
        self.transcriber.notice.connect(self.toast.show_message)
        self.hotkeys.triggered.connect(self.on_hotkey)
        self.hotkeys.conflict.connect(self.on_hotkey_conflict)
        self.ask_key.triggered.connect(self.on_global_hotkey)
        self.ask_key.conflict.connect(self.on_hotkey_conflict)
        self.ask.submitted.connect(self.ask_submit)
        self.ask.background.connect(self.ask_background)
        self.ask.jobs_requested.connect(self.toggle_jobs)
        self.ask.jobs_list.action.connect(self.on_job_action)
        self.jobs.changed.connect(self.on_jobs_changed)
        self.jobs.finished.connect(self.on_job_finished)
        self.ask.attach.connect(self.ask_attach)
        self.ask.new_requested.connect(self.ask_new)
        self.ask.open_in_claude.connect(self.ask_open_in_claude)
        self.ask.closed.connect(self.close_ask)
        self.ask.copied.connect(self.copy_code)
        for name in ANSWERING:  # only the one in use ever runs
            session = getattr(self, name)
            session.text.connect(self.ask.add_text)
            session.finished.connect(self.ask.finish_turn)
            session.failed.connect(lambda message, n=name: self.on_engine_failed(n, message))
            # after the card has the full answer; a failed turn never overwrites a saved session
            session.finished.connect(lambda n=name: self.save_session(n))
            session.notice.connect(self.toast.show_message)
        self.ask.model_toggle.connect(self.toggle_model)
        self.ask.engine_setup.connect(self.show_engine_setup)
        self.engines.changed.connect(self.on_engines_changed)
        self.guest.closed.connect(self.close_guest)
        self.guest.loaded.connect(self.on_guest_loaded)
        self.guest.failed.connect(self.on_guest_failed)
        self.guest.icon_changed.connect(self.on_guest_icon)
        self.guest.mic_requested.connect(self.ask_mic)
        self.guest.message.connect(self.toast.show_message)
        self.handoff.done.connect(self.on_handoff_done)
        self.ask.recent_requested.connect(self.show_recent)
        self.ask.clipboard_accepted.connect(self.attach_clipboard)
        self.clip_changed = 0.0      # when someone else last copied something
        self.clip_offered = 0        # the clipboard sequence number the chip was offered for
        self.copying_selection = False
        self.transcribing = False    # one transcription at a time
        QGuiApplication.clipboard().dataChanged.connect(self.on_clipboard_changed)
        self.keyhook.ptt_down.connect(self.ptt_start)
        self.keyhook.ptt_up.connect(self.ptt_stop)
        self.keyhook.ptt_cancel.connect(self.ptt_cancel)
        # while push-to-talk records: watch for a secure desktop or an admin window in front
        self.ptt_watchdog = QTimer(interval=250)
        self.ptt_watchdog.timeout.connect(self.check_ptt)
        self.session_watch = SessionWatch(int(self.toolbar.winId()))
        self.session_watch.changed.connect(self.on_session_change)
        self.keyhook.double_tap.connect(lambda: None if self.paused else self.open_ask())
        # ask_key is enabled by apply_settings, once settings.json is read: registering the
        # defaults first could hold a combo that belongs to Claude (or to you) on this PC
        self.settings.changed.connect(self.apply_settings)
        self.settings.problem.connect(self.toast.show_message)

    def apply_settings(self) -> None:
        toolbar_module.user_animations = self.settings["animations"]
        if self.settings["voice_engine"] == "whisper" or self.settings["push_to_talk"]:
            self.transcriber.preload(self.settings["whisper_model"])  # first dictation is quick
        self.engines.check("local")  # local_engine or ollama_model may have changed
        self.engines.set_status("duck", *self.duck_status())
        if not self.settings["guest_mode"]:  # turned off: Duck.ai's panel and browser go
            self.drop_guest_waiting()
            if self.ask.guest_shown():
                self.close_guest()
            self.guest.unload()
        g = self.gemini  # a new hydrogen_level: restart an idle warm process with it
        if g.proc and not g.busy and g.started_level != self.settings["hydrogen_level"]:
            g.stop()
            if self.model == "gemini" and self.ask.isVisible():
                g.start()
        self.jobs.pump()  # a higher max_jobs starts queued jobs now
        self.warned_conflicts.clear()  # before re-registering: a real conflict is reported
        self.hotkeys.set_bindings(self.settings["hotkeys"])
        self.ask_key.set_bindings(self.global_bindings())
        if not self.paused:
            self.ask_key.enable()  # no-op once enabled
        self.configure_keyhook()
        self.ask.set_shortcuts(self.settings["hotkeys"], self.settings["model_toggle_key"])
        self.ask.set_guest_mode(self.engine() == "duck", self.settings["recent_sessions"])
        for name, combo in self.settings["hotkeys"].items():
            label = self.toolbar.buttons[name]
            label.shortcut = combo
            label.set_label(label.label)  # refresh the accessible name
        if self.toolbar.isVisible():
            self.dock()

    def set_paused(self, paused: bool) -> None:
        """Paused: no toolbar and no hotkeys; the pop-up itself is untouched."""
        self.paused = paused
        log.info("paused" if paused else "resumed")
        if paused:  # release everything: nothing recorded, typed, pasted or copied later
            self.cancel_voice()
            self.snipper.cancel()
            self.deliverer.cancel()
            self.busy, self.moved_draft = False, ""
            self.on_hidden()
            self.close_ask()
            self.ask_key.disable()
        else:
            self.ask_key.enable()
            if self.watcher.visible():
                self.on_shown()
        self.configure_keyhook()

    def dock(self, animate: bool = False) -> None:
        left, top, right, _ = rect(self.watcher.popup)
        self.toolbar.dock(left, top, right, user32.GetDpiForWindow(self.watcher.popup),
                          monitor_right(self.watcher.popup), animate,
                          self.settings["toolbar_position"])

    def on_shown(self) -> None:
        if self.busy or self.paused:
            return
        self.dock(animate=True)
        self.hotkeys.enable()
        log.info("pop-up shown over %s; toolbar at %s size %dx%d",
                 exe_name(self.watcher.before_popup) or "?", self.toolbar.target,
                 self.toolbar.width(), self.toolbar.height())
        if self.moved_draft:  # once the shortcut's keys are up: Ctrl+A mustn't become Ctrl+Alt+A
            QTimer.singleShot(200, lambda: when_released(self.clear_moved_draft))
        target = window_name(self.watcher.before_popup)
        self.toolbar.buttons["window"].set_label(f"Attach {target}")

    def on_hidden(self) -> None:
        self.hotkeys.disable()
        self.toolbar.hide()
        if self.recorder.recording and self.target == "popup":
            self.stop_recording()  # the user clicked away: keep what they said

    def clear_moved_draft(self) -> None:
        """The draft went to the main window with a screenshot: don't leave a copy in the pop-up."""
        moved, self.moved_draft = self.moved_draft, ""
        if self.paused or not moved:
            return
        try:
            current = " ".join(uia.focused_text().split())
        except Exception:
            return
        if self.watcher.focused() and current == moved:
            press(VK_CONTROL, ord("A"))
            press(VK_BACK)

    def on_button(self, name: str) -> None:
        voice_idle = self.voice_state() == "idle"
        if self.busy or (name != "voice" and not voice_idle):
            return
        if name == "screenshot":
            self.start_capture()
        elif name == "window":
            self.attach_window()
        elif name == "voice":
            self.toggle_voice()

    def on_hotkey(self, name: str) -> None:
        # it may have closed, or been paused, while Alt was still held
        if self.watcher.visible() and not self.paused:
            log.info("hotkey: %s", name)
            self.on_button(name)

    def on_hotkey_conflict(self, combo: str) -> None:
        if combo not in self.warned_conflicts:  # once per run, not on every pop-up
            self.warned_conflicts.add(combo)
            self.toast.show_message(f"{combo} is taken by another app, so it won't work here.")

    # --- voice ---------------------------------------------------------------------------

    def voice_state(self) -> str:
        return self.toolbar.buttons["voice"].state

    def set_voice_state(self, state: str) -> None:
        self.toolbar.set_state("voice", state)
        self.ask.buttons["voice"].set_state(state)

    def toggle_voice(self) -> None:
        state = self.voice_state()
        if state == "active":
            self.stop_recording()
        elif state == "idle":
            self.start_recording()

    def start_recording(self) -> None:
        if self.recorder.recording or self.transcribing:
            return
        if self.settings["voice_engine"] == "windows":
            self.with_popup(lambda: press(VK_LWIN, ord("H")), lambda: None)
            return
        try:
            self.recorder.start()
        except Exception as e:
            log.warning("microphone failed: %s", e)
            self.toast.show_message("Couldn't open the microphone. Check Windows privacy settings.")
            if self.target == "ask":
                self.target = "popup"  # nothing is coming for the bar
            return
        self.set_voice_state("active")

    def on_recording_limit(self) -> None:
        if self.target == "ptt":  # a key-up we never saw: don't upload minutes of audio
            self.keyhook.reset()
            self.cancel_voice()
            self.toast.show_message("Push-to-talk stopped after 5 minutes; that recording "
                                    "was discarded.")
        else:
            self.stop_recording()

    def cancel_voice(self) -> None:
        """Drop a recording without transcribing it (Esc while holding, pause, lock, cap)."""
        self.ptt_watchdog.stop()
        if self.recorder.recording:
            self.recorder.stop()
            log.info("recording discarded")
            if self.target in ("ptt", "ask"):
                self.target = "popup"
            self.set_voice_state("idle")
        self.mic.hide()

    def stop_recording(self) -> None:
        if not self.recorder.recording:
            return
        wav = self.recorder.stop()
        seconds = (len(wav) - 44) / (voice.RATE * 2)
        log.info("recorded %.1f s", seconds)
        if seconds < 0.3:
            self.set_voice_state("idle")
            if self.target == "ask":
                self.target = "popup"  # nothing is coming for the bar
            return
        self.set_voice_state("busy")
        self.transcribing = True
        self.transcriber.start(wav, self.settings["whisper_model"],
                               self.settings["transcript_cleanup"])

    def on_transcript(self, text: str) -> None:
        self.transcribing = False
        self.set_voice_state("idle")
        text = " ".join(text.split())  # the pop-up is single-line
        if self.paused:  # paused while Whisper worked: nothing is typed or sent anywhere
            self.target = "popup"
            self.mic.hide()
            if text:
                self.transcript_to_clipboard(text)  # but the words aren't lost
            return
        log.info("transcript: %d chars", len(text))
        ptt = self.target == "ptt"
        if ptt:
            self.target = "popup"
            self.mic.hide()  # also when nothing was heard: never leave "Transcribing…" up
        if not text:
            self.toast.show_message("Didn't catch any speech.")
            if self.target == "ask":
                self.target = "popup"
            return
        if ptt:  # push-to-talk: ask the answer card straight away
            pending = self.ask_has_draft()
            self.open_ask()
            self.ask.insert_text(text)
            self.send_dictated(pending)
            return
        if self.target == "ask":
            self.target = "popup"
            if self.ask.isVisible():
                pending = self.ask_has_draft()
                self.ask.insert_text(text)
                if self.settings["voice_autosend"]:
                    self.send_dictated(pending)
            else:  # the bar was closed meanwhile
                self.transcript_to_clipboard(text)
            return

        if self.paused or not self.watcher.focused():
            # you moved on while Whisper worked: don't reopen the pop-up and steal focus
            self.transcript_to_clipboard(text)
            return
        try:
            current = uia.focused_text()
        except Exception:
            current = ""
        if not self.watcher.focused():  # focus can move during that cross-process call
            self.transcript_to_clipboard(text)
            return
        type_text((" " if current and not current.endswith(" ") else "") + text)

    def ask_has_draft(self) -> bool:
        """Something the user started on: typing, attachments, a chip, or an answer coming."""
        return bool(self.ask.input.text().strip() or self.ask.attachments or self.ask.context
                    or self.ask.busy)

    def send_dictated(self, pending: bool) -> None:
        """Never send someone's draft along with dictation: add to it and let them send it."""
        if pending:
            self.toast.show_message("Added to your question: press Enter to send.")
        else:
            self.ask.input.returnPressed.emit()

    def transcript_to_clipboard(self, text: str) -> None:
        put_on_clipboard(text=text)
        self.toast.show_message("Transcript copied: paste it with Ctrl+V.")

    def on_transcribe_failed(self, error: str) -> None:
        self.transcribing = False
        self.set_voice_state("idle")
        if self.paused:
            self.target = "popup"
            self.mic.hide()
            return
        if self.target in ("ask", "ptt"):
            self.target = "popup"
            self.mic.hide()
            self.toast.show_message("Whisper couldn't transcribe that recording.")
            return
        if self.paused or not self.watcher.focused():
            # never switch the microphone on for someone who has moved on
            self.toast.show_message("Whisper couldn't transcribe that recording.")
            return
        self.voice_typing("Whisper couldn't transcribe that, so here's Windows voice typing: "
                          "please say it again.")

    def voice_typing(self, message: str) -> None:
        self.toast.show_message(message)
        self.with_popup(lambda: press(VK_LWIN, ord("H")), lambda: None)

    def with_popup(self, action, give_up, tries: int = 0) -> None:
        """Run action once the pop-up has focus, reopening it if needed; else give_up()."""
        if self.paused:  # paused while waiting: press nothing
            return
        if self.watcher.focused():
            action()
        elif tries >= 20:
            give_up()
        else:
            if tries == 0 and not self.watcher.visible():
                self.open_popup()
            QTimer.singleShot(100, lambda: self.with_popup(action, give_up, tries + 1))

    def open_popup(self) -> None:
        mods, vk = parse(self.settings["popup_shortcut"])
        ours = {parse(c) for c in self.global_bindings().values() if c}
        if (mods, vk) in ours:  # it would open the Plus bar, not Claude's pop-up
            log.warning("popup_shortcut is one of this app's own hotkeys: not sending it")
            return
        keys = [k for flag, k in ((0x2, 0x11), (0x1, 0x12), (0x4, 0x10), (0x8, VK_LWIN))
                if mods & flag]  # Ctrl, Alt, Shift, Win
        press(*keys, vk)

    # --- the answer card ------------------------------------------------------------

    def global_bindings(self) -> dict[str, str]:
        s = self.settings
        return {"ask": s["ask_hotkey"], "open_claude": s["open_claude_hotkey"],
                "ask_selection": s["ask_selection_hotkey"]}  # "" leaves one unregistered

    def on_global_hotkey(self, name: str) -> None:
        log.info("global hotkey: %s", name)
        {"ask": self.toggle_ask, "open_claude": self.focus_claude,
         "ask_selection": self.ask_about_selection}[name]()

    def focus_claude(self) -> None:
        """Bring Claude Desktop's main window to the front (not quick entry), restoring it if
        minimised; start Claude if it isn't running or its window is closed to the tray."""
        # top-level windows only (an owned dialog isn't the main window), the largest by its
        # normal size, so a minimised window still counts
        wins = [h for h in find_windows(is_main_window)
                if user32.IsWindowVisible(h) and not user32.GetWindow(h, 4)]  # GW_OWNER
        if wins:
            hwnd = max(wins, key=normal_area)
            if user32.IsIconic(hwnd):
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
            user32.SetForegroundWindow(hwnd)
            return
        try:  # launching it again makes the running app show its window, or starts it
            os.startfile(CLAUDE_APP)
            return
        except OSError as e:
            log.warning("couldn't start Claude from its Start menu entry: %s", e)
        # closed to the tray: run the same claude.exe again, which shows its window
        running = [exe_path(h) for h in find_windows(
            lambda h: exe_name(h) == "claude.exe"
            and text_of(h, user32.GetClassNameW) == "Chrome_WidgetWin_1")]
        path = next((p for p in running if p), "")
        try:
            if not path:
                raise OSError("Claude Desktop isn't running")
            subprocess.Popen([path], creationflags=subprocess.DETACHED_PROCESS)
        except OSError as e:
            log.warning("couldn't start Claude: %s", e)
            self.toast.show_message("Couldn't find Claude Desktop.")

    def configure_keyhook(self) -> None:
        """Install the keyboard hook only while push-to-talk or double-tap is on."""
        on = not self.paused
        ptt = (ptt_vk(self.settings["push_to_talk_key"])
               if on and self.settings["push_to_talk"] else None)
        tap = (TAP_KEYS[self.settings["double_tap_key"].lower()]
               if on and self.settings["double_tap"] else set())
        if self.target == "ptt" and self.recorder.recording and ptt != self.keyhook.logic.ptt:
            self.cancel_voice()  # its key-up would never be recognised now
        self.keyhook.configure(ptt, tap)
        if (tap and self.settings["double_tap_key"] == "Ctrl"
                and "find my mouse" not in self.warned_conflicts and find_my_mouse_on_ctrl()):
            self.warned_conflicts.add("find my mouse")
            self.toast.show_message('Double-tap Ctrl also triggers PowerToys Find My Mouse. Set '
                                    '"double_tap_key": "Alt", or change Find My Mouse\'s '
                                    "activation in PowerToys.")

    def ptt_start(self) -> None:
        if self.paused or self.recorder.recording or self.transcribing:
            return
        try:
            self.recorder.start()
        except Exception as e:
            log.warning("microphone failed: %s", e)
            self.toast.show_message("Couldn't open the microphone. Check Windows privacy settings.")
            return
        self.target = "ptt"
        self.mic.show_state("listening")
        self.ptt_watchdog.start()

    def ptt_stop(self) -> None:
        if self.target != "ptt" or not self.recorder.recording:
            return
        self.ptt_watchdog.stop()
        wav = self.recorder.stop()
        if (len(wav) - 44) / (voice.RATE * 2) < 0.3:  # a tap, not speech
            self.target = "popup"
            self.mic.hide()
            return
        self.mic.show_state("transcribing")
        self.transcribing = True
        self.transcriber.start(wav, self.settings["whisper_model"],
                               self.settings["transcript_cleanup"])

    def ptt_cancel(self) -> None:
        """Esc while holding the push-to-talk key."""
        if self.target == "ptt" and self.recorder.recording:
            self.cancel_voice()
            self.toast.show_message("Recording cancelled.")

    def check_ptt(self) -> None:
        """The lock screen, a UAC prompt or an admin window in front means the hook won't see
        the key go up (keys aren't updated for keys it swallowed, so polling the key itself
        can't tell): cancel rather than record on."""
        if self.target != "ptt" or not self.recorder.recording:
            self.ptt_watchdog.stop()
        elif not input_desktop_ok() or is_elevated(user32.GetForegroundWindow()):
            self.keyhook.reset()
            self.cancel_voice()
            self.toast.show_message("Push-to-talk cancelled: Windows switched to a secure "
                                    "screen or an admin window.")

    def on_session_change(self) -> None:
        """Lock, unlock, sleep or resume: start the hook afresh and drop any recording."""
        self.keyhook.reset()
        if self.recorder.recording:
            self.cancel_voice()

    def toggle_ask(self) -> None:
        if self.ask.isVisible() and self.ask.isActiveWindow():
            self.close_ask()
            return
        self.open_ask()

    def open_ask(self) -> None:
        if self.ask.isVisible() and self.ask.isActiveWindow():
            return
        fg = user32.GetForegroundWindow()
        if fg and is_popup(fg):  # from Claude's pop-up (it hides now): the window before it
            fg = self.watcher.before_popup
        if fg and is_app_window(fg) and not is_own_window(fg):
            self.before_ask = fg
        self.ask.buttons["window"].set_label(f"Attach {window_name(self.before_ask)}")
        self.ask.open()
        self.offer_clipboard()
        self.engines.check_missing()  # something missing at start-up may work by now
        if self.settings["guest_mode"] and not self.engines.available("duck"):
            self.engines.set_status("duck", True)  # it didn't load last time: try again now
        if self.ask.guest_shown():
            self.guest.ensure_view()  # (unloaded while closed: load it again)
        if self.ask.jobs_shown():
            self.refresh_jobs()  # (its clock stopped while the card was closed)
        self.update_badge()
        if self.engine() in ANSWERING:
            self.backend.start()  # warm: the first answer starts ~1-2 s after Enter
            self.backend.check_account()  # picks up a sign-in fixed (or changed) since start-up
        self.maybe_first_setup()

    def maybe_first_setup(self) -> None:
        """Once: no CLI is signed in on this PC (as soon as both checks are in)."""
        status = self.engines.status
        if (self.ask.isVisible() and not self.ask.busy and not self.notice_kind
                and "claude" in status and "gemini" in status
                and not self.engines.signed_in_cli() and not load_state().get("setup_seen")):
            self.show_engine_setup(first=True)

    # --- engines: which one answers ----------------------------------------------------

    def on_engines_changed(self) -> None:
        if self.engines.status.get("claude") == (True, "") and self.claude.problem:
            self.claude._set_problem("")  # signed in since: Claude answers (and the tray clears)
        self.update_badge()
        self.maybe_first_setup()

    def duck_status(self) -> tuple[bool, str]:
        if not self.settings["guest_mode"]:
            return False, "Guest mode is off"
        ok, why = self.engines.status.get("duck", (True, ""))
        return (ok, why) if why.startswith("Duck.ai couldn't load") else (True, "")

    def shown_model(self) -> str:
        """The logo: your pick, or Duck.ai's mark while it answers in Guest mode."""
        return "duck" if self.engine() == "duck" else self.model

    def why_not(self, engine: str) -> str:
        """Why an engine isn't the one answering, for the badge, toasts and the hand-off."""
        reason = self.engines.reason(engine)
        if reason:
            return reason
        if engine in self.engines.checking or engine not in self.engines.status:
            return f"{ENGINE_NAMES[engine]} is still being checked"
        return f"{ENGINE_NAMES[engine]} isn't available"

    def engine(self) -> str:
        """Your choice if it works here, else the next one that does (engines.choose)."""
        return choose(self.model, self.engines.status)

    @property
    def backend(self) -> ClaudeSession:
        """The session answering in the card: the engine in use, or your choice while the
        question goes to a hand-off (each keeps its own conversation)."""
        engine = self.engine()
        return getattr(self, engine if engine in ANSWERING else self.model)

    def cycle(self) -> list[str]:
        """What the logo switches between: the engines that answer in the card."""
        local = self.settings["local_engine"] and self.engines.available("local")
        return ["claude", "gemini"] + (["local"] if local else [])

    def next_model(self) -> str:
        models = self.cycle()
        return models[(models.index(self.model) + 1) % len(models)] if self.model in models \
            else models[0]

    def update_badge(self) -> None:
        """'Using Local' (and why) while a fallback answers for your choice. While an answer
        streams, the engine giving it, whatever a check finds meanwhile."""
        engine = self.pending[0] if self.pending and self.ask.busy else self.engine()
        guest = engine == "duck"
        shown = "duck" if guest else self.model  # (not shown_model(): a stream keeps its logo)
        if self.ask.model != shown:
            self.ask.set_model(shown)
        if engine == self.model:
            self.ask.set_badge("")
        elif guest:
            self.ask.set_badge("Guest · Duck.ai", self.why_not(self.model))
        else:
            self.ask.set_badge(f"Using {ENGINE_NAMES[engine]}", self.why_not(self.model))
        self.ask.set_guest_mode(guest, self.settings["recent_sessions"])
        self.ask.set_next_model(self.next_model())
        if self.notice_kind == "setup" and not self.ask.notice.isHidden():
            self.show_engine_setup(self.setup_first)  # it shows each engine's status

    def toggle_model(self) -> None:
        """The logo (or its shortcut): the next model that answers in the card. Each keeps its
        own session; mid-conversation, the next question takes the visible conversation
        along, so the other model doesn't start cold."""
        if self.ask.busy:
            self.toast.show_message("Wait for the answer (or press Esc) before switching.")
            return
        self.set_model(self.next_model())

    def set_model(self, model: str, animate: bool = True, restoring: bool = False) -> None:
        """restoring: start-up, before the checks are in; Local is kept if it's turned on (the
        badge shows the fallback until its check says it works)."""
        if model not in ANSWERING or model == self.model:
            self.ask.set_model(self.shown_model(), animate=False)
            return
        if (model == "local" and model not in self.cycle()
                and not (restoring and self.settings["local_engine"])):
            self.toast.show_message(f"{self.why_not('local')}.")
            return
        self.backend.stop()
        self.model = model
        self.ask.set_model(self.shown_model(), animate)
        save_state({"model": model})
        session = self.backend
        # only if there are turns it hasn't answered: switching straight back resends nothing
        if len(self.ask.turns) > session.seen:
            session.hand_over(self.ask.transcript())
        if self.ask.isVisible() and self.engine() in ANSWERING:
            session.check_account()
            if session.problem:  # (Claude) a sign-in problem: a message, not a turn
                self.toast.show_message(session.problem)
            else:
                session.start()
        self.update_badge()
        if self.engine() == "duck" and not restoring:
            self.toast.show_message(f"{self.why_not(model)} · Duck.ai keeps answering")
        log.info("answer card model: %s (answering: %s)", model, self.engine())

    def close_ask(self) -> None:
        """Esc: hide everything and end the process; the conversation resumes next time."""
        self.cancel_handoff()
        for session in (self.claude, self.gemini, self.local):
            session.stop()
        self.ask.tip.hide()
        self.hide_notice()  # a hand-off waiting for Send isn't sent
        self.drop_guest_waiting()  # nor one waiting for duck.ai to load
        if self.recorder.recording and self.target == "ask":
            self.cancel_voice()  # the bar's dictation: never a microphone left open unseen
        self.guest.hide_hint()
        self.guest.start_unload()  # instant to reopen for 10 minutes, then Chromium's memory goes
        self.ask.dismiss()
        if self.ask.busy:
            self.ask.show_error("Stopped.")
        self.drop_pending()

    def hide_notice(self) -> None:
        kind, self.notice_kind = self.notice_kind, ""
        if kind == "handoff" and self.handoff_waiting:
            self.answer_handoff(False, *self.handoff_waiting)
        if kind == "mic":
            self.answer_mic(False, remember=False)  # not answered: it asks again next time
        self.ask.hide_notice()

    def drop_pending(self) -> None:
        """The question is answered (or given up): its spare screenshots aren't needed."""
        if self.pending and not self.pending[3]:  # after a retry, the next engine has them
            for path in self.pending[2]:
                discard_attachment(path)
        self.pending = None

    def ask_submit(self, text: str) -> None:
        images = list(self.ask.attachments)
        context, label = self.ask.context, self.ask.context_label
        self.ask.clear_attachments(delete=False)  # the session (or hand-off) deletes them
        self.ask.clear_context()
        self.ask.hide_clipboard_offer()
        self.hide_notice()
        message = f"{text}\n\n{label}:\n\"\"\"\n{context}\n\"\"\"" if context else text
        engine = self.engine()
        if engine == "duck":  # Guest mode: by paste, never a turn of ours
            self.guest_ask(text, message, images, context=(context, label))
            return
        if self.ask.guest_shown():  # an engine answers in the card again: Duck.ai makes way
            self.close_guest()
        if engine in ANSWERING:
            session = getattr(self, engine)
            if len(self.ask.turns) > session.seen:  # a fallback taking over mid-conversation
                session.hand_over(self.ask.transcript())
            session.fallback = self.ask.transcript()  # if --resume finds nothing
        self.ask.begin_turn(text, len(images), label.lower() if context else "")
        # for one retry (on_engine_failed): the engine deletes the screenshots it was given
        self.pending = (engine, message, spare_copies(images) if engine in ANSWERING else [],
                        False)
        if engine in ANSWERING:
            session.ask(message, images)
        else:
            self.confirm_handoff(engine, message, images)

    def on_engine_failed(self, engine: str, message: str) -> None:
        """An engine said it isn't signed in or installed: mark it, and ask the same question
        once more with the next engine. Any other error is just an error in the card."""
        low = message.lower()
        lost = any(s in low for s in ("isn't signed in", "isn't installed", "not logged in",
                                      "not signed in", "not your claude account"))
        reason = ("isn't installed" if "installed" in low
                  else "isn't signed in to your Claude account" if "not your claude" in low
                  else "isn't signed in")
        if lost:  # whether or not it's retried: the badge and the next question know
            self.engines.mark(engine, f"{ENGINE_NAMES[engine]} {reason}")
        if not self.ask.busy and self.pending is None:  # warming up, nothing asked: no error turn
            if not lost:
                self.toast.show_message(message)
            return
        if not (lost and self.pending and self.pending[0] == engine and not self.pending[3]):
            self.drop_pending()
            self.ask.show_error(message)
            return
        _, question, spare, _ = self.pending
        nxt = self.engine()
        self.pending = (nxt, question, spare, True)
        self.toast.show_message(f"{ENGINE_NAMES[engine]} {reason} · using {ENGINE_NAMES[nxt]}")
        self.update_badge()
        if nxt in ANSWERING:
            session = getattr(self, nxt)
            session.hand_over(self.ask.transcript(skip_last=True))
            session.ask(question, spare)
        else:
            self.confirm_handoff(nxt, question, spare)

    def save_session(self, engine: str | None = None) -> None:
        """After an answer: that engine has now seen the whole conversation, which is saved."""
        engine = engine if engine in ANSWERING else self.engine()
        session = getattr(self, engine)
        session.seen = len(self.ask.turns)
        self.drop_pending()
        if self.settings["recent_sessions"] and session.session_id:
            try:
                sessions.save(session.session_id, self.ask.turns, backend=engine)
            except OSError as e:
                log.warning("couldn't save the session: %s", e)

    # --- background jobs: Ctrl+Enter, the chip, the Jobs list, notifications ------------------

    def job_blocked(self, engine: str) -> str:
        """Why that engine can't run a job here now ('' if it can): asked when you press
        Ctrl+Enter, and again before each job starts (a retry, a job leaving the queue)."""
        if engine == "claude" and self.claude.problem:  # e.g. a sign-in that bills as API use
            return self.claude.problem
        return "" if self.engines.available(engine) else f"{self.why_not(engine)}."

    def job_engine(self) -> str | None:
        """Claude or Gemini runs a job: the one answering in the card if it's one of them,
        else your pick, else whichever works here. None: neither does (Guest mode)."""
        for engine in (self.engine(), self.model) + jobs_module.ENGINES:
            if engine in jobs_module.ENGINES and not self.job_blocked(engine):
                return engine
        return None

    def ask_background(self, text: str) -> None:
        """Ctrl+Enter: the question (with its screenshots and selected text, and the
        conversation so far) becomes a background job, and the card closes."""
        engine = self.job_engine()
        if engine is None:
            self.ask.input.setText(text)  # nothing lost
            self.toast.show_message(
                "Guest mode can't run background jobs: sign in to Claude or Gemini for those."
                if self.engine() == "duck" else
                "Background jobs need Claude or Gemini signed in here.")
            return
        if jobs_module.find_cli(engine) is None:  # before anything leaves the bar
            self.ask.input.setText(text)
            self.toast.show_message(f"{ENGINE_NAMES[engine]}'s CLI isn't installed on this PC.")
            return
        images = list(self.ask.attachments)
        context, label = self.ask.context, self.ask.context_label
        self.ask.clear_attachments(delete=False)  # the job keeps them
        self.ask.clear_context()
        self.ask.hide_clipboard_offer()
        message = f"{text}\n\n{label}:\n\"\"\"\n{context}\n\"\"\"" if context else text
        earlier = self.ask.transcript()
        if earlier:  # asked mid-conversation: it knows what "this" is
            # shortcut: the last 4,000 characters only, like a hand-off
            message = (f"Our conversation so far, for context:\n\n{earlier[-4000:]}\n\n"
                       f"My question now:\n{message}")
        job = self.jobs.submit(engine, message, images, text)
        self.close_ask()
        if job["status"] != "failed":  # (if it couldn't start, its notification says so)
            queued = " (queued: others are running)" if job["status"] == "queued" else ""
            self.toast.show_message(f"Running in the background on {ENGINE_NAMES[engine]}"
                                    f"{queued}. You'll get a notification.")

    def on_jobs_changed(self) -> None:
        running, queued = self.jobs.count("running"), self.jobs.count("queued")
        chip = " · ".join(filter(None, (f"{running} running" if running else "",
                                        f"{queued} queued" if queued else "")))
        self.ask.set_jobs_chip(chip)
        if self.tray is not None:
            self.tray.set_jobs(running + queued)
        self.refresh_jobs()

    def toggle_jobs(self) -> None:
        if self.ask.jobs_shown():
            self.ask.hide_jobs()
        else:
            self.show_jobs()

    def show_jobs(self) -> None:
        """The Jobs list in the card (from the chip, the tray or a notification)."""
        if not self.ask.isVisible():
            self.open_ask()
        self.ask.jobs_list.show()  # (so refresh_jobs fills it before it's sized)
        self.refresh_jobs()
        self.ask.show_jobs()

    def refresh_jobs(self) -> None:
        """Each job's status and time, and a line of what it's doing or how it ended."""
        if not (self.ask.isVisible() and self.ask.jobs_shown()):
            self.jobs_timer.stop()
            return
        self.jobs_timer.start()  # (no-op while running)
        rows, now = [], time.time()
        for job in self.jobs.jobs[:5]:  # (fits a small screen; older ones are in Recent)
            status = job["status"]
            took = clock((job["ended"] or now) - job["started"]) if job["started"] else ""
            state = {"queued": "Queued", "running": f"Running · {took}", "done": f"Done · {took}",
                     "failed": f"Failed · {took}" if took else "Failed",
                     "cancelled": "Cancelled", "interrupted": "Interrupted"}[status]
            result = jobs_module.read(job) if status != "queued" else {"text": "", "activity": ""}
            lines = [s for s in result["text"].splitlines() if s.strip()]
            if status == "running":
                line = result["activity"] if result["activity"] != "Writing…" or not lines \
                    else lines[-1]
                line = line or "Starting…"
            elif status == "done":
                line = lines[0] if lines else "(no answer text)"
            else:
                line = job["error"] or ("Waiting for a free slot (max_jobs)."
                                        if status == "queued" else "")
            if status in jobs_module.ACTIVE:
                buttons = ["Cancel"]
            else:
                buttons = (["Open"] if job["session"] or lines else []) + ["Retry"]
            name = ENGINE_NAMES[job["engine"]]
            rows.append((job["id"], f"{name}: {job['title']}", state, line, buttons))
        self.ask.set_jobs(rows)

    def on_job_action(self, action: str, job_id: str) -> None:
        if action == "cancel":
            self.jobs.cancel(job_id)
        elif action == "retry":
            if self.jobs.retry(job_id) is None:
                self.toast.show_message("Its screenshot is gone, so it can't run the same way "
                                        "again. Ask it again from the bar.")
        elif action == "open":
            self.open_job(job_id)

    def open_job(self, job_id: str) -> None:
        """A finished job in the card (its notification, or Open): the answer, continued in the
        same session by its model. Anything else ("" or still running): the Jobs list."""
        job = self.jobs.get(job_id) if job_id else None
        if job is None or job["status"] in jobs_module.ACTIVE:
            self.show_jobs()
            return
        if not self.ask.isVisible():
            self.open_ask()
        if self.ask.busy:
            self.toast.show_message("Wait for the answer (or press Esc) first.")
            return
        result = jobs_module.read(job)
        turn = [job["title"], result["text"], "" if job["status"] == "done" else job["error"]]
        self.ask.hide_jobs()
        if job["session"]:
            self.resume_session({"id": job["session"], "backend": job["engine"], "turns": [turn]})
            return
        # it never got as far as a session: its text, in a new conversation with its model
        if self.ask.guest_shown():
            self.close_guest()
        if self.model != job["engine"]:
            self.set_model(job["engine"], animate=False)
        self.ask_new()
        self.ask.load_conversation([turn])

    def on_job_finished(self, job: dict) -> None:
        """Done or failed by itself: a notification (click: the answer in the card); a
        finished one is in Recent too, ready to continue."""
        name = ENGINE_NAMES[job["engine"]]
        words = " ".join(job["title"].split()[:12])
        if job["status"] == "done":
            title = f"{name} finished"
            if self.settings["recent_sessions"] and job["session"]:
                try:
                    sessions.save(job["session"],
                                  [[job["title"], jobs_module.read(job)["text"], ""]],
                                  backend=job["engine"])
                except OSError as e:
                    log.warning("couldn't save the job to Recent: %s", e)
        else:
            title = f"{name} couldn't finish"
        if self.tray is not None:
            self.tray.notify(title, words, job["id"])
        else:
            self.toast.show_message(f"{title}: {words}")

    def report_interrupted(self) -> None:
        """At start-up: jobs that were running when the app went away without a Quit."""
        n = len(self.jobs.interrupted)
        if n and self.tray is not None:
            self.tray.notify("Background jobs interrupted",
                             f"{n} job{'s' if n > 1 else ''} stopped when Quick Entry Plus "
                             "closed. Click to retry, or open what they wrote.", "")

    def confirm_quit(self) -> bool:
        """Quit with jobs still running: ask first (they're stopped and marked Interrupted)."""
        n = self.jobs.active()
        if not n:
            return True
        return QMessageBox.question(
            None, "Quick Entry Plus",
            f"{n} background job{'s are' if n > 1 else ' is'} still running. Quit anyway?\n\n"
            "They'll be stopped and marked Interrupted; you can retry them next time.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes

    # --- hand-offs: the question goes to Claude Desktop or the browser ----------------------

    def confirm_handoff(self, engine: str, message: str, images: list[str]) -> None:
        """Leaving the card is never a surprise: one click first (unless you ticked
        "Don't ask again"). Mid-conversation, the conversation so far goes along."""
        if engine == "duck":  # the retry landed on Guest mode: paste (the turn says so once
            self.guest_ask("", message, images, in_turn=True)  # duck.ai is there)
            return
        message = self.with_context(message)
        if load_state().get("handoff_ok"):
            self.do_handoff(engine, message, images)
            return
        where = "Claude Desktop" if engine == "desktop" else \
            "Gemini in your browser" if self.model == "gemini" else "claude.ai in your browser"
        self.handoff_waiting, self.notice_kind = (engine, message, images), "handoff"
        self.ask.show_notice(
            f"{self.why_not(self.model)} here. Send this question to {where} instead?",
            [("Send", lambda: self.answer_handoff(True, engine, message, images)),
             ("Cancel", lambda: self.answer_handoff(False, engine, message, images))],
            tick="Don't ask again")

    def with_context(self, message: str) -> str:
        earlier = self.ask.transcript(skip_last=True)
        if not earlier:
            return message
        # shortcut: only the last 4,000 characters go along; a long conversation loses its start
        return (f"Our conversation so far, for context:\n\n{earlier[-4000:]}\n\n"
                f"My question now:\n{message}")

    def answer_handoff(self, send: bool, engine: str, message: str, images: list[str]) -> None:
        if send and self.ask.notice_ticked():
            save_state({"handoff_ok": True})
        self.handoff_waiting, self.notice_kind = None, ""
        self.ask.hide_notice()
        if send:
            self.do_handoff(engine, message, images)
            return
        for path in images:
            discard_attachment(path)
        self.drop_pending()
        self.ask.add_text("*Not sent.*")
        self.ask.finish_turn()

    def cancel_handoff(self) -> None:
        """Esc, Pause, New or Quit: nothing more is typed, pasted, sent or opened."""
        self.handoff_gen += 1
        self.handoff.cancel()

    def do_handoff(self, engine: str, message: str, images: list[str], waited: bool = False,
                   gen: int | None = None):
        """Claude Desktop: its pop-up (text) or a new chat (with a screenshot), then Enter; the
        card says so once it's sent (on_handoff_done). The browser: the question (and first
        screenshot) on the clipboard, the site opened."""
        gen = self.handoff_gen if gen is None else gen
        if gen != self.handoff_gen or self.paused:  # cancelled while Claude was starting
            for path in images:
                discard_attachment(path)
            return
        if engine == "desktop" and not claude_window():
            if waited or not start_claude():  # not up in time, or can't start: the browser
                self.do_handoff("browser", message, images, gen=gen)
                return
            self.wait_for_claude(lambda ok: self.do_handoff(
                "desktop" if ok else "browser", message, images, waited=True, gen=gen), gen)
            return
        first = QImage(images[0]) if images else None
        if first is not None and first.isNull():
            first = None
        saved = save_extra_images(images[1:])  # the clipboard (or a chat) takes one
        for path in images:
            discard_attachment(path)
        more = (f" {len(saved)} more screenshot{'s' if len(saved) > 1 else ''} saved to "
                f"{os.path.dirname(saved[0])}.") if saved else ""
        if engine == "desktop":
            self.handoff_note = "Sent to Claude Desktop: the answer appears in the Claude " \
                                "window." + more
            if first is None:
                self.with_popup(lambda: self.type_in_popup(message, gen),
                                lambda: self.handoff.start(None, message, send=True)
                                if gen == self.handoff_gen else None)
            else:
                self.handoff.start(first, message, send=True)
            return
        site = "Gemini" if self.model == "gemini" else "claude.ai"
        put_on_clipboard(image=first, text=message)
        QDesktopServices.openUrl(QUrl("https://gemini.google.com/app" if self.model == "gemini"
                                      else "https://claude.ai/new"))
        toast = "Copied — paste with Ctrl+V"
        if first is not None:
            toast += " (Ctrl+V pastes the screenshot; the question is in the card)"
        self.toast.show_message(toast + ("." + more if more else ""))
        # with a screenshot, the question stays in the card for you to copy
        self.finish_handoff(f"Copied for {site}: paste it with Ctrl+V.{more}",
                            close=first is None)

    def type_in_popup(self, message: str, gen: int) -> None:
        """Claude's pop-up has focus: type the question, then Enter once it has landed. Your
        own unsent draft in the pop-up is never sent along: then a new chat instead."""
        if gen != self.handoff_gen or self.paused:
            return
        try:
            draft = uia.focused_text()
        except Exception as e:  # UIA calls cross into Claude's process and can fail
            log.debug("couldn't read the pop-up: %s", e)
            draft = "?"
        if draft.strip():
            self.handoff.start(None, message, send=True)
            return
        if not self.watcher.focused():  # (UIA can take a second: focus may have moved)
            self.on_handoff_done(False, "Focus left Claude's pop-up before typing.")
            return
        text = " ".join(message.split())  # the pop-up is one line
        type_text(text)
        QTimer.singleShot(typing_time(text), lambda: self.popup_enter(gen))

    def popup_enter(self, gen: int) -> None:
        if gen != self.handoff_gen or self.paused:
            return
        if not self.watcher.focused():  # never Enter anywhere but Claude's pop-up
            self.on_handoff_done(False, "Focus left Claude's pop-up before sending.")
            return
        press(VK_RETURN)
        log.info("sent the question to Claude's pop-up")
        self.on_handoff_done(True, "")

    def wait_for_claude(self, then, gen: int, tries: int = 0) -> None:
        """Up to ~10 s for Claude Desktop's window after starting it."""
        if gen != self.handoff_gen or self.paused:
            then(False)  # do_handoff sees the cancel and stops
        elif claude_window():
            then(True)
        elif tries >= 33:
            then(False)
        else:
            QTimer.singleShot(300, lambda: self.wait_for_claude(then, gen, tries + 1))

    def on_handoff_done(self, ok: bool, message: str) -> None:
        if ok:
            self.finish_handoff(self.handoff_note)
            return
        self.drop_pending()
        self.ask.show_error(message + " Your question is still in the card.")

    def finish_handoff(self, note: str, close: bool = True) -> None:
        self.drop_pending()
        self.ask.add_text(f"*{note}*")
        self.ask.finish_turn()
        if close:  # out of the way of Claude or the browser
            gen = self.handoff_gen
            QTimer.singleShot(300, lambda: self.close_ask() if gen == self.handoff_gen else None)

    # --- engine setup ---------------------------------------------------------------------

    # --- Guest mode: Duck.ai, by paste -------------------------------------------------------

    def guest_ask(self, text: str, message: str, images: list[str],
                  in_turn: bool = False, context: tuple[str, str] = ("", "")) -> None:
        """The question (and its first screenshot) on the clipboard, Duck.ai shown and focused,
        and a hint: you paste and send it yourself. Nothing is typed, clicked or read there.
        in_turn: a retry after an engine failed, so the card's last turn is this question (it
        says where the question went once duck.ai is there). context: the bar's (text, label),
        given back to the bar if duck.ai doesn't load and another engine answers instead."""
        self.drop_guest_waiting()  # (a question still waiting for duck.ai is replaced)
        original = message
        earlier = self.ask.transcript(skip_last=in_turn)
        seen = len(self.ask.turns) - (1 if in_turn else 0)
        if earlier and seen > self.guest_seen:  # answers Duck.ai hasn't seen
            message = (f"Our conversation so far, for context:\n\n{earlier[-4000:]}\n\n"
                       f"My question now:\n{message}")
        first = QImage(images[0]) if images else None
        if first is not None and first.isNull():
            first = None
        put_on_clipboard(image=first, text=message)
        ready = self.guest.ready  # (before showing it: a failed load can be reported at once)
        # until duck.ai is there; if it doesn't load, the question goes on to the next hand-off
        self.guest_waiting = (text, original, images, in_turn, seen, context)
        self.show_guest()
        if ready:
            self.guest_delivered()
        log.info("Guest mode: question copied for Duck.ai")

    def guest_delivered(self) -> None:
        """duck.ai is there for the question: its screenshot is on the clipboard and any
        others go to Pictures, so the files go; a retried turn says where it went."""
        waiting, self.guest_waiting = self.guest_waiting, None
        if not waiting:
            return
        images, in_turn = waiting[2], waiting[3]
        self.guest_seen = waiting[4]  # (only now: a question that never got there gave nothing)
        saved = save_extra_images(images[1:])
        for path in images:
            discard_attachment(path)
        if saved:
            self.toast.show_message(f"{len(saved)} more screenshot{'s' if len(saved) > 1 else ''}"
                                    f" saved to {os.path.dirname(saved[0])}")
        if in_turn:
            self.finish_handoff("Copied for Duck.ai: paste it with Ctrl+V, Enter.", close=False)

    def drop_guest_waiting(self) -> None:
        """Esc, New, Pause, a new question: the one waiting for duck.ai is dropped (it never
        goes on to a hand-off later), and its screenshots deleted."""
        waiting, self.guest_waiting = self.guest_waiting, None
        for path in waiting[2] if waiting else []:
            discard_attachment(path)

    def show_guest(self, prompt: bool = True) -> None:
        self.guest.ensure_view()
        if not load_state().get("guest_noticed"):
            self.guest.show_note()
            save_state({"guest_noticed": True})
        self.ask.show_guest()
        if prompt:
            self.guest.prompt_paste()

    def close_guest(self) -> None:
        """The panel's ✕ (or an engine answering again): the bar stays; the page unloads in
        10 minutes."""
        if self.notice_kind == "mic":
            self.hide_notice()  # not answered: asked again next time
        waiting = self.guest_waiting
        self.drop_guest_waiting()
        if waiting and waiting[3] and self.ask.busy:  # a retried turn was waiting: it ends
            self.ask.show_error("Stopped.")
            self.drop_pending()
        self.guest.hide_hint()
        self.ask.hide_guest()
        self.guest.start_unload()
        self.ask.input.setFocus()

    def on_guest_loaded(self) -> None:
        if self.settings["guest_mode"]:
            self.engines.set_status("duck", True)  # (after Retry: used again)
        self.guest_delivered()

    def on_guest_failed(self, why: str) -> None:
        """duck.ai won't load: skipped until Retry works (or the bar opens again); a question
        waiting for it goes on to Claude Desktop or the browser, in the card."""
        log.warning("Duck.ai didn't load: %s", why)
        self.engines.set_status("duck", False, "Duck.ai couldn't load (offline or blocked)")
        waiting, self.guest_waiting = self.guest_waiting, None
        if not waiting:
            return
        text, message, images, in_turn, _, context = waiting
        self.guest.hide_hint()
        self.ask.hide_guest()  # the card shows the question and the hand-off now
        self.guest.start_unload()
        nxt = self.engine()
        if nxt in ANSWERING:  # something started working meanwhile: ask it, not a hand-off
            if in_turn:
                for path in images:
                    discard_attachment(path)
                self.drop_pending()
                self.ask.show_error(f"Duck.ai couldn't load. {ENGINE_NAMES[nxt]} works now: "
                                    "ask again.")
            else:
                if not self.ask.input.text():
                    self.ask.input.setText(text)  # back in the bar: press Enter for it
                for path in images:  # with its screenshots and context, not without them
                    self.ask.add_attachment(path)
                if context[0] and not self.ask.context:
                    self.ask.set_context(*context)
                self.toast.show_message(f"Duck.ai couldn't load. {ENGINE_NAMES[nxt]} works now:"
                                        " press Enter to ask it.")
            return
        self.toast.show_message("Duck.ai couldn't load (offline or blocked).")
        if not in_turn:
            self.ask.begin_turn(text or message.splitlines()[0], len(images))
        self.pending = (nxt, message, [], True)
        self.confirm_handoff(nxt, message, images)

    def on_guest_icon(self, icon) -> None:
        askbar.duck_icon[0] = icon
        self.ask.logo.update()

    def ask_mic(self, permission) -> None:
        """Duck.ai's voice chat wants the microphone: you decide, once (it's remembered)."""
        if self.notice_kind:
            self.hide_notice()
        self.mic_waiting = permission
        text = "Duck.ai wants to use your microphone for voice chat."
        if mic_blocked_by_windows():
            text += (" Windows is blocking it right now: turn on Settings › Privacy & security "
                     "› Microphone › Let desktop apps access your microphone.")
        self.notice_kind = "mic"
        self.ask.show_notice(text, [("Allow", lambda: self.answer_mic(True)),
                                    ("Don't allow", lambda: self.answer_mic(False))])

    def answer_mic(self, allow: bool, remember: bool = True) -> None:
        """remember=False: the notice went unanswered (Esc, ✕, another notice): refused this
        time, and asked again next time."""
        permission, self.mic_waiting = self.mic_waiting, None
        if self.notice_kind == "mic":
            self.notice_kind = ""
            self.ask.hide_notice()
        if permission is None or not permission.isValid():
            return
        if allow:
            permission.grant()
        else:
            permission.deny()
            if not remember:
                permission.reset()  # (deny alone would be stored as your answer)
        log.info("Guest mode: microphone %s", "allowed" if allow else
                 "not allowed" if remember else "not answered")

    def confirm_clear_guest(self) -> None:
        """Tray: Clear Guest data, after asking (it can't be undone)."""
        if self.notice_kind:
            self.hide_notice()
        if not self.ask.isVisible():
            self.ask.open()
        self.notice_kind = "clear"
        self.ask.show_notice(
            "Delete Duck.ai's cookies, history, settings and permissions? This can't be undone.",
            [("Delete", self.clear_guest), ("Cancel", self.hide_notice)])

    def clear_guest(self) -> None:
        self.notice_kind = ""
        self.ask.hide_notice()
        self.drop_guest_waiting()
        self.guest.hide_hint()
        self.ask.hide_guest()
        self.guest.clear_data()
        self.guest_seen = 0
        save_state({"guest_noticed": False})
        askbar.duck_icon[0] = None
        self.ask.logo.update()
        self.toast.show_message("Guest data deleted.")

    def show_engine_setup(self, first: bool = False) -> None:
        """Which engines work here, with buttons to sign in (or download the local model)."""
        if self.notice_kind and self.notice_kind != "setup":
            self.hide_notice()  # a hand-off isn't sent, the microphone is asked again later
        if not self.ask.isVisible():
            self.ask.open()
        save_state({"setup_seen": True})
        self.notice_kind, self.setup_first = "setup", first
        lines = []
        for engine in ("claude", "gemini", "duck", "local", "desktop"):  # (the fallback order)
            ok, why = self.engines.status.get(engine, (None, "checking…"))
            mark = "✓" if ok else "…" if ok is None else "✗"
            lines.append(f"{mark} {ENGINE_NAMES[engine]}" + ("" if ok else f": {why}"))
        buttons = []
        for engine, label in (("claude", "Sign in to Claude"), ("gemini", "Sign in to Gemini")):
            if not self.engines.available(engine) and login_command(engine):
                buttons.append((label, lambda _=False, e=engine: self.run_setup(e)))
        model = self.settings["ollama_model"]
        if (self.settings["local_engine"] and find_ollama()
                and f"{model} isn't downloaded" == self.engines.reason("local")):
            buttons.append((f"Download {model}", lambda: self.run_setup("local")))
        if load_state().get("handoff_ok"):
            buttons.append(("Ask before hand-offs", self.ask_before_handoffs))
        skip = "Skip — use Guest (Duck.ai)" if self.engines.available("duck") else \
            "Skip — use fallbacks"
        buttons.append((skip if first else "Close", self.close_setup))
        intro = ("No CLI is signed in on this PC yet. " if first else "") + \
            "Engines here:\n" + "\n".join(lines)
        if any(label.startswith("Sign in to Gemini") for label, _ in buttons):
            intro += "\n(If Gemini's sign-in window doesn't sign you in, run agy on its own.)"
        self.ask.show_notice(intro, buttons)

    def close_setup(self) -> None:
        self.hide_notice()

    def ask_before_handoffs(self) -> None:
        save_state({"handoff_ok": False})
        self.show_engine_setup(self.setup_first)

    def run_setup(self, engine: str) -> None:
        """A terminal window signing in (or downloading the model); checked again once it's
        closed."""
        command = login_command(engine, self.settings["ollama_model"])
        if not command:
            self.toast.show_message(f"{ENGINE_NAMES[engine]} isn't installed on this PC.")
            return
        try:
            self.terminals.append((engine, open_terminal(command)))
        except OSError as e:
            log.warning("couldn't open a terminal: %s", e)
            self.toast.show_message("Couldn't open a terminal window.")
            return
        self.terminal_timer.start()

    def poll_terminals(self) -> None:
        for engine, proc in list(self.terminals):
            if proc.poll() is not None:
                self.terminals.remove((engine, proc))
                self.engines.check(engine)
        if not self.terminals:
            self.terminal_timer.stop()

    def show_recent(self) -> None:
        menu = QMenu(self.ask)
        menu.setStyleSheet(RECENT_MENU_STYLE)
        entries = sessions.load()
        if not entries:
            menu.addAction("No recent conversations yet").setEnabled(False)
        icons = {m: QIcon(Glyph(m).grab()) for m in ANSWERING}  # which model had it
        for entry in entries:
            icon = icons.get(entry.get("backend"), icons["claude"])
            # one line, and & shown as & rather than turned into a keyboard accelerator
            title = " ".join(entry["title"].split()).replace("&", "&&")
            action = menu.addAction(icon, f"{title}\t{sessions.when(entry['updated'])}")
            action.triggered.connect(lambda _=False, e=entry: self.resume_session(e))
        menu.exec(self.ask.recent.mapToGlobal(self.ask.recent.rect().bottomLeft()))

    def resume_session(self, entry: dict) -> None:
        """Reopen a saved conversation: its history in the card, continued by the model that
        had it (--resume for Claude, --conversation for Gemini)."""
        model = entry.get("backend", "claude")
        if model not in ANSWERING:
            self.toast.show_message("That conversation can't be resumed here.")
            return
        if model == "local" and "local" not in self.cycle():
            self.toast.show_message("Turn on local_engine (with Ollama) to continue that one.")
            return
        if self.ask.busy:
            self.toast.show_message("Wait for the answer (or press Esc) first.")
            return
        self.hide_notice()
        self.backend.stop()
        if self.ask.guest_shown():  # the resumed conversation shows in the card
            self.close_guest()
        self.guest_seen = 0  # Duck.ai hasn't seen this one
        if model != self.model:  # before loading: the history renders once, in its colour
            self.model = model  # no hand-over: this conversation is that model's own
            self.ask.set_model(model)
            save_state({"model": model})
        # the others' conversations aren't this one: forget them, so switching later hands
        # this conversation over instead of mixing it into (and saving over) an old one
        for other in ANSWERING:
            if other != model:
                getattr(self, other).reset(start=False)
        session = getattr(self, model)
        session.session_id = entry["id"]
        session.fallback, session.handover, session.resume_fallback_pending = "", False, False
        session.seen = len(entry["turns"])
        if session is self.gemini:
            session.briefed = True  # it had the brief in that conversation already
        self.ask.clear_attachments()
        self.ask.load_conversation(entry["turns"])
        self.update_badge()
        if self.engine() == model:  # else the fallback takes it over with the next question
            session.start()
        log.info("resumed a recent conversation")

    # --- selection and clipboard ------------------------------------------------------

    def on_clipboard_changed(self) -> None:
        if (QGuiApplication.clipboard().ownsClipboard() or self.copying_selection
                or clipboard_is_private()):
            self.clip_changed = 0.0  # ours, or a password manager's: never offered
        else:
            self.clip_changed = time.monotonic()  # copied by you, in another app

    def offer_clipboard(self) -> None:
        """Something copied in the last 30 s (text or image)? Offer to attach it."""
        if (not self.settings["clipboard_chip"] or not self.clip_changed
                or time.monotonic() - self.clip_changed > 30 or self.ask.context
                or clipboard_is_private()):
            return
        self.clip_offered = user32.GetClipboardSequenceNumber()
        data = QGuiApplication.clipboard().mimeData()
        if data is not None and data.hasImage():
            self.ask.offer_clipboard("image")
        elif data is not None and data.text().strip():
            self.ask.offer_clipboard("text")

    def attach_clipboard(self) -> None:
        self.clip_changed = 0.0  # offered once
        if (user32.GetClipboardSequenceNumber() != self.clip_offered
                or clipboard_is_private()):
            self.toast.show_message("The clipboard changed, so nothing was attached.")
            return
        data = QGuiApplication.clipboard().mimeData()
        if data is not None and data.hasImage():
            self.attach_image(QGuiApplication.clipboard().image())
        elif data is not None and data.text().strip():
            self.ask.set_context(data.text(), "Clipboard text")

    def ask_about_selection(self) -> None:
        """Copy the selection in the app you're in (your clipboard is saved and put back),
        then open the bar with it as a removable "Selected text" chip."""
        if (self.paused or self.copying_selection
                or (self.ask.isVisible() and self.ask.isActiveWindow())):
            return
        fg = user32.GetForegroundWindow()
        if is_elevated(fg):  # before anything crosses into it
            self.toast.show_message("Can't copy from an admin window.")
            return
        try:  # read it straight from the app if it exposes it: no keys, clipboard untouched
            text, kind = uia.focused_selection()
        except Exception as e:  # UIA crosses into the other app and can time out
            log.debug("UIA selection failed: %s", e)
            text, kind = None, "unknown"  # can't tell what has focus: never guess Ctrl+C
        if text and text.strip():
            self.show_selection(text)
            return
        if kind == "password":
            self.toast.show_message("That's a password field, so nothing was copied.")
            return
        key = copy_key(fg, kind)
        if key is None:
            self.toast.show_message("Here a copy shortcut could do something else (a "
                                    "terminal, remote desktop or a VM): copy the text "
                                    "yourself, then use Attach clipboard.")
            return
        saved = snapshot_clipboard()
        if saved is None:
            self.toast.show_message("Couldn't read your clipboard, so nothing was copied.")
            return
        if user32.GetForegroundWindow() != fg:  # focus moved during the checks above
            return
        self.copying_selection = True
        before = user32.GetClipboardSequenceNumber()
        try:
            press(VK_CONTROL, key)
        except Exception:
            self.copying_selection = False
            raise

        def finish(tries: int = 0, last: int = before) -> None:
            seq = user32.GetClipboardSequenceNumber()
            # wait for the copy, then one more tick so a multi-format copy has settled
            if (seq == before or seq != last) and tries < 15 and not self.paused:
                QTimer.singleShot(40, lambda: finish(tries + 1, seq))  # up to ~600 ms
                return
            try:
                self.finish_selection(before, saved)
            finally:
                QTimer.singleShot(100, lambda: setattr(self, "copying_selection", False))

        QTimer.singleShot(40, finish)

    def finish_selection(self, before: int, saved) -> None:
        seq = user32.GetClipboardSequenceNumber()
        private = seq != before and clipboard_is_private()
        text = QGuiApplication.clipboard().text() if seq != before and not private else ""
        if seq != before:
            if user32.GetClipboardSequenceNumber() == seq:  # put your clipboard back
                if not restore_clipboard(saved, hwnd=int(self.ask.winId())):
                    log.warning("couldn't restore the clipboard after copying a selection")
            else:  # copied again since: that's newer than what we saved, so leave it
                log.info("clipboard changed after the selection copy; not restoring")
        if self.paused:
            return
        if text.strip():
            self.show_selection(text)
        else:
            self.open_ask()
            self.toast.show_message("That copy was marked private, so it wasn't attached."
                                    if private else "No text was selected.")

    def show_selection(self, text: str) -> None:
        self.open_ask()
        self.ask.set_context(text, "Selected text")
        self.ask.hide_clipboard_offer()

    def ask_new(self) -> None:
        self.cancel_handoff()
        self.hide_notice()
        self.drop_guest_waiting()
        self.guest_seen = 0
        if self.ask.guest_shown():
            self.guest.home()  # a new Duck.ai chat (its start page)
        self.ask.clear_conversation()
        self.ask.clear_attachments()
        self.drop_pending()
        clear_attachment_files()
        active = self.backend
        for name in ANSWERING:  # a new conversation for every engine
            if getattr(self, name) is not active:
                getattr(self, name).reset(start=False)
        active.reset(start=self.engine() in ANSWERING)

    def ask_open_in_claude(self) -> None:
        text = self.ask.transcript()
        if text:
            put_on_clipboard(text=text)
        self.close_ask()
        try:
            os.startfile(NEW_CHAT)
        except OSError as e:
            log.warning("couldn't open a new chat: %s", e)
            self.toast.show_message("Couldn't open Claude." + (
                " The conversation is on your clipboard." if text else ""))
            return
        self.toast.show_message("Conversation copied: paste it into the new chat with "
                                "Ctrl+V." if text else "Opened Claude.")

    def copy_code(self, code: str) -> None:
        put_on_clipboard(text=code)
        self.toast.show_message("Code copied.")

    def ask_attach(self, name: str) -> None:
        if name == "screenshot":
            self.capture_target = "ask"
            self.ask.hide()  # out of the way of the selection, and of the capture
            self.snipper.start()
        elif name == "window":
            self.ask_attach_window()
        elif self.settings["voice_engine"] == "windows":
            self.ask.open()
            # Alt+M fires on key-down: wait until Alt is up (Alt+Win+H does nothing), and send
            # Win+H only into the bar, never into a window that took its place meanwhile
            QTimer.singleShot(150, lambda: when_released(self.voice_typing_in_bar))
        else:
            if self.voice_state() == "idle":
                self.target = "ask"
            elif self.target != "ask":
                return  # the pop-up's recording (or its transcript) isn't the bar's to stop
            self.toggle_voice()

    def voice_typing_in_bar(self) -> None:
        # only into the bar's own box: never Win+H into Duck.ai's page
        if (not self.paused and self.ask.isVisible() and self.ask.isActiveWindow()
                and self.ask.input.hasFocus()):
            press(VK_LWIN, ord("H"))

    def ask_attach_window(self) -> None:
        target = self.before_ask
        if not target or not user32.IsWindow(target) or user32.IsIconic(target):
            self.toast.show_message("No window to attach: open the bar from the window "
                                    "you want.")
            return
        image = window_image(target)
        if image is not None:
            self.attach_image(image)
            return
        self.ask.hide()  # the screen-grab fallback must not capture the bar

        def grab():
            if self.paused:
                return
            if not user32.IsWindow(target) or user32.IsIconic(target):
                self.toast.show_message("That window closed or was minimised.")
                self.ask.open()
                return
            if on_top(target):
                self.attach_image(screen_image(*frame_rect(target)))
            else:
                self.toast.show_message(f"{window_name(target)} is partly covered, so it "
                                        "can't be captured.")
                self.ask.open()

        QTimer.singleShot(250, grab)

    def attach_image(self, image: QImage | None) -> None:
        """Save a capture as a PNG in the scratch folder and attach it to the next question."""
        if image is None or image.isNull():
            self.toast.show_message("The capture came out empty.")
        else:
            os.makedirs(ATTACHMENTS, exist_ok=True)
            path = os.path.join(ATTACHMENTS, f"capture-{time.strftime('%Y%m%d-%H%M%S')}-"
                                        f"{secrets.token_hex(4)}.png")  # never two alike
            if image.save(path, "PNG"):
                self.ask.add_attachment(path)
            else:
                self.toast.show_message("Couldn't save the capture (is the disk full?).")
        self.ask.open()

    def take_draft(self) -> None:
        try:
            self.draft = uia.focused_text() if self.watcher.focused() else ""
        except Exception as e:
            log.debug("couldn't read the pop-up draft: %s", e)
            self.draft = ""

    def start_capture(self) -> None:
        self.capture_target = "popup"  # from Claude's pop-up toolbar: goes to Claude
        self.busy = True
        self.take_draft()
        self.toolbar.hide()
        self.snipper.start()

    def attach_window(self) -> None:
        target = self.watcher.before_popup
        if not target or not user32.IsWindow(target):
            self.toast.show_message(
                "No window to attach: open the pop-up from the window you want.")
            return
        if user32.IsIconic(target):
            self.toast.show_message(
                f"{window_name(target)} is minimised, so there's nothing to see.")
            return
        self.capture_target = "popup"
        self.busy = True
        self.take_draft()
        self.toolbar.hide()
        image = window_image(target)
        if image is not None:
            self.on_captured(image)
            return
        # the window drew nothing for PrintWindow: grab it from the screen instead, once the
        # pop-up (which sits on top of it) is closed; Esc keeps the pop-up's draft
        log.info("PrintWindow gave nothing for %s; grabbing the screen", exe_name(target))
        if self.watcher.focused():
            press(VK_ESCAPE)
        QTimer.singleShot(250, lambda: self.grab_screen(target))

    def grab_screen(self, target) -> None:
        if self.paused:
            self.busy = False
            return
        if not user32.IsWindow(target) or user32.IsIconic(target):
            self.busy = False
            self.toast.show_message("That window closed or was minimised.")
            return
        if not on_top(target):
            # a screen grab would capture whatever covers it instead
            self.busy = False
            self.toast.show_message(
                f"{window_name(target)} is partly covered, so it can't be captured. "
                "Bring it to the front and try again.")
            return
        image = screen_image(*frame_rect(target))
        if image is None:
            self.busy = False
            self.toast.show_message(f"Couldn't capture {window_name(target)}.")
        else:
            self.on_captured(image)

    def on_cancelled(self) -> None:
        if self.paused:  # cancelled by Pause: open nothing
            self.capture_target, self.busy = "popup", False
            return
        if self.capture_target == "ask":
            self.capture_target = "popup"
            self.ask.open()
            return
        self.busy = False
        if not self.watcher.visible():
            self.open_popup()  # back to the pop-up the user came from

    def on_captured(self, image: QImage) -> None:
        log.info("captured %dx%d", image.width(), image.height())
        if self.paused:  # a capture that finished after Pause goes nowhere
            self.capture_target, self.busy = "popup", False
            return
        if self.capture_target == "ask":
            self.capture_target = "popup"
            self.attach_image(image)
            return
        self.deliverer.start(image, self.draft)

    def on_delivered(self, ok: bool, message: str) -> None:
        self.busy = False
        if ok:
            self.moved_draft = " ".join(self.draft.split())
        else:
            self.toast.show_message(message)


CLAUDE_APP = r"shell:AppsFolder\Claude_pzs8sxrjxfjjc!Claude"  # its Start menu entry (MSIX)
# Windows Terminal, conhost, mintty (Git Bash): Ctrl+Insert copies and never interrupts
TERMINAL_CLASSES = {"CASCADIA_HOSTING_WINDOW_CLASS", "ConsoleWindowClass", "mintty"}
# terminals where Ctrl+C interrupts and Ctrl+Insert isn't reliably copy: send nothing
# terminals, remote desktops and VMs (Ctrl+C/Ctrl+Insert go to the remote machine)
NO_COPY_EXES = {"putty.exe", "kitty.exe", "alacritty.exe", "wezterm-gui.exe", "conemu.exe",
                "conemu64.exe", "hyper.exe", "tabby.exe", "termius.exe", "warp.exe", "rio.exe",
                "mstsc.exe", "msrdc.exe", "vmware.exe", "virtualboxvm.exe", "vmconnect.exe"}
NO_COPY_PREFIXES = ("mobaxterm",)  # versioned names like MobaXterm_Personal_24.2.exe
# JetBrains IDEs: the editor copies normally; their terminal tool window is refused when UIA
# reports it as a terminal (kind "terminal"), like any other app's embedded terminal
RECENT_MENU_STYLE = """
  QMenu { background: #2f2c2a; color: #e8e6e3; border: 1px solid #4a4745; padding: 6px;
          font-family: 'Segoe UI Variable Text'; font-size: 13px; }
  QMenu::item { padding: 7px 24px 7px 8px; border-radius: 6px; min-width: 340px; }
  QMenu::item:selected { background: rgba(255, 255, 255, 22); }
  QMenu::item:disabled { color: #8a8780; }
  QMenu::icon { padding-left: 6px; }
"""


def is_own_window(hwnd) -> bool:
    from ctypes import wintypes as wt

    pid = wt.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value == os.getpid()


STATE = os.path.join(settings_module.DIR, "state.json")  # app-owned: settings.json never is


def clock(seconds: float) -> str:
    """0:42, 12:05, 1:02:05."""
    s = max(0, int(seconds))
    return f"{s // 3600}:{s % 3600 // 60:02}:{s % 60:02}" if s >= 3600 else f"{s // 60}:{s % 60:02}"


def load_state(path: str | None = None) -> dict:
    """What the app remembers by itself (the answer card's last model); {} if unreadable."""
    try:
        with open(path or STATE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(changes: dict, path: str | None = None) -> None:
    state = load_state(path)
    state.update(changes)
    try:
        sessions.write_json(path or STATE, state)
    except OSError as e:
        log.warning("couldn't save the app's state: %s", e)


def save_extra_images(paths: list[str]) -> list[str]:
    """A browser hand-off with several screenshots: the clipboard holds one, so the rest go to
    Pictures\\Quick Entry Plus (kept: you drag them in yourself)."""
    if not paths:
        return []
    folder = os.path.join(os.path.expanduser("~"), "Pictures", "Quick Entry Plus")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as e:  # Controlled Folder Access, say: the hand-off goes on without them
        log.warning("couldn't make %s: %s", folder, e)
        return []
    saved = []
    for path in paths:
        target = os.path.join(folder, os.path.basename(path))
        try:
            shutil.copyfile(path, target)
            saved.append(target)
        except OSError as e:
            log.warning("couldn't save %s: %s", path, e)
    return saved


def spare_copies(paths: list[str]) -> list[str]:
    """Copies of a question's screenshots, for one retry with the next engine (the first
    engine deletes the ones it was given, sent or not)."""
    copies = []
    for path in paths:
        root, ext = os.path.splitext(path)
        try:
            shutil.copyfile(path, root + "-retry" + ext)
            copies.append(root + "-retry" + ext)
        except OSError as e:
            log.warning("couldn't keep a copy of %s: %s", path, e)
    return copies


def claude_window() -> bool:
    """Claude Desktop's main window is up and shown (it stays hidden while Claude starts)."""
    return any(user32.IsWindowVisible(h) for h in find_windows(is_main_window))


def start_claude() -> bool:
    """Start Claude Desktop: the standalone install if there is one, else the Store app."""
    local = os.environ.get("LOCALAPPDATA", "")
    exe = os.path.join(local, "AnthropicClaude", "claude.exe") if local else ""
    try:
        os.startfile(exe if exe and os.path.isfile(exe) else CLAUDE_APP)
        return True
    except OSError as e:
        log.warning("couldn't start Claude: %s", e)
        return False


def clear_attachment_files() -> None:
    """Captures are only needed until they are sent: don't keep screenshots around."""
    for name in os.listdir(ATTACHMENTS) if os.path.isdir(ATTACHMENTS) else []:
        try:
            os.remove(os.path.join(ATTACHMENTS, name))
        except OSError:
            pass  # still open somewhere; it goes next time


def copy_key(hwnd, kind: str = "") -> int | None:
    """The key to press with Ctrl to copy the selection in hwnd: C, or Insert in terminals
    (where Ctrl+C with nothing selected interrupts the running program); None to send nothing
    (other terminals, and terminals inside editors, which UIA reports as kind "terminal")."""
    exe = exe_name(hwnd)
    if exe in NO_COPY_EXES or exe.startswith(NO_COPY_PREFIXES):
        return None
    if text_of(hwnd, user32.GetClassNameW) in TERMINAL_CLASSES:
        return 0x2D  # VK_INSERT
    return None if kind in ("terminal", "unknown") else ord("C")


def on_top(hwnd, grid: int = 5) -> bool:
    """True if hwnd is the top window at every point of a grid across its visible frame."""
    from ctypes import wintypes as wt

    left, top, right, bottom = frame_rect(hwnd)
    for i in range(grid):
        for j in range(grid):
            x = left + 2 + (right - left - 4) * i // (grid - 1)
            y = top + 2 + (bottom - top - 4) * j // (grid - 1)
            hit = user32.WindowFromPoint(wt.POINT(x, y))
            if not hit or user32.GetAncestor(hit, 2) != hwnd:  # GA_ROOT
                return False
    return True


def window_name(hwnd) -> str:
    """Short name for tooltips and toasts: the window title, else the program name."""
    if not hwnd or not user32.IsWindow(hwnd):
        return "window"
    name = text_of(hwnd, user32.GetWindowTextW) or exe_name(hwnd).removesuffix(".exe") or "window"
    return name if len(name) <= 32 else name[:31] + "…"


def setup_logging(folder: str) -> str:
    """Rotating log in the settings folder (1 MB x 3), plus the console when there is one."""
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, "qeplus.log")
    handlers: list[logging.Handler] = [RotatingFileHandler(path, maxBytes=1_000_000,
                                                           backupCount=3, encoding="utf-8")]
    if sys.stderr is not None:  # pythonw and the windowed exe have no console
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.WARNING, handlers=handlers,
                        format="%(asctime)s %(name)s %(levelname)s %(message)s")
    logging.getLogger("qeplus").setLevel(logging.INFO)
    return path


def find_my_mouse_on_ctrl(base: str | None = None) -> bool:
    """Is PowerToys Find My Mouse on, with "press Left Ctrl twice" (the same gesture as
    double-tap Ctrl)? Read-only; a missing or unreadable file counts as no."""
    base = base or os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "PowerToys")
    try:
        with open(os.path.join(base, "settings.json"), encoding="utf-8-sig") as f:
            if json.load(f).get("enabled", {}).get("FindMyMouse") is not True:
                return False
        method = 0  # PowerToys' default: press Left Ctrl twice
        path = os.path.join(base, "FindMyMouse", "settings.json")
        if os.path.exists(path):
            with open(path, encoding="utf-8-sig") as f:
                method = json.load(f).get("properties", {}).get("activation_method", {}).get(
                    "value", 0)
        return method == 0
    except (OSError, ValueError, AttributeError):
        return False


def popup_found() -> str:
    """Self-test: is Claude's pop-up window still recognised? Skipped when Claude isn't
    running, or when its pop-up hasn't been opened since Claude started: Claude creates the
    window on first open (then keeps it, hidden), so there's nothing to check before that."""
    from .win import find_windows, is_popup

    if not find_windows(lambda h: exe_name(h) == "claude.exe"):
        return "skipped (Claude Desktop isn't running)"
    if not find_windows(is_popup):
        # shortcut: a Claude update that changed the window also lands here; open the
        # pop-up once and rerun to tell the two apart
        return ("skipped (Claude's pop-up hasn't been opened since Claude started; "
                "open it once and rerun to check it's still recognised)")
    return "found"


def claude_signed_in() -> str:
    """Self-test: the answer card's CLI exists and is signed in to a Claude subscription."""
    from .claude_cli import account_problem, auth_status, find_cli

    cli = find_cli()
    if cli is None:
        raise FileNotFoundError("Claude Code not found (install Claude Desktop or Claude Code)")
    status = auth_status(cli)
    problem = account_problem(status, cli)
    if problem:
        raise PermissionError(problem)
    return f"signed in via {status.get('authMethod')} ({status.get('subscriptionType')})"


def selftest() -> int:
    """`--selftest`: check that everything the app loads lazily works in this build (the
    packaged exe has no console, so results go to the log). Exit code 0 = all passed."""
    import tempfile

    from .capture import screen_image
    from .tray import draw, set_starts_with_windows, starts_with_windows

    def mic():
        import sounddevice as sd
        return sd.query_devices(kind="input")["name"]

    def whisper():
        import io
        import wave

        import ctranslate2
        import faster_whisper
        versions = (f"faster-whisper {faster_whisper.__version__}, "
                    f"ctranslate2 {ctranslate2.__version__}")
        if not voice.model_ready(voice.MODEL):
            return f"{versions}; {voice.MODEL} model not downloaded yet (it is on first use)"
        silence = io.BytesIO()  # a real run on half a second of silence: engine and VAD bundled
        with wave.open(silence, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(voice.RATE)
            w.writeframes(bytes(voice.RATE))
        heard = voice.transcribe(silence.getvalue(), voice.MODEL)
        return f"{versions}; {voice.MODEL} transcribed silence as {heard!r}"

    def shortcut():
        with tempfile.TemporaryDirectory(prefix="qeplus-selftest-") as folder:
            set_starts_with_windows(True, folder)
            made = starts_with_windows(folder)
            set_starts_with_windows(False, folder)
        return f"created={made}"

    def web_engine():
        """Guest mode's browser in this build: Chromium's process and resources (trimmed in
        the spec) start, and render a page of our own (no network, no profile on disk)."""
        from PySide6.QtCore import QEventLoop
        import shiboken6
        core, widgets = guest_module._web()
        profile = core.QWebEngineProfile()  # off the record; kept alive while the page lives
        view = widgets.QWebEngineView()  # the panel's own widget: its DLLs are bundled too
        page = core.QWebEnginePage(profile, view)
        view.setPage(page)
        loop, result = QEventLoop(), []
        page.loadFinished.connect(lambda ok: (result.append(ok), loop.quit()))
        QTimer.singleShot(30_000, loop.quit)
        page.setHtml("<title>ok</title>")
        loop.exec()
        del page
        shiboken6.delete(view)  # its page with it, before the profile
        if result != [True]:
            raise RuntimeError("Chromium didn't render a page")
        return f"Chromium {core.qWebEngineChromiumVersion()}"

    checks = {
        "ui automation": lambda: f"focus in a web page: {uia.focused_textbox_url() is not None}",
        "web engine (Guest mode)": web_engine,
        "microphone (PortAudio)": mic,
        "whisper (offline)": whisper,
        "screen capture": lambda: f"{screen_image(0, 0, 64, 64).size().toTuple()} px",
        "startup shortcut": shortcut,
        "icon drawing": lambda: f"{draw(32).width()} px",
        "settings": lambda: Settings().path,
        "pop-up detection": popup_found,
        "claude code": claude_signed_in,
    }
    failed = 0
    for name, check in checks.items():
        try:
            log.info("selftest %-22s ok   %s", name, check())
        except Exception as e:
            failed += 1
            log.error("selftest %-22s FAIL %s: %s", name, type(e).__name__, e)
    log.info("selftest: %s", "all passed" if not failed else f"{failed} failed")
    return 1 if failed else 0


def main() -> int:
    log_path = setup_logging(settings_module.DIR)
    # QtWebEngine (Duck.ai in Guest mode) needs this before the application exists
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    if "--selftest" in sys.argv:
        qt = QApplication(sys.argv)  # noqa: F841  (pixmaps and Settings need it)
        return selftest()
    if already_running():
        log.info("another copy is already running; exiting")
        return 0
    guest_module.purge_pending()  # a Clear Guest data that had to wait for a restart
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    app = App()
    tray = Tray()

    def on_error(kind, value, tb):
        # never crash: log it and say so in a toast; the signal is queued onto the Qt
        # thread, so this works from worker threads too
        log.error("unexpected error", exc_info=(kind, value, tb))
        app.toast.message.emit(f"Something went wrong ({kind.__name__}). "
                               "Details are in the log.")

    sys.excepthook = on_error
    threading.excepthook = lambda a: on_error(a.exc_type, a.exc_value, a.exc_traceback)
    # errors inside Win32 callbacks (the window-event hook) arrive here, not at excepthook
    sys.unraisablehook = lambda u: on_error(type(u.exc_value), u.exc_value,
                                            u.exc_traceback)

    quitting = False

    def quit_app():
        nonlocal quitting
        if quitting:  # (Quit again while it asks)
            return
        quitting = True
        if not app.confirm_quit():
            quitting = False
            return
        app.jobs.shutdown()  # stopped now, and marked Interrupted
        app.keyhook.stop()
        app.session_watch.stop()
        app.cancel_handoff()
        app.terminal_timer.stop()
        app.claude.stop()
        app.gemini.stop()
        app.local.stop()
        app.guest.unload(now=True)  # the page, then its profile, before Qt goes
        app.ask_key.disable()
        app.hotkeys.disable()
        app.watcher.stop()
        tray.hide()
        qt.quit()

    tray.pause_toggled.connect(app.set_paused)
    tray.open_settings.connect(lambda: os.startfile(app.settings.path))
    tray.open_log.connect(lambda: os.startfile(log_path))
    tray.reset_position.connect(app.ask.reset_position)
    tray.engine_setup.connect(app.show_engine_setup)
    tray.clear_guest.connect(app.confirm_clear_guest)
    tray.show_jobs.connect(app.show_jobs)
    tray.open_job.connect(app.open_job)
    app.tray = tray
    app.claude.account.connect(tray.set_warning)
    tray.quit_requested.connect(quit_app)
    qt.aboutToQuit.connect(app.jobs.shutdown)  # signing out or shutting down Windows too
    app.settings.start()
    app.apply_settings()
    tray.show()
    app.report_interrupted()
    app.claude.check_account()  # a sign-in that isn't your Claude account warns in the tray
    app.engines.check()  # which engines work here, in the background
    app.set_model(load_state().get("model", "claude"), animate=False, restoring=True)
    log.info("Quick Entry Plus %s running; waiting for Claude's quick entry pop-up",
             __version__)
    return qt.exec()

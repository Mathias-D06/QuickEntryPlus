"""Self-check for the fourth review's fixes (a full-app review). No keys are sent (press and
type_text are stubbed), Claude Code isn't started, and every file the app keeps goes to a
temporary folder (tests/isolate.py); the screenshot overlay briefly dims the screen.
Run from PowerShell: .venv\\Scripts\\python tests\\check_review4.py
"""

import sys  # noqa: E402

if sys.platform != "win32":
    print("check_review4: SKIP (Windows only: PORTING.md)")
    sys.exit(0)

import os
import sys
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
import comtypes  # noqa: E402
from PySide6.QtCore import QAbstractAnimation, Qt, QUrl  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)  # (QtWebEngine)
qt = QApplication([])
from isolate import TMP, settings_file  # noqa: E402

from qeplus import app as qapp  # noqa: E402
from qeplus import (claude_cli, engines, guest, hotkeys, keyhook, sessions, settings,  # noqa: E402
                    snip, toolbar, uia, watcher)

CAPS, LSHIFT = 0x14, 0xA0


def pump(s=0.1):
    end = time.monotonic() + s
    while time.monotonic() < end:
        qt.processEvents()
        time.sleep(0.01)


# keys: a Shift whose key-up was hidden (released in an admin window) stops blocking push-to-talk
k = keyhook.KeyLogic(ptt=CAPS)
k.event(LSHIFT, True, False, 0.0)
assert k.event(CAPS, True, False, 0.5) == (False, None), "Shift+Caps Lock: the normal toggle"
k = keyhook.KeyLogic(ptt=CAPS)
k.event(LSHIFT, True, False, 0.0)  # its key-up never came
assert k.event(CAPS, True, False, 5.0) == (True, "ptt_down")

# "Enter" in a bar shortcut is the main Enter key, not the numpad's
assert hotkeys.qt_sequence("Alt+Enter") == "Alt+Return"

# UIA failing to find the focused element: "unknown" (so no Ctrl+C is guessed), not an error
real_auto = uia._automation


class Broken:
    def GetFocusedElement(self):
        raise comtypes.COMError(-2147220991, "timed out", None)


uia._automation = lambda: Broken()
assert uia.focused_selection() == (None, "unknown")
uia._automation = real_auto

# settings: model names can't carry cmd.exe characters, hosted models are refused in any case,
# and a hotkey that isn't text is a problem, not silently "off"
for bad in ("gemma3:4b&calc", "a|b", "x-CLOUD", "-v", "a b"):
    assert settings.validate({"ollama_model": bad})[1], bad
assert not settings.validate({"ollama_model": "gemma3:4b"})[1]
assert not settings.validate({"ollama_model": "hf.co/user/model:Q4_K_M"})[1]
for bad in (False, None, 0, []):
    assert settings.validate({"open_claude_hotkey": bad})[1], bad
assert not settings.validate({"open_claude_hotkey": ""})[1], "\"\" still turns it off"
# a deleted settings.json is recreated and watched again
s = settings.Settings(os.path.join(TMP, "reload.json"))
s.start()
os.remove(s.path)
s._reload()
assert os.path.exists(s.path) and s.path in s.watcher.files()

# Recent: a saved conversation whose backend isn't text is skipped, not a crash
entry = {"id": "0123456789abcdef0123456789abcdef", "title": "t", "created": 1.0, "updated": 1.0,
         "turns": [["q", "a", ""]]}
assert sessions._valid(entry) and not sessions._valid({**entry, "backend": ["claude"]})

# a sign-in window: every argument quoted for cmd.exe (& in a path stays literal); % refused
lines = []
real_popen = engines.subprocess.Popen
engines.subprocess.Popen = lambda line, **kw: lines.append(line)
engines.open_terminal([r"C:\Users\A&B\ollama.exe", "pull", "gemma3:4b"])
assert r'"C:\Users\A&B\ollama.exe" "pull" "gemma3:4b" || pause' in lines[0], lines
try:
    engines.open_terminal([r"C:\%PATH%\x.exe"])
    raise AssertionError("% should be refused")
except ValueError:
    pass
engines.subprocess.Popen = real_popen

# Claude Code: the resumed session vanishes while a question is still being encoded: it's sent
# afresh once encoded, instead of the card thinking forever
c = claude_cli.ClaudeSession()
resent = []
c._resume_lost = lambda: resent.append(c.last)
c.busy, c.resumed, c.last = True, True, None
c._relay(c.gen, "error", "No conversation found with session ID x")
assert c.busy and not resent, "waits for the question to be sent"
c._relay(c.gen, "exit", "No conversation found")  # (its exit is held too)
c._relay(c.gen, "sent", ["the question"])
assert resent == [["the question"]], resent

# the toolbar: no pulsing dot with animations off
toolbar.user_animations = False
m = toolbar.MicIndicator()
m.show_state("listening")
assert m.ticker.state() != QAbstractAnimation.State.Running
m.hide()
toolbar.user_animations = True

# screenshots: a second Screenshot while one is open keeps the first (no stuck overlays)
sn = snip.Snipper()
sn.start()
first = sn.overlays
sn.start()
assert sn.overlays is first
sn.cancel()
assert not sn.overlays

# Guest mode: a load superseded by another (New, Reload) or turned into a download isn't
# "Duck.ai couldn't load"; in "browser" mode only web links go to your browser
core, _ = guest._web()
panel = guest.GuestPanel()
fails = []
panel.failed.connect(fails.append)
aborted = types.SimpleNamespace(
    status=lambda: core.QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus,
    errorCode=lambda: guest.ERR_ABORTED, url=lambda: QUrl("https://duck.ai/"),
    errorString=lambda: "net::ERR_ABORTED", isErrorPage=lambda: False)
panel._loading(aborted)
assert not fails and panel.error.isHidden()
profile = core.QWebEngineProfile()
opened = []
host = types.SimpleNamespace(links=lambda: "browser", open_outside=opened.append)
page = guest._page_class(core)(profile, None, host)
click = core.QWebEnginePage.NavigationType.NavigationTypeLinkClicked
assert page.acceptNavigationRequest(QUrl("data:text/html,x"), click, True) and not opened
assert not page.acceptNavigationRequest(QUrl("https://example.invalid/"), click, True)
assert [u.toString() for u in opened] == ["https://example.invalid/"]
del page

# the app
a = qapp.App(settings_file())
a.keyhook.stop()
a.engines.check = lambda *e: None
toasts, typed, pressed = [], [], []
a.toast.show_message = toasts.append
qapp.type_text, qapp.press = typed.append, lambda *keys: pressed.append(keys)

# G9: Claude's pop-up is never "the window you were in", even before its first SHOW
real_is_popup, real_app_window = watcher.is_popup, watcher.is_app_window
watcher.is_popup, watcher.is_app_window = (lambda h: h == 0x777), (lambda h: True)
a.watcher.popup, a.watcher.last_foreground = 0, 0x555
a.watcher._on_event(None, watcher.EVENT_SYSTEM_FOREGROUND, 0x777, 0, 0, 0, 0)
assert a.watcher.last_foreground == 0x555
watcher.is_popup, watcher.is_app_window = real_is_popup, real_app_window

# the pop-up moving never brings back a hidden toolbar (paused, or mid-capture)
a.toolbar.hide()
a.watcher.moved.emit()
assert not a.toolbar.isVisible()


# the bar's 🎤: Esc closing the bar stops its recording (no microphone left open unseen) ...
class FakeRecorder:
    recording = False

    def start(self):
        self.recording = True

    def stop(self):
        self.recording = False
        return b"\0" * 44


a.settings.values["voice_engine"] = "whisper"
a.recorder = FakeRecorder()
a.open_ask()
pump(0.2)
a.ask_attach("voice")
assert a.recorder.recording and a.target == "ask" and a.voice_state() == "active"
a.close_ask()
assert not a.recorder.recording and a.voice_state() == "idle" and a.target == "popup"
# ... and it never takes over the pop-up's recording, nor its transcript on the way
a.open_ask()
a.target = "popup"
a.recorder.start()
a.set_voice_state("active")
a.ask_attach("voice")
assert a.recorder.recording and a.target == "popup"
a.recorder.stop()
a.set_voice_state("busy")
a.ask_attach("voice")
assert a.target == "popup", "the transcript still goes where it was meant to"
a.set_voice_state("idle")

# copying a selection: a UIA failure means "can't tell", so no Ctrl+C is sent
real = (qapp.uia.focused_selection, qapp.is_elevated, qapp.exe_name, qapp.text_of)
qapp.uia.focused_selection = lambda: (_ for _ in ()).throw(RuntimeError("UIA timed out"))
qapp.is_elevated = lambda h: False
qapp.exe_name, qapp.text_of = (lambda h: "notepad.exe"), (lambda h, getter: "Notepad")
a.ask.hide()
a.ask_about_selection()
assert not pressed and "copy the text yourself" in toasts[-1], (pressed, toasts[-1:])
qapp.uia.focused_selection, qapp.is_elevated, qapp.exe_name, qapp.text_of = real
# ... and a copy marked private (password managers) is never attached
real = (qapp.clipboard_is_private, qapp.restore_clipboard)
qapp.clipboard_is_private = lambda: True
qapp.restore_clipboard = lambda snap, hwnd=None: True
a.ask.clear_context()
a.finish_selection(qapp.user32.GetClipboardSequenceNumber() - 1, None)  # (something was copied)
assert not a.ask.context and "marked private" in toasts[-1], toasts[-1:]
qapp.clipboard_is_private, qapp.restore_clipboard = real

# a capture that couldn't be saved isn't attached
a.ask.clear_attachments()
a.attach_image(types.SimpleNamespace(isNull=lambda: False, save=lambda path, fmt: False))
assert not a.ask.attachments and "Couldn't save" in toasts[-1]

# a hand-off: focus left Claude's pop-up during the UIA read: nothing is typed anywhere
done = []
a.on_handoff_done = lambda ok, message: done.append((ok, message))
real_text, real_focused = qapp.uia.focused_text, a.watcher.focused
qapp.uia.focused_text, a.watcher.focused = (lambda: ""), (lambda: False)
a.type_in_popup("the question", a.handoff_gen)
assert not typed and done and done[-1][0] is False, (typed, done)
qapp.uia.focused_text, a.watcher.focused = real_text, real_focused

# Guest mode: closing Duck.ai while a retried turn waits for it ends that turn
a.ask.begin_turn("q", 0)
a.pending = ("duck", "q", [], True)
a.guest_waiting = ("", "q", [], True, 0, ("", ""))
a.close_guest()
assert not a.ask.busy and a.pending is None and a.guest_waiting is None

a.close_ask()
a.ask_key.disable()
a.watcher.stop()
print("fourth review fixes: all checks passed")

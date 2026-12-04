"""Self-check for Guest mode: Duck.ai's panel in the card, by paste only. A local test page stands
in for duck.ai (served from 127.0.0.1), so nothing is sent anywhere; the browser, the
microphone and Claude Desktop are mocked.
Run: .venv\\Scripts\\python tests\\check_guest.py
"""

import http.server
import os
import socket
import sys
import tempfile
import threading
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from isolate import settings_file  # noqa: E402  (no real AppData, clipboard put back)
from PySide6.QtCore import QEvent, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QKeyEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QPushButton  # noqa: E402

QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
qt = QApplication([])

from qeplus import app as qapp  # noqa: E402
from qeplus import claude_cli, guest, settings  # noqa: E402

tmp = tempfile.mkdtemp(prefix="qeplus-guest-")
claude_cli.WORKSPACE = os.path.join(tmp, "workspace")
claude_cli.ATTACHMENTS = qapp.ATTACHMENTS = os.path.join(claude_cli.WORKSPACE, "attachments")
os.makedirs(claude_cli.ATTACHMENTS)
qapp.STATE = os.path.join(tmp, "state.json")
guest.PROFILE_DIR = os.path.join(tmp, "webprofile")
guest.CLEAR_MARK = os.path.join(tmp, "webprofile.delete")

# the stand-in for duck.ai: a text box, a pop-up link and a link to another site; its title says
# whether it was shown dark (prefers-color-scheme)
PAGE = b"""<!doctype html><html><head><title>t</title><script>
document.title = matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
</script></head><body><textarea autofocus></textarea>
<a id=pop href="/other" target="_blank">pop</a><a href="https://example.invalid/">away</a>
</body></html>"""


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(PAGE)

    def log_message(self, *a):
        pass


server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
threading.Thread(target=server.serve_forever, daemon=True).start()
HOME = f"http://127.0.0.1:{server.server_port}/"
guest.DUCK_URL = HOME
guest.OWN_HOSTS = ("127.0.0.1",)
closed_port = socket.socket()
closed_port.bind(("127.0.0.1", 0))
DEAD = f"http://127.0.0.1:{closed_port.getsockname()[1]}/"  # nothing listens: it fails at once
closed_port.close()


def pump(s=0.1, until=None):
    end = time.monotonic() + s
    while time.monotonic() < end and not (until and until()):
        qt.processEvents()
        time.sleep(0.01)


def shot(name):
    path = os.path.join(claude_cli.ATTACHMENTS, name)
    img = QImage(8, 8, QImage.Format.Format_RGB32)
    img.fill(QColor("red"))
    img.save(path, "PNG")
    return path


# 1. settings: on by default, links in the panel
assert settings.DEFAULTS["guest_mode"] is True and settings.DEFAULTS["guest_links"] == "panel"
assert settings.validate({"guest_links": "elsewhere"})[1], "only panel | browser"

# 2. nothing else answers: Duck.ai, with its badge and mark; no Open in Claude or Recent
a = qapp.App(settings_file())
a.keyhook.stop()
a.engines.check = lambda *e: None
a.engines.check_missing = lambda: None
toasts, opened = [], []
a.toast.show_message = toasts.append
guest.QDesktopServices = types.SimpleNamespace(openUrl=lambda url: opened.append(url.toString()))
no = (False, "x")
a.engines.status.update({"claude": (False, "Claude isn't signed in"), "gemini": no, "local": no,
                         "desktop": (True, "")})
w = a.ask
a.open_ask()
pump(0.3)
assert a.engine() == "duck" and a.model == "claude"
assert w.badge.text() == "Guest · Duck.ai" and "Claude isn't signed in" in w.badge.toolTip()
assert w.model == "duck" and "Duck.ai" in w.input.placeholderText()
assert w.foot_buttons["Open in Claude"].isHidden() and w.recent.isHidden()
assert a.guest.view is None, "Chromium starts only when the panel is first shown"

# 3. a question with a screenshot: on the clipboard (text and image), the panel shown and
# focused, the hint up; no turn of ours, and nothing typed into the page
image = shot("capture-1.png")
w.attachments = [image]
w.input.setText("What is this?")
w.input.returnPressed.emit()
mime = QGuiApplication.clipboard().mimeData()
assert mime.text() == "What is this?" and mime.hasImage(), mime.text()
assert w.guest_shown() and not a.guest.hint.isHidden() and a.guest.hint.text() == "Ctrl+V, Enter"
assert w.turns == [] and not w.busy
assert a.guest.note.isVisible(), "the one-time notice: questions go to Duck.ai"
pump(15, until=lambda: a.guest.ready)
assert a.guest.ready and a.guest.view.url().toString() == HOME
# (on Linux QtWebEngine follows the desktop's own light or dark theme instead of the flag)
assert a.guest.view.title() == "dark" or sys.platform != "win32", \
    "Duck.ai should get prefers-color-scheme: dark"
assert not os.path.exists(image), "the screenshot is on the clipboard now, not on disk"
assert qapp.load_state()["guest_noticed"]
assert os.path.isdir(guest.PROFILE_DIR), "its own profile, on disk"

# 4. the hint goes when you paste (Ctrl+V pressed in the page; only the key is seen)
pump(0.3)
proxy = a.guest.view.focusProxy()
assert proxy is not None
QApplication.sendEvent(proxy, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_V,
                                        Qt.KeyboardModifier.ControlModifier))
assert a.guest.hint.isHidden()

# 5. Esc in the page is Duck.ai's; Esc in the bar closes; reopening is instant (still loaded)
a.open_ask()  # (in front again: a test run can lose activation to another window)
pump(0.2)
a.guest.has_focus_inside = lambda: True  # (real focus depends on the window being active)
w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
assert w.isVisible(), "Esc inside Duck.ai closed the bar"
del a.guest.has_focus_inside
w.input.setFocus()
pump(0.1)
w.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Escape, Qt.KeyboardModifier.NoModifier))
pump(0.3)
assert not w.isVisible() and a.guest.unload_timer.isActive() and a.guest.view is not None
a.open_ask()
pump(0.3)
assert w.guest_shown() and not a.guest.unload_timer.isActive() and a.guest.ready

# 6. mid-conversation (another engine answered first): the conversation goes along, once
w.turns = [["earlier question", "Claude's answer", ""]]
a.guest_seen = 0
w.input.setText("follow-up")
w.input.returnPressed.emit()
text = QGuiApplication.clipboard().text()
assert "Our conversation so far" in text and "Claude's answer" in text and \
    text.endswith("My question now:\nfollow-up"), text
w.input.setText("another")
w.input.returnPressed.emit()
assert QGuiApplication.clipboard().text() == "another"
w.turns = []

# 7. links: pop-ups stay in the panel; with guest_links = browser, other sites go to your browser
page = a.guest.view.page()
assert page.createWindow(None) is page
NAV = type(page).NavigationType
click = NAV.NavigationTypeLinkClicked
assert page.acceptNavigationRequest(QUrl("https://example.invalid/"), click, True)
assert not page.acceptNavigationRequest(QUrl("mailto:x@example.invalid"), click, True)
assert not page.acceptNavigationRequest(QUrl("file:///C:/Windows/win.ini"), click, True)
a.settings.values["guest_links"] = "browser"
assert not page.acceptNavigationRequest(QUrl("https://example.invalid/"), click, True)
assert opened == ["https://example.invalid/"], opened
assert page.acceptNavigationRequest(QUrl(HOME + "chat"), click, True), "its own pages stay"
popup = page.createWindow(None)  # a pop-up in browser mode: it starts at about:blank
assert popup is not page and popup in page.catchers
assert popup.acceptNavigationRequest(QUrl("about:blank"), click, True), "wait for its address"
assert not popup.acceptNavigationRequest(QUrl("https://example.invalid/pop"), click, True)
assert opened[-1] == "https://example.invalid/pop" and popup not in page.catchers
a.settings.values["guest_links"] = "panel"

# 8. the microphone: asked once in the card, and only for Duck.ai's own secure pages; every
# other permission refused; an unanswered request is asked again next time
core = guest._web()[0]
P = core.QWebEnginePermission.PermissionType
answers = []


def permission(kind, origin=HOME):
    return types.SimpleNamespace(permissionType=lambda: kind, origin=lambda: QUrl(origin),
                                 isValid=lambda: True,
                                 grant=lambda: answers.append(("grant", kind)),
                                 deny=lambda: answers.append(("deny", kind)),
                                 reset=lambda: answers.append(("reset", kind)))


a.guest._permission(permission(P.MediaAudioCapture))  # http: never offered
assert answers == [("deny", P.MediaAudioCapture)] and w.notice.isHidden()
guest.SECURE = ("http", "https")  # (the local stand-in for duck.ai is plain http)
a.guest._permission(permission(P.MediaAudioCapture, "https://example.invalid/"))
assert answers[-1] == ("deny", P.MediaAudioCapture) and w.notice.isHidden(), \
    "another site asked for the mic as Duck.ai"
answers.clear()
a.guest._permission(permission(P.Notifications))
assert answers == [("deny", P.Notifications)] and w.notice.isHidden()
real_blocked = qapp.mic_blocked_by_windows
qapp.mic_blocked_by_windows = lambda: True
a.guest._permission(permission(P.MediaAudioCapture))
assert a.notice_kind == "mic" and not w.notice.isHidden()
label = next(lb for lb in w.notice.findChildren(type(w.hint)) if not lb.isHidden())
assert "Privacy & security" in label.text(), "Windows blocking the mic is named"
pump(0.05)
next(b for b in w.notice.findChildren(QPushButton) if b.text() == "Allow").click()
assert answers[-1] == ("grant", P.MediaAudioCapture) and w.notice.isHidden()
a.guest._permission(permission(P.MediaAudioCapture))
a.close_ask()  # not answered: refused now, asked again next time (not stored)
assert answers[-2:] == [("deny", P.MediaAudioCapture), ("reset", P.MediaAudioCapture)]
a.open_ask()
pump(0.3)
a.guest._permission(permission(P.MediaAudioCapture))
a.show_engine_setup()  # another notice: the same
assert answers[-1] == ("reset", P.MediaAudioCapture) and a.notice_kind == "setup"
a.close_setup()
qapp.mic_blocked_by_windows = real_blocked
a.open_ask()
pump(0.3)

# 9. the ✕: the panel goes, the bar stays; New opens Duck.ai's start page
a.guest.close_button.click()
assert not w.guest_shown() and w.isVisible() and a.guest.unload_timer.isActive()
a.show_guest()
a.ask_new()
pump(3, until=lambda: a.guest.ready)
assert w.guest_shown() and a.guest.view.url().toString() == HOME

# 10. duck.ai doesn't load: one line with Retry, Duck.ai skipped, and a question waiting for it
# goes on to Claude Desktop (after the usual click); Retry brings it back
a.guest.unload()
guest.DUCK_URL = DEAD
qapp.save_state({"handoff_ok": False})
image = shot("capture-2.png")
w.attachments = [image]
w.input.setText("offline question")
w.input.returnPressed.emit()
pump(15, until=lambda: not a.engines.available("duck"))
assert not a.engines.available("duck") and a.engine() == "desktop"
assert not a.guest.error.isHidden() and "couldn't load" in a.guest.error_text.text()
assert not w.guest_shown() and w.view.isVisible(), "the hand-off shows in the card"
assert a.notice_kind == "handoff" and a.handoff_waiting[0] == "desktop", a.handoff_waiting
assert w.turns[-1][0].startswith("offline question"), w.turns
assert os.path.exists(image), "kept for the hand-off"
a.hide_notice()  # Cancel: not sent, and its screenshot is deleted
assert not os.path.exists(image) and w.turns[-1][1] == "*Not sent.*"
w.clear_conversation()
# the next question (after reopening) loads it again, rather than a hint over the error
guest.DUCK_URL = HOME
a.close_ask()
a.open_ask()
pump(0.3)
assert a.engines.available("duck")
w.input.setText("back online")
w.input.returnPressed.emit()
pump(15, until=lambda: a.guest.ready)
assert a.guest.ready and a.guest.error.isHidden() and a.guest.view.isVisible()

# 11. unloaded 10 minutes after closing (here: at once)
a.guest.unload_timer.setInterval(10)
a.close_ask()
pump(0.3)
assert a.guest.view is None, "Chromium's memory wasn't freed"
a.open_ask()
pump(0.3)
assert a.guest.view is not None, "reopened with the panel: loaded again"
pump(15, until=lambda: a.guest.ready)

# 12. Clear Guest data: asks first, then deletes the profile (now, or at the next start)
a.confirm_clear_guest()
assert a.notice_kind == "clear"
pump(0.05)
next(b for b in w.notice.findChildren(QPushButton) if b.text() == "Delete").click()
assert not w.guest_shown() and a.guest.view is None and "deleted" in toasts[-1]
assert not qapp.load_state()["guest_noticed"], "the notice shows again"
assert a.guest.icon.pixmap().isNull(), "the old icon stayed in the header"
pump(2)  # Chromium keeps the profile's files until the app quits: deleted at the next start
assert os.path.exists(guest.CLEAR_MARK) or not os.path.exists(guest.PROFILE_DIR)
locked = os.path.exists(guest.CLEAR_MARK)
a.show_guest(prompt=False)  # meanwhile nothing old is loaded: a fresh, in-memory profile
assert a.guest.profile.isOffTheRecord() == locked
pump(15, until=lambda: a.guest.ready)
a.close_guest()
guest.PROFILE_DIR = os.path.join(tmp, "webprofile-next-start")  # (the old one is still locked)
os.makedirs(os.path.join(guest.PROFILE_DIR, "Local Storage"))
open(guest.CLEAR_MARK, "w").close()
guest.purge_pending()  # what main() does first
assert not os.path.exists(guest.PROFILE_DIR) and not os.path.exists(guest.CLEAR_MARK)

# 13. the review's fixes
guest.PROFILE_DIR = os.path.join(tmp, "webprofile-2")
if os.path.exists(guest.CLEAR_MARK):
    os.remove(guest.CLEAR_MARK)
a.guest.unload(now=True)  # (what Quit does: the page, then its profile, at once)
assert a.guest.view is None and a.guest.profile is None
a.open_ask()
pump(0.3)
# the hint lets clicks through, and its 10 seconds start once the page is there
assert a.guest.hint.testAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
retry = next(b for b in a.guest.error.findChildren(type(a.guest.close_button)))
assert retry.focusPolicy() == Qt.FocusPolicy.NoFocus, "Retry would swallow Esc"
saved_extra = []
real_save = qapp.save_extra_images
qapp.save_extra_images = lambda paths: saved_extra.extend(paths) or list(paths)
one, two = shot("capture-3.png"), shot("capture-4.png")
w.attachments = [one, two]
w.input.setText("two pictures")
w.input.returnPressed.emit()
assert not a.guest.ready and not a.guest.hint.isHidden() and not a.guest.hint_timer.isActive()
assert not saved_extra and os.path.exists(two), "saved to Pictures before duck.ai was there"
pump(15, until=lambda: a.guest.ready)
assert a.guest.hint_timer.isActive() and saved_extra == [two] and not os.path.exists(one)
qapp.save_extra_images = real_save
# a question waiting for duck.ai is dropped on Esc (never handed off later)
a.guest.unload()
three = shot("capture-5.png")
w.attachments = [three]
w.input.setText("then Esc")
w.input.returnPressed.emit()
assert a.guest_waiting is not None
a.close_ask()
assert a.guest_waiting is None and not os.path.exists(three)
a.open_ask()
pump(15, until=lambda: a.guest.ready)
# another site's icon (or none) never becomes the Duck.ai mark
before = askbar_icon = qapp.askbar.duck_icon[0]
a.guest._icon(QIcon())
assert qapp.askbar.duck_icon[0] is askbar_icon
# downloads only from Duck.ai's own pages
cancelled = []
fake = types.SimpleNamespace(page=lambda: types.SimpleNamespace(
    url=lambda: QUrl("https://example.invalid/")), url=lambda: QUrl("https://example.invalid/f"),
    cancel=lambda: cancelled.append(1))
a.guest._download(fake)
assert cancelled and "only come from Duck.ai" in toasts[-1]
# ...nor from another site through a link on Duck.ai's page (it stays on duck.ai's address);
# Duck.ai's own files (and the blob:/data: images it makes) are saved
duck_page = types.SimpleNamespace(url=lambda: QUrl(HOME))
for source, ok in (("https://example.invalid/setup.exe", False), (HOME + "img.png", True),
                   ("blob:" + HOME + "1234", True), ("data:image/png;base64,AA", True)):
    did = []
    fake = types.SimpleNamespace(page=lambda: duck_page, url=lambda s=source: QUrl(s),
                                 cancel=lambda: did.append("cancel"),
                                 accept=lambda: did.append("accept"),
                                 setDownloadDirectory=lambda folder: None,
                                 isFinishedChanged=types.SimpleNamespace(connect=lambda f: None))
    a.guest._download(fake)
    assert did == (["accept"] if ok else ["cancel"]), (source, did)
# a question that never reached duck.ai (Esc while it loaded) didn't give it the conversation
a.guest.unload()
w.turns = [["earlier question", "Claude's answer", ""]]
a.guest_seen = 0
w.input.setText("dropped")
w.input.returnPressed.emit()
a.close_ask()
assert a.guest_seen == 0, "Duck.ai never got the conversation"
w.turns = []
a.open_ask()
pump(15, until=lambda: a.guest.ready)
# a Clear Guest data mark that can't be removed never stops the app starting
real_remove, real_dir = guest.os.remove, guest.PROFILE_DIR
guest.PROFILE_DIR = os.path.join(tmp, "gone")  # (not the panel's live profile)
had_mark = os.path.exists(guest.CLEAR_MARK)
open(guest.CLEAR_MARK, "w").close()
guest.os.remove = lambda path: (_ for _ in ()).throw(PermissionError("locked"))
try:
    guest.purge_pending()
finally:
    guest.os.remove, guest.PROFILE_DIR = real_remove, real_dir
if not had_mark:
    os.remove(guest.CLEAR_MARK)
# Recent stays hidden in Guest mode when settings change
a.apply_settings()
assert w.recent.isHidden() and w.foot_buttons["Open in Claude"].isHidden()
# a retry from an engine that wasn't signed in lands on Duck.ai: the question alone (not
# itself as "conversation so far"), and the turn says where it went
asked = []
a.claude.ask = lambda t, i: asked.append(t)
a.claude.start = a.claude.check_account = lambda: None
a.engines.status["claude"] = (True, "")
w.input.setText("retried question")
w.input.returnPressed.emit()
assert asked == ["retried question"] and not w.guest_shown(), "Claude answers in the card"
a.claude.failed.emit("Claude Code isn't signed in. Run once in a terminal: & \"c\" auth login")
assert QGuiApplication.clipboard().text() == "retried question", \
    QGuiApplication.clipboard().text()
pump(3, until=lambda: not w.busy)
assert w.turns[-1][1].startswith("*Copied for Duck.ai") and len(w.turns) == 1, w.turns
w.clear_conversation()

# a stream keeps its engine's logo when a check switches the bar to Duck.ai meanwhile
was_claude = a.engines.status.get("claude")
a.pending, w.busy = ("claude", "q", [], False), True
a.engines.status["claude"] = (False, "Claude Code isn't signed in")
a.update_badge()
assert w.model == "claude", w.model
a.pending, w.busy = None, False
# duck.ai didn't load but Claude works now: the question goes back in the bar with its
# screenshot and its context, not without them
a.engines.status["claude"] = (True, "")
pic = shot("capture-9.png")
a.guest_waiting = ("look", "look + context", [pic], False, 0, ("some text", "Selected text"))
a.on_guest_failed("offline")
assert w.attachments == [pic] and os.path.exists(pic), w.attachments
assert w.context == "some text" and w.input.text() == "look"
w.clear_attachments()
w.clear_context()
w.input.clear()
a.engines.set_status("duck", True)
a.engines.status["claude"] = was_claude
a.update_badge()

# 14. guest_mode off: Duck.ai is never used (straight to the hand-offs), and its panel goes
a.settings.values["guest_mode"] = False
a.apply_settings()
assert a.engine() == "desktop" and w.badge.text() == "Using Claude Desktop"
assert not w.foot_buttons["Open in Claude"].isHidden()
assert not w.guest_shown() and a.guest.view is None

a.close_ask()
a.ask_key.disable()
a.watcher.stop()
a.guest.unload(now=True)  # the view, then its profile: not left to the interpreter's exit
server.shutdown()
print("Guest mode (Duck.ai): all checks passed")

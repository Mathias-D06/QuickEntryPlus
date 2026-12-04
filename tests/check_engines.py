"""Self-check for using Quick Entry Plus where the CLIs aren't signed in: engine checks, the
fallback order (Claude -> Gemini -> Local -> Claude Desktop -> browser), the badge, the retry
after a sign-in error, both hand-offs (with their one-click confirmation), the setup card, the
logo's cycle, the Local engine (against tests/fake_ollama.py), and screenshots and voice with no
engine. Keys, terminals, the browser and Claude Desktop are all mocked: nothing is sent.
Run: .venv\\Scripts\\python tests\\check_engines.py
"""

import json
import os
import subprocess
import sys
import tempfile
import time
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from isolate import settings_file  # noqa: E402  (no real AppData, clipboard put back)
from PySide6.QtCore import QTimer  # noqa: E402
from PySide6.QtGui import QColor, QGuiApplication, QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QLabel, QPushButton  # noqa: E402

from qeplus import app as qapp  # noqa: E402
from qeplus import claude_cli, deliver, engines, ollama_cli, settings  # noqa: E402

qt = QApplication([])
tmp = tempfile.mkdtemp(prefix="qeplus-engines-")
claude_cli.WORKSPACE = os.path.join(tmp, "workspace")
claude_cli.ATTACHMENTS = qapp.ATTACHMENTS = os.path.join(claude_cli.WORKSPACE, "attachments")
os.makedirs(claude_cli.ATTACHMENTS)
qapp.STATE = os.path.join(tmp, "state.json")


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


# 1. the fallback order: your choice, then Claude, Gemini, Duck.ai, Local, Claude Desktop, browser
ok, no = (True, ""), (False, "x")
choose = engines.choose
assert choose("claude", {}) == "claude"  # unchecked CLIs are tried; a failure falls back
assert choose("claude", {"claude": no}) == "gemini"
assert choose("gemini", {"gemini": no}) == "claude", "after your choice: Claude first"
assert choose("claude", {"claude": no, "gemini": no}) == "duck", "Local is off unless checked"
assert choose("claude", {"claude": no, "gemini": no, "duck": no}) == "desktop"
assert choose("claude", {"claude": no, "gemini": no, "local": ok}) == "duck", "Duck.ai, then Local"
assert choose("claude", {"claude": no, "gemini": no, "duck": no, "local": ok}) == "local"
assert choose("local", {"local": ok}) == "local", "your choice still comes first"
assert choose("local", {"local": no, "claude": no, "gemini": no, "duck": no,
                        "desktop": no}) == "browser"
assert engines.has_model(["gemma3:4b"], "gemma3:4b") and engines.has_model(["x:latest"], "x")
assert not engines.has_model(["gemma3:12b"], "gemma3:4b")

# 2. the checks themselves (commands mocked): signed in or not, installed or not
real = (engines.find_cli, engines.auth_status, engines.find_agy, engines.find_ollama, engines._run)
engines.find_cli = lambda: None
assert engines.check_claude() == (False, "Claude Code isn't installed")
engines.find_cli = lambda: "claude.exe"
engines.auth_status = lambda cli: {"loggedIn": False}
assert engines.check_claude() == (False, "Claude isn't signed in")
engines.auth_status = lambda cli: {"loggedIn": True, "authMethod": "console"}
assert not engines.check_claude()[0], "a billed sign-in counts as unavailable"
engines.auth_status = lambda cli: {"loggedIn": True, "authMethod": "claude.ai"}
assert engines.check_claude() == (True, "")
engines.find_agy = lambda: "agy.exe"
ran = []


def fake_run(output, code=0):
    def run(args, timeout=30):
        ran.append(args)
        return types.SimpleNamespace(returncode=code, stdout=output)
    return run


engines._run = fake_run("Fetching available models...\ngemini-4-neon-high\tGemini 4 Neon\n")
assert engines.check_gemini() == (True, "") and ran[-1] == ["agy.exe", "models"]
engines._run = fake_run("Error: not signed in", 1)
assert engines.check_gemini() == (False, "Gemini isn't signed in")
assert engines.check_local(False, "gemma3:4b") == (False, "Local is off")
engines.find_ollama = lambda: None
assert engines.check_local(True, "gemma3:4b") == (False, "Ollama isn't installed")
engines.find_ollama = lambda: "ollama.exe"
engines._run = fake_run("NAME ID SIZE MODIFIED\nllama3.2:3b abc 2 GB now\n")
assert engines.check_local(True, "gemma3:4b") == (False, "gemma3:4b isn't downloaded")
engines._run = fake_run("NAME ID SIZE MODIFIED\ngemma3:4b abc 3 GB now\n")
assert engines.check_local(True, "gemma3:4b") == (True, "")
(engines.find_cli, engines.auth_status, engines.find_agy, engines.find_ollama,
 engines._run) = real
assert engines.login_command("claude")[1:] == ["auth", "login"] if engines.find_cli() else True

# 3. the Local engine: one `ollama run` per question, the conversation always along, no keys
LOG = os.path.join(tmp, "ollama.log")
os.environ["FAKE_OLLAMA_LOG"], os.environ["FAKE_OLLAMA_MODE"] = LOG, ""
real_popen = subprocess.Popen


def fake_popen(args, **kw):
    return real_popen([sys.executable, os.path.join(ROOT, "tests", "fake_ollama.py")]
                      + args[1:], **kw)


ollama_cli.subprocess = types.SimpleNamespace(Popen=fake_popen, PIPE=subprocess.PIPE)
ollama_cli.find_ollama = lambda: "ollama.exe"
os.environ["GEMINI_API_KEY"] = "g"
local = ollama_cli.OllamaSession(lambda: "gemma3:4b")
texts, done, errors = [], [], []
local.text.connect(texts.append)
local.finished.connect(lambda: done.append(1))
local.failed.connect(errors.append)
local.fallback = "**Me:** earlier\n\n**Assistant:** before"
image = shot("capture-1.png")
local.ask("What's this?", [image])
pump(10, until=lambda: done or errors)
os.environ.pop("GEMINI_API_KEY")
entry = json.loads(open(LOG).read().splitlines()[-1])
assert entry["args"][:2] == ["run", "gemma3:4b"], entry["args"]
assert "earlier" in entry["prompt"] and "What's this?" in entry["prompt"], entry["prompt"]
assert "./attachments/capture-1.png" in entry["prompt"] and ollama_cli.BRIEF in entry["prompt"]
assert "GEMINI_API_KEY" not in entry["env"], "a key reached ollama"
assert "".join(texts) == "local answer with an image" and not errors, (texts, errors)
assert not os.path.exists(image) and claude_cli.valid_session_id(local.session_id)
os.environ["FAKE_OLLAMA_MODE"] = "error"
local.ask("again")
pump(10, until=lambda: errors)
assert errors and "not found" in errors[-1], errors
os.environ["FAKE_OLLAMA_MODE"] = ""
ollama_cli.find_ollama = lambda: None
errors.clear()
orphan = shot("capture-2.png")
local.ask("no ollama", [orphan])
assert errors and "isn't installed" in errors[-1] and not os.path.exists(orphan)

if sys.platform == "win32":  # (off Windows: the hand-off types nothing)
    # 4. Claude Desktop delivery: text only, then Enter; with an image, paste then Enter; and never
    # Enter if the chat box isn't the one in front any more
    d = deliver.Deliverer()
    pressed, typed, results = [], [], []
    deliver.press, deliver.type_text = (lambda *k: pressed.append(k)), typed.append
    deliver.os = types.SimpleNamespace(startfile=lambda url: None)
    guard = {"ok": True}
    d._guard = lambda: guard["ok"]
    d.done.connect(lambda good, msg: results.append((good, msg)))
    d.start(None, "line one\nline two", send=True)
    pump(1.5, until=lambda: results)
    assert typed == ["line one line two"] and pressed == [(deliver.VK_RETURN,)], (typed, pressed)
    pressed.clear(), typed.clear(), results.clear()
    img = QImage(4, 4, QImage.Format.Format_RGB32)
    d.start(img, "with a picture", send=True)
    pump(1.5, until=lambda: results)
    assert pressed == [(deliver.VK_CONTROL, ord("V")), (deliver.VK_RETURN,)], pressed
    pressed.clear(), results.clear()
    d.start(None, "x", send=True)
    pump(0.25)
    guard["ok"] = False  # focus moved before Enter
    pump(1.5, until=lambda: results)
    assert pressed == [] and results and not results[-1][0], (pressed, results)
    assert "pop-up" not in results[-1][1], "sent from the card: the question isn't in the pop-up"
    guard["ok"] = True
    old = d.gen
    d.start(None, "y", send=True)
    d._paste(old)  # a timer left from an earlier delivery does nothing
    d._send(old)
    assert pressed == [], pressed
    d.cancel()
    assert deliver.typing_time("") == 150 and deliver.typing_time("x" * 10**6) == 10_000

# --- the app -----------------------------------------------------------------------------
a = qapp.App(settings_file())
a.keyhook.stop()
a.engines.check = lambda *e: None  # statuses are set by hand below
a.engines.check_missing = lambda: None
toasts, asked, handed, opened = [], [], [], []
a.toast.show_message = toasts.append
for name in ("claude", "gemini", "local"):
    s = getattr(a, name)
    s.start = s.check_account = s.stop = lambda: None
    s.ask = lambda text, images, n=name: asked.append((n, text, list(images)))
qapp.QDesktopServices = types.SimpleNamespace(openUrl=lambda url: opened.append(url.toString()))
real_makedirs = os.makedirs  # Pictures can't be written to (Controlled Folder Access): no crash
os.makedirs = lambda *a, **k: (_ for _ in ()).throw(PermissionError("blocked"))
assert qapp.save_extra_images([shot("capture-9.png")]) == []
os.makedirs = real_makedirs
qapp.save_extra_images = lambda paths: [os.path.join(tmp, os.path.basename(p)) for p in paths]
a.with_popup = lambda action, give_up: handed.append("popup") or action()
qapp.type_text, qapp.press = (lambda text: handed.append(("typed", text))), \
    (lambda *k: handed.append(("press", k)))
a.handoff.start = lambda image, text, send=False: handed.append(("chat", image is not None,
                                                                  text, send))
a.watcher.focused = lambda: True
w = a.ask
status = a.engines.status
# Guest mode (Duck.ai) has its own check (check_guest.py): off here, so the hand-offs are next
a.settings.values["guest_mode"] = False
status["duck"] = (False, "Guest mode is off")


def ask(text):
    w.input.setText(text)
    w.input.returnPressed.emit()


# 5. Claude not signed in: Gemini answers, and the badge says so (your choice stays Claude)
status.update({"claude": (False, "Claude isn't signed in"), "gemini": ok, "local": no,
               "desktop": ok})
a.open_ask()
pump(0.3)
assert a.engine() == "gemini" and a.model == "claude"
assert w.badge.isVisible() and w.badge.text() == "Using Gemini", w.badge.text()
assert "Claude isn't signed in" in w.badge.toolTip()
ask("first question")
assert asked[-1] == ("gemini", "first question", []), asked
w.add_text("gemini's answer")
w.finish_turn()
a.gemini.finished.emit()

# 6. an engine that turns out not to be signed in: marked, and the question goes once to the
# next engine, with the conversation so far
status["gemini"] = ok
status["claude"] = ok
w.badge.hide()
ask("second question")
assert asked[-1][0] == "claude"
a.claude.failed.emit("Claude Code isn't signed in. Run once in a terminal: & \"c\" auth login")
assert status["claude"][0] is False and asked[-1] == ("gemini", "second question", [])
assert a.gemini.handover and "first question" in a.gemini.fallback
assert "second question" not in a.gemini.fallback, "the retried question went twice"
a.gemini.failed.emit("Gemini 4 Hydrogen couldn't answer that.")  # ordinary error: shown
assert "couldn't answer" in w.turns[-1][2]

if sys.platform == "win32":  # (off Windows: the pre-filled link)
    # 7. nothing answers in the card: Claude Desktop, after one click
    status.update({"claude": (False, "Claude isn't signed in"), "gemini": no, "local": no,
                   "desktop": ok})
    qapp.claude_window = lambda: True  # Claude Desktop is running
    asked.clear()
    ask("desktop question")
    assert not asked and not w.notice.isHidden(), "it must ask before leaving the card"
    assert "Claude Desktop" in w.notice.findChild(QLabel).text()


    def click(label):
        pump(0.05)
        next(b for b in w.notice.findChildren(QPushButton) if b.text() == label).click()


    click("Cancel")
    assert w.turns[-1][1] == "*Not sent.*" and not handed
    ask("desktop question")
    w.notice_tick.setChecked(True)
    qapp.uia = types.SimpleNamespace(focused_text=lambda: "")  # the pop-up is empty
    click("Send")
    assert handed[0] == "popup" and handed[1][0] == "typed", handed
    typed_text = handed[1][1]
    assert typed_text.endswith("My question now: desktop question"), typed_text
    assert "Our conversation so far" in typed_text and "first question" in typed_text, \
        "mid-conversation, the conversation goes along"
    assert "Claude window" not in w.turns[-1][1], "'Sent' only once it's sent"
    assert qapp.load_state().get("handoff_ok") is True
    pump(0.3 + len(typed_text) / 4000)  # Enter once the typing has landed, into the pop-up only
    assert handed[-1] == ("press", (deliver.VK_RETURN,)), handed
    assert "Claude window" in w.turns[-1][1]
    pump(0.4)
    handed.clear()
    # your own draft in the pop-up is never sent along: a new chat instead
    a.open_ask()
    pump(0.3)
    qapp.uia = types.SimpleNamespace(focused_text=lambda: "my own draft")
    ask("not into a draft")
    assert handed[0] == "popup" and handed[1][0] == "chat" and handed[1][3], handed
    assert not any(h[0] == "typed" for h in handed[1:] if isinstance(h, tuple))
    a.on_handoff_done(False, "Couldn't find Claude's chat box.")  # the new chat failed
    assert "still in the card" in w.turns[-1][2] and not w.busy and a.pending is None
    qapp.uia = types.SimpleNamespace(focused_text=lambda: "")
    handed.clear()
    # Esc while a hand-off waits: nothing is typed or sent later
    a.open_ask()
    pump(0.3)
    a.with_popup = lambda action, give_up: QTimer.singleShot(100, action)
    ask("cancelled")
    a.close_ask()
    pump(0.4)
    assert handed == [], handed
    a.with_popup = lambda action, give_up: handed.append("popup") or action()
    a.open_ask()
    pump(0.3)
    image = shot("capture-3.png")
    w.attachments = [image]
    ask("with a screenshot")  # "don't ask again": straight to a new chat, image pasted, Enter
    assert handed and handed[0][0] == "chat" and handed[0][1] and handed[0][3], handed
    assert not os.path.exists(image), "the screenshot is on the clipboard now, not on disk"
    a.on_handoff_done(True, "")
    assert "Claude window" in w.turns[-1][1]
    pump(0.4)

    # Claude Desktop not running and can't be started: straight to the browser, no waiting
    qapp.claude_window = lambda: False
    qapp.start_claude = lambda: False
    waited = []
    a.wait_for_claude = lambda then, gen, tries=0: waited.append(1) or then(False)
    a.open_ask()
    pump(0.3)
    ask("no desktop")
    assert opened and opened[-1] == "https://claude.ai/new" and not waited, (opened, waited)
    assert QGuiApplication.clipboard().text().endswith("no desktop") and "Ctrl+V" in toasts[-1]
    pump(0.4)
    # it starts, but its window never shows: the browser after the wait
    qapp.start_claude = lambda: True
    opened.clear()
    a.open_ask()
    pump(0.3)
    ask("slow desktop")
    assert waited and opened == ["https://claude.ai/new"], (waited, opened)
    pump(0.4)
else:  # macOS and Linux: Claude Desktop's new chat, pre-filled; you press Enter there (D4)
    status.update({"claude": (False, "Claude isn't signed in"), "gemini": no, "local": no,
                   "desktop": ok})
    asked.clear()
    prefilled = []
    qapp.native.open_new_chat = lambda text: prefilled.append(text) or True

    def click(label):
        pump(0.05)
        next(b for b in w.notice.findChildren(QPushButton) if b.text() == label).click()

    ask("desktop question")
    assert not asked and not w.notice.isHidden(), "it must ask before leaving the card"
    click("Cancel")
    assert w.turns[-1][1] == "*Not sent.*" and not prefilled
    ask("desktop question")
    w.notice_tick.setChecked(True)
    click("Send")
    assert len(prefilled) == 1 and " ".join(prefilled[0].split()).endswith(
        "My question now: desktop question"), prefilled  # (a new chat keeps the line breaks)
    assert "first question" in prefilled[0], "mid-conversation, the conversation goes along"
    assert "press Enter" in w.turns[-1][1] and not handed, (w.turns[-1], handed)
    pump(0.4)
    a.open_ask()  # a screenshot waits on the clipboard; nothing is typed or pressed
    pump(0.3)
    w.attachments = [shot("capture-8.png")]
    ask("with a picture")
    assert prefilled[-1].endswith("with a picture") and "Ctrl+V" in w.turns[-1][1]
    assert QGuiApplication.clipboard().mimeData().hasImage() and not handed
    pump(0.4)
    opened.clear()  # too long for Claude's link: copied for the browser instead
    a.open_ask()
    pump(0.3)
    ask("x" * (qapp.native.NEW_CHAT_LIMIT + 1))
    assert opened == ["https://claude.ai/new"] and len(prefilled) == 2, opened
    pump(0.4)

# 8. the browser, for Gemini; several screenshots: the first on the clipboard, the rest saved
status["desktop"] = no
a.model = "gemini"
a.open_ask()
pump(0.3)
first, second = shot("capture-4.png"), shot("capture-5.png")
w.attachments = [first, second]
ask("two pictures")
assert opened[-1] == "https://gemini.google.com/app"
assert QGuiApplication.clipboard().mimeData().hasImage() and "1 more screenshot" in toasts[-1]
assert not os.path.exists(first) and not os.path.exists(second)
assert w.isVisible(), "with a screenshot, the question stays in the card to copy"
a.model = "claude"
a.close_ask()
pump(0.4)

# 9. the setup card: once, with no CLI signed in; a sign-in button opens a terminal, and the
# engine is checked again when it closes
qapp.save_state({"setup_seen": False})
status.update({"claude": (False, "Claude isn't signed in"), "gemini": (False, "Gemini isn't "
                                                                       "signed in")})
terminals, checked = [], []
qapp.login_command = lambda engine, model="": ["fake", engine]
qapp.open_terminal = lambda cmd: terminals.append(cmd) or types.SimpleNamespace(
    poll=lambda: 0)
a.engines.check = lambda *e: checked.extend(e)
a.open_ask()
pump(0.3)
assert not w.notice.isHidden() and a.notice_kind == "setup" and qapp.load_state()["setup_seen"]
pump(0.05)
labels = [b.text() for b in w.notice.findChildren(QPushButton)]
assert "Sign in to Claude" in labels and "Skip — use fallbacks" in labels, labels
a.run_setup("claude")
a.poll_terminals()
assert terminals == [["fake", "claude"]] and checked == ["claude"], (terminals, checked)
a.close_setup()
a.close_ask()
pump(0.3)
a.open_ask()  # seen once: not again by itself
pump(0.3)
assert w.notice.isHidden()
a.close_ask()

# 10. the logo's cycle: Local only when it's on and available
status.update({"claude": ok, "gemini": ok, "local": ok})
assert a.cycle() == ["claude", "gemini"], "Local is off in settings"
a.settings.values["local_engine"] = True
assert a.cycle() == ["claude", "gemini", "local"]
a.model = "gemini"
assert a.next_model() == "local"
a.model = "local"
assert a.next_model() == "claude"
status["local"] = no
assert a.next_model() == "claude" and a.cycle() == ["claude", "gemini"]
a.model = "claude"

# 11. screenshots and voice keep working with no engine at all
status.update({"claude": no, "gemini": no, "local": no, "desktop": no})
a.open_ask()
pump(0.3)
a.capture_target = "ask"
img = QImage(20, 10, QImage.Format.Format_RGB32)
img.fill(QColor("blue"))
a.on_captured(img)
assert len(w.attachments) == 1, "a screenshot from the bar is attached, whatever the engine"
a.target = "ask"
a.settings.values["voice_autosend"] = True
qapp.save_state({"handoff_ok": False})
a.on_transcript("dictated question")  # a screenshot is attached: added, you press Enter
assert "dictated question" in w.input.text() and "press Enter" in toasts[-1]
w.input.returnPressed.emit()
pump(0.05)
shown = [x.text() for x in w.notice.findChildren(QLabel) if not x.isHidden()]
assert not w.notice.isHidden() and any("browser" in t for t in shown), (shown, w.turns[-1:])
assert w.turns[-1][0].startswith("dictated question")
a.close_ask()

# 12. Local conversations reopen from Recent (when Local is on)
status["local"] = ok
a.resume_session({"id": "loc1", "backend": "local", "title": "t", "turns": [["q", "a", ""]]})
assert a.model == "local" and a.local.session_id == "loc1" and a.local.seen == 1
a.settings.values["local_engine"] = False
status["local"] = no
a.model = "claude"
a.resume_session({"id": "loc2", "backend": "local", "title": "t", "turns": [["q", "a", ""]]})
assert a.model == "claude" and "local_engine" in toasts[-1]

# 13. settings
assert settings.DEFAULTS["local_engine"] is False and settings.DEFAULTS["ollama_model"]
assert settings.validate({"ollama_model": ""})[1], "an empty model name is a problem"

# 14. the review's fixes
# engine checks: nothing missing starts nothing; a newer check or a mark beats an older result
e = engines.Engines()
started = []
e._work = lambda *args: started.append(args)
e.status.update(claude=ok, gemini=ok, local=ok, desktop=ok)
e.check_missing()
pump(0.05)
assert not started, "every check re-ran with nothing missing"
e.status["local"] = no
e.check_missing()
pump(0.05)
assert [s[0] for s in started] == ["local"], started
e.check_missing()  # still being checked: not again
pump(0.05)
assert len(started) == 1
stale = e.gens["local"]
e.mark("local", "Local broke")
e._set("local", stale, True, "")
assert e.status["local"] == (False, "Local broke"), "a stale check overwrote mark()"
# the checks: a stopped Ollama isn't a missing model; a billed sign-in says why
engines.find_ollama, real_run = (lambda: "ollama.exe"), engines._run
engines._run = fake_run("Error: could not connect to ollama app", 1)
assert engines.check_local(True, "gemma3:4b")[1].startswith("Ollama isn't running")
engines._run = real_run
engines.find_cli, real_status = (lambda: "claude.exe"), engines.auth_status
engines.auth_status = lambda cli: {"loggedIn": True, "authMethod": "console"}
assert "not with your Claude account" in engines.check_claude()[1]
engines.auth_status = real_status
(engines.find_cli, engines.find_ollama) = real[0], real[3]
# a sign-in window stays open on an error, so you can read it
if sys.platform == "win32":
    real_sub = engines.subprocess
    engines.subprocess = types.SimpleNamespace(Popen=lambda line, **kw: line,
                                               list2cmdline=subprocess.list2cmdline,
                                               CREATE_NEW_CONSOLE=subprocess.CREATE_NEW_CONSOLE)
    line = engines.open_terminal([r"C:\Program Files\x\claude.exe", "auth", "login"])
    assert r'"C:\Program Files\x\claude.exe" "auth" "login" || pause"' in line and " /s /c " in line
    engines.subprocess = real_sub
else:  # a terminal running sh: arguments passed as they are, Enter closes it after an error
    real_popen = subprocess.Popen
    subprocess.Popen = lambda args, **kw: args
    try:
        args = engines.open_terminal(["/opt/x y/claude", "auth", "login"])
    finally:
        subprocess.Popen = real_popen
    assert args[-3:] == ["/opt/x y/claude", "auth", "login"] and "read -r" in " ".join(args), args
# Local stays local: OLLAMA_HOST only when it's this PC; no options or hosted models
os.environ["OLLAMA_HOST"] = "https://ollama.example.com"
assert "OLLAMA_HOST" not in claude_cli.cli_env()
os.environ["OLLAMA_HOST"] = "127.0.0.1:11500"
assert claude_cli.cli_env()["OLLAMA_HOST"] == "127.0.0.1:11500"
os.environ.pop("OLLAMA_HOST")
for bad in ("--verbose", "gpt-oss:120b-cloud", "gemma3 4b"):
    assert settings.validate({"ollama_model": bad})[1], bad
assert not settings.validate({"ollama_model": "gemma3:4b"})[1]
# Local on a clean PC: the workspace is made first
real_ws, claude_cli.WORKSPACE = claude_cli.WORKSPACE, os.path.join(tmp, "fresh-workspace")
ollama_cli.find_ollama = lambda: "ollama.exe"
done.clear(), errors.clear(), texts.clear()
local.ask("clean pc")
pump(10, until=lambda: done or errors)
assert done and not errors, errors
claude_cli.WORKSPACE = real_ws

# Claude signed in since start-up: its old sign-in problem goes, so it answers again
a.claude.problem = "Claude Code isn't signed in. Run once in a terminal: & \"c\" auth login"
status.update({"claude": ok, "gemini": ok, "local": no, "desktop": no})
a.engines.changed.emit()
assert a.claude.problem == ""
# warming up an engine that isn't there: marked, but no error in the conversation
a.open_ask()
pump(0.3)
turns = len(w.turns)
a.claude.failed.emit("The Claude Code CLI isn't installed. Install it first.")
assert len(w.turns) == turns and status["claude"][0] is False
status["claude"] = ok
# the retry gets the screenshot too (the first engine deletes its own copy)
asked.clear()
pic = shot("capture-6.png")
w.attachments = [pic]
ask("what's in this picture?")
assert asked[-1] == ("claude", "what's in this picture?", [pic]), asked
os.remove(pic)  # Claude sent (and deleted) it, then said it isn't signed in
a.claude.failed.emit("Claude Code isn't signed in. Run once in a terminal: & \"c\" auth login")
spare = asked[-1][2]
assert asked[-1][0] == "gemini" and len(spare) == 1 and os.path.exists(spare[0]), asked
w.add_text("a picture")
w.finish_turn()
a.gemini.finished.emit()
os.remove(spare[0])  # (the fake Gemini doesn't delete it)
status["claude"] = ok
pic = shot("capture-7.png")
w.attachments = [pic]
ask("answered first time")
spare = qapp.ATTACHMENTS + os.sep + "capture-7-retry.png"
assert os.path.exists(spare)
w.add_text("fine")
w.finish_turn()
a.claude.finished.emit()
assert not os.path.exists(spare), "an unused spare copy was left on disk"
# a check finishing never replaces a hand-off waiting for Send; opening setup cancels it
status.update({"claude": no, "gemini": no, "local": no, "desktop": no})
qapp.save_state({"handoff_ok": False})
a.show_engine_setup()  # Engine setup open, then a question: setup must not come back over it
ask("handed off")
assert a.notice_kind == "handoff"
a.engines.changed.emit()
pump(0.05)
assert any(b.text() == "Send" for b in w.notice.findChildren(QPushButton) if not b.isHidden())
a.show_engine_setup()  # the badge: the hand-off is answered "Not sent", not left hanging
assert a.notice_kind == "setup" and not w.busy and w.turns[-1][1] == "*Not sent.*"
a.close_setup()
# Esc with a hand-off waiting: not sent, and its screenshot is deleted
pic = shot("capture-8.png")
w.attachments = [pic]
ask("esc me")
a.close_ask()
assert not os.path.exists(pic) and a.pending is None and w.turns[-1][1] == "*Not sent.*"
# Local restored at start-up before its check is in (while it's turned on)
a.settings.values["local_engine"] = True
status.pop("local")
a.model = "claude"
a.set_model("local")
assert a.model == "claude" and "still being checked" in toasts[-1], toasts[-1]
a.set_model("local", restoring=True)
assert a.model == "local"
a.model = "claude"
a.settings.values["local_engine"] = False

a.ask_key.disable()
a.watcher.stop()
print("engines and fallbacks: all checks passed")

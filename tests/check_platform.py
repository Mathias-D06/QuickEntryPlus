"""Self-check for the Linux card edition's platform layer (qeplus/platform, PORTING.md): paths,
finding programs, child processes, one running copy with commands, the autostart entry, the
pre-filled Claude link, clipboard privacy and the PRIMARY selection. Works in temp folders;
skipped on Windows, where none of this is used.
Run: python tests/check_platform.py   (on a desktop, or under xvfb-run)
"""

import os
import subprocess
import sys
import tempfile
import time

if sys.platform == "win32":
    print("platform layer: SKIP (Windows doesn't use it)")
    sys.exit(0)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from PySide6.QtCore import QMimeData  # noqa: E402
from PySide6.QtGui import QClipboard  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from qeplus import deliver, settings  # noqa: E402
from qeplus.platform import native, posix  # noqa: E402

qt = QApplication([])
tmp = tempfile.mkdtemp(prefix="qeplus-check-")


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        qt.processEvents()
        time.sleep(0.01)


# 1. the settings folder follows XDG; Windows voice typing isn't offered
assert settings.DIR == native.config_dir(), settings.DIR
assert settings.DIR.endswith(os.path.join(".config", "QuickEntryPlus")) or \
    os.environ.get("XDG_CONFIG_HOME"), settings.DIR
values, problems = settings.validate({"voice_engine": "windows"})
assert values["voice_engine"] == "whisper" and len(problems) == 1, problems

# 2. XWayland only under Wayland, and never over your own choice
env = {"WAYLAND_DISPLAY": "wayland-0"}
native.prefer_xwayland(env)
assert env["QT_QPA_PLATFORM"] == "xcb"
env = {"WAYLAND_DISPLAY": "wayland-0", "QT_QPA_PLATFORM": "wayland"}
native.prefer_xwayland(env)
assert env["QT_QPA_PLATFORM"] == "wayland"
env = {"DISPLAY": ":0"}
native.prefer_xwayland(env)
assert "QT_QPA_PLATFORM" not in env

# 3. programs: PATH first, then the usual folders (a desktop app's PATH is short)
assert posix.which("sh")
home = os.path.join(tmp, "home")
os.makedirs(os.path.join(home, ".local", "bin"))
fake = os.path.join(home, ".local", "bin", "qeplus-fake-cli")
with open(fake, "w") as f:
    f.write("#!/bin/sh\n")
os.chmod(fake, 0o755)
old_home, os.environ["HOME"] = os.environ["HOME"], home
try:
    assert posix.which("qeplus-fake-cli") == fake
    os.chmod(fake, 0o644)  # not executable: not a program
    assert posix.which("qeplus-fake-cli") is None
finally:
    os.environ["HOME"] = old_home

# 4. a CLI and what it starts die with the app
proc = subprocess.Popen(["sh", "-c", "sleep 60 & wait"], **native.SPAWN)
native.contain(proc)
time.sleep(0.3)
posix.kill_children()
assert proc.wait(5) is not None
assert subprocess.run(["pgrep", "-g", str(proc.pid)], capture_output=True).returncode != 0, \
    "the child's own child is still running"

# 5. one running copy; a second hands its command over, and only known commands pass
sock = os.path.join(tmp, "qeplus.sock")
assert not posix.already_running("--ask", sock)  # nobody there yet
got = []
commands = posix.Commands(sock)
commands.received.connect(got.append)
assert os.stat(sock).st_mode & 0o077 == 0, "the socket must be yours alone"
assert posix.already_running("--ask", sock)
assert posix.send_command("--quit", sock)
assert posix.send_command("rm -rf /", sock)  # delivered, but ignored
pump(0.5)
assert got == ["--ask", "--quit"], got
commands.stop()
with open(sock, "w"):  # a crash leaves the socket file behind: the next start replaces it
    pass
commands = posix.Commands(sock)
assert posix.already_running("", sock)
commands.stop()

# 6. start at login: a .desktop file that starts this copy, quoted safely
assert native.desktop_exec(["/opt/Q E/run", 'a"b$c`d\\e']) == \
    '"/opt/Q E/run" "a\\"b\\$c\\`d\\\\e"'
auto = os.path.join(tmp, "autostart")
assert not native.starts_at_login(auto)
native.set_starts_at_login(True, auto)
assert native.starts_at_login(auto)
with open(os.path.join(auto, native.AUTOSTART_FILE)) as f:
    entry = f.read()
assert entry.startswith("[Desktop Entry]\n") and "\nExec=" in entry and "Terminal=false" in entry
native.set_starts_at_login(False, auto)
assert not native.starts_at_login(auto)
from qeplus import tray  # noqa: E402  (the tray's menu item goes through the same files)
tray.set_starts_with_windows(True, auto)
assert tray.starts_with_windows(auto)
tray.set_starts_with_windows(False, auto)

# 7. Claude Desktop's new chat, pre-filled (and nothing too long for the link)
assert native.new_chat_url() == "claude://claude.ai/new"
assert native.new_chat_url("a b&c=d?é") == "claude://claude.ai/new?q=a%20b%26c%3Dd%3F%C3%A9"
assert not native.open_new_chat("x" * (native.NEW_CHAT_LIMIT + 1))

# 8. clipboard: our captures are marked for clipboard managers; a password manager's copy is
# recognised; the change counter moves
board = qt.clipboard()
start = native.clipboard_seq()
deliver.put_on_clipboard(text="transcript")
pump(0.3)
assert native.clipboard_is_private()  # (ours: marked, so managers keep it out of history)
assert native.clipboard_seq() > start
plain = QMimeData()
plain.setText("copied by you")
board.setMimeData(plain)
pump(0.3)
assert not native.clipboard_is_private()

# 9. ask about the selection: PRIMARY, read without a key or the clipboard
if board.supportsSelection():
    board.setText("highlighted words", QClipboard.Mode.Selection)
    pump(0.3)
    assert native.primary_selection() == "highlighted words"
    assert board.text() == "copied by you"  # the clipboard untouched
else:
    print("  (no PRIMARY selection on this platform plugin: step 9 skipped)")

# 10. the card's hotkey on X11: a real key press through the X server fires it once, a combo
# that's taken is reported, and released grabs fire nothing
from qeplus.platform import x11keys  # noqa: E402

assert x11keys.keysym(ord("Q")) == ord("q") and x11keys.keysym(0x70) == 0xFFBE
assert x11keys.x_mods(x11keys.MOD_CONTROL | x11keys.MOD_ALT) == x11keys.CONTROL | x11keys.MOD1
keys = x11keys.GlobalHotkeys(0, {"ask": "Ctrl+Alt+Shift+F9", "ask_selection": ""})
if keys.display and native.which("xdotool"):
    fired, taken = [], []
    keys.triggered.connect(fired.append)
    keys.enable()
    other = x11keys.GlobalHotkeys(0, {"ask": "Ctrl+Alt+Shift+F9"})  # a second app, same combo
    other.conflict.connect(taken.append)
    other.enable()
    assert taken == ["Ctrl+Alt+Shift+F9"] and not other.grabs, taken
    subprocess.run(["xdotool", "key", "ctrl+alt+shift+F9"], check=True)
    pump(0.5)
    assert fired == ["ask"], fired
    keys.disable()
    subprocess.run(["xdotool", "key", "ctrl+alt+shift+F9"], check=True)
    pump(0.5)
    assert fired == ["ask"], fired
else:
    print("  (no X11 display or no xdotool: step 10 skipped)")

print("platform layer: all checks passed")

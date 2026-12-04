"""The Linux card edition (PORTING.md): what replaces each Windows-only call the answer card
makes. Nothing here runs on Windows; it only has to import on macOS until mac.py exists."""

from __future__ import annotations

import logging
import os
import secrets
import subprocess
import sys
from urllib.parse import quote

from PySide6.QtCore import QObject, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QClipboard, QDesktopServices, QGuiApplication, QImage
from PySide6.QtWidgets import QWidget

from .posix import (COMMANDS, SPAWN, Commands, NullHotkeys, NullKeyHook, NullSessionWatch,
                    NullWatcher, already_running, contain, open_path, send_command, which)

__all__ = ["COMMANDS", "SPAWN", "Commands", "already_running", "contain", "open_path",
           "send_command", "which", "PopupWatcher", "Hotkeys", "KeyHook", "SessionWatch",
           "NEW_CHAT_LIMIT", "SECRET_HINT", "AUTOSTART_DIR", "wayland_session", "prefer_xwayland",
           "config_dir", "desktop_installed", "new_chat_url", "open_new_chat", "clipboard_seq",
           "clipboard_is_private", "primary_selection", "no_activate", "system_animations",
           "open_terminal", "launch_command", "desktop_exec", "starts_at_login",
           "set_starts_at_login", "mic_blocked", "PortalScreenshot"]
# shortcut: no global hotkey of its own yet, only `--ask` from a desktop shortcut (D6); XGrabKey
# for X11 sessions is the next step
PopupWatcher, Hotkeys, KeyHook, SessionWatch = (NullWatcher, NullHotkeys, NullKeyHook,
                                                NullSessionWatch)
NEW_CHAT_LIMIT = 14_000  # characters: Claude Desktop truncates a longer ?q= prompt
# marks the clipboard as a password for clipboard managers (Klipper, GPaste and others honour
# it), the Linux side of keeping captures and transcripts out of clipboard history
SECRET_HINT = "x-kde-passwordManagerHint"
log = logging.getLogger(__name__)


def wayland_session() -> bool:
    return os.environ.get("XDG_SESSION_TYPE") == "wayland" or bool(
        os.environ.get("WAYLAND_DISPLAY"))


def prefer_xwayland(environ=os.environ) -> None:
    """Before the QApplication exists: under Wayland the card can't place itself or stay on top,
    so run through XWayland unless you chose a platform yourself (PORTING.md, D12)."""
    if environ.get("WAYLAND_DISPLAY") and "QT_QPA_PLATFORM" not in environ:
        environ["QT_QPA_PLATFORM"] = "xcb"


def config_dir() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "QuickEntryPlus")


# --- Claude Desktop ---------------------------------------------------------------------------

def desktop_installed() -> bool:
    """Claude Desktop's Linux beta registers the claude:// link (that's how hand-offs reach it)."""
    try:
        out = subprocess.run(["xdg-mime", "query", "default", "x-scheme-handler/claude"],
                             capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(out.stdout.strip())


def new_chat_url(text: str = "") -> str:
    """claude://claude.ai/new, with the question pre-filled for you to send (D4)."""
    return "claude://claude.ai/new" + (f"?q={quote(text, safe='')}" if text else "")


def open_new_chat(text: str = "") -> bool:
    """A new chat in Claude Desktop, pre-filled with text; False if it couldn't be opened or
    text is too long for the link (the caller then copies it instead)."""
    if len(text) > NEW_CHAT_LIMIT:
        return False
    return QDesktopServices.openUrl(QUrl(new_chat_url(text), QUrl.ParsingMode.TolerantMode))


# --- clipboard --------------------------------------------------------------------------------

_clip = {"seq": 0, "watching": False}


def clipboard_seq() -> int:
    """Counts clipboard changes from the first call on (only ever compared with a later call),
    standing in for Windows' clipboard sequence number."""
    if not _clip["watching"]:
        QGuiApplication.clipboard().dataChanged.connect(
            lambda: _clip.__setitem__("seq", _clip["seq"] + 1))
        _clip["watching"] = True
    return _clip["seq"]


def clipboard_is_private() -> bool:
    data = QGuiApplication.clipboard().mimeData()
    return data is not None and bytes(data.data(SECRET_HINT)).strip() == b"secret"


def primary_selection() -> str:
    """The text you last highlighted (X11's and XWayland's PRIMARY selection): read without
    sending a key, and the clipboard untouched (D17)."""
    board = QGuiApplication.clipboard()
    return board.text(QClipboard.Mode.Selection) if board.supportsSelection() else ""


# --- windows of our own -----------------------------------------------------------------------

def no_activate(widget: QWidget) -> None:
    """Shown without taking focus (the toolbar's tooltip, the bar's opening animation)."""
    widget.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
    widget.setWindowFlag(Qt.WindowType.WindowDoesNotAcceptFocus)


_animations: list[bool] = []


def system_animations() -> bool:
    """GNOME's (and most desktops') Settings > Accessibility > Reduce animation, read once."""
    if not _animations:
        try:
            out = subprocess.run(["gsettings", "get", "org.gnome.desktop.interface",
                                  "enable-animations"], capture_output=True, text=True,
                                 timeout=5)
            _animations.append(out.stdout.strip() != "false")
        except (OSError, subprocess.TimeoutExpired):
            _animations.append(True)
    return _animations[0]


# --- terminals and start at login -------------------------------------------------------------

# (terminal, what comes before the command); each waits for its window to close
TERMINALS = (("gnome-terminal", ["--wait", "--"]), ("konsole", ["-e"]),
             ("xfce4-terminal", ["--disable-server", "-x"]), ("xterm", ["-e"]),
             ("x-terminal-emulator", ["-e"]))


def open_terminal(args: list[str], env: dict[str, str]) -> subprocess.Popen:
    """A terminal window running args; on an error it waits for Enter, so you can read it.
    Raises FileNotFoundError if no known terminal is installed."""
    script = '"$@" || { echo; printf "Press Enter to close. "; read -r _; }'
    for name, before in TERMINALS:
        path = which(name)
        if path:
            return subprocess.Popen([path, *before, "sh", "-c", script, "sh", *args], env=env)
    raise FileNotFoundError("no terminal found (gnome-terminal, konsole, xterm...)")


AUTOSTART_DIR = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"),
                             "autostart")
AUTOSTART_FILE = "quickentryplus.desktop"


def launch_command() -> list[str]:
    if getattr(sys, "frozen", False):  # the PyInstaller build
        return [sys.executable]
    return [sys.executable, "-m", "qeplus"]


def desktop_exec(args: list[str]) -> str:
    """A .desktop Exec= line: each argument quoted, with ", `, $ and \\ escaped."""
    def q(a):
        return '"' + "".join("\\" + c if c in '"`$\\' else c for c in a) + '"'
    return " ".join(q(a) for a in args)


def starts_at_login(folder: str = AUTOSTART_DIR) -> bool:
    return os.path.exists(os.path.join(folder, AUTOSTART_FILE))


def set_starts_at_login(enabled: bool, folder: str = AUTOSTART_DIR) -> None:
    path = os.path.join(folder, AUTOSTART_FILE)
    if not enabled:
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(folder, exist_ok=True)
    root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    lines = ["[Desktop Entry]", "Type=Application", "Name=Quick Entry Plus",
             "Comment=Answer card for Claude, Gemini, Duck.ai and local models",
             f"Exec={desktop_exec(launch_command())}", "Terminal=false",
             "X-GNOME-Autostart-enabled=true"]
    if not getattr(sys, "frozen", False):
        lines.append(f"Path={root}")  # (python -m qeplus from the source folder)
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def mic_blocked() -> bool:
    """Linux has no system-wide microphone switch for apps to read."""
    return False


# --- screenshots on Wayland: the desktop's own picker -------------------------------------------

class PortalScreenshot(QObject):
    """Snipper's job under Wayland, where no app may read the screen: the desktop's screenshot
    dialog through xdg-desktop-portal (region, window or screen, your pick), D21."""

    captured = Signal(QImage)
    cancelled = Signal()

    def __init__(self):
        super().__init__()
        self.request = ""

    def start(self) -> None:
        from PySide6.QtDBus import QDBusConnection, QDBusMessage

        bus = QDBusConnection.sessionBus()
        if not bus.isConnected():
            log.warning("no session bus: can't ask the desktop for a screenshot")
            self.cancelled.emit()
            return
        token = "qeplus" + secrets.token_hex(4)
        sender = bus.baseService().lstrip(":").replace(".", "_")
        self.request = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"
        # subscribe before calling, so a fast answer can't be missed
        bus.connect("org.freedesktop.portal.Desktop", self.request,
                    "org.freedesktop.portal.Request", "Response", self,
                    "_response(uint,QVariantMap)")
        call = QDBusMessage.createMethodCall(
            "org.freedesktop.portal.Desktop", "/org/freedesktop/portal/desktop",
            "org.freedesktop.portal.Screenshot", "Screenshot")
        call.setArguments(["", {"handle_token": token, "interactive": True}])
        reply = bus.call(call)
        if reply.type() == QDBusMessage.MessageType.ErrorMessage:
            log.warning("screenshot portal: %s", reply.errorMessage())
            self.cancelled.emit()

    @Slot("uint", "QVariantMap")
    def _response(self, code, results) -> None:
        uri = results.get("uri", "") if code == 0 else ""  # 1: you cancelled; 2: it failed
        # (the desktop may also have saved it in your Pictures folder: that copy is yours)
        image = QImage(QUrl(uri).toLocalFile()) if uri else QImage()
        if image.isNull():
            self.cancelled.emit()
        else:
            self.captured.emit(image)

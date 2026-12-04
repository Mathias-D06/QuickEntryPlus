"""Shared by the macOS and Linux versions: child processes, finding programs, one running copy
that takes commands (--ask, --quit, ...), and stand-ins for the Windows-only parts that the card
edition leaves out (the pop-up watcher, its hotkeys, the keyboard hook)."""

from __future__ import annotations

import atexit
import logging
import os
import shutil
import signal
import socket
import subprocess
import tempfile
import threading

from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtGui import QDesktopServices

log = logging.getLogger(__name__)

# --- child processes: the engines' CLIs -------------------------------------------------------

# each CLI gets its own process group, so quitting kills it and anything it started
SPAWN = {"start_new_session": True}
_children: list[subprocess.Popen] = []
_children_lock = threading.Lock()


def contain(proc: subprocess.Popen) -> None:
    """Kill proc's process group when this app exits. shortcut: a crash (no atexit) leaves it
    running; the warm sessions read stdin and end at its EOF, and the checks have timeouts.
    Upgrade to PR_SET_PDEATHSIG (spawned from a long-lived thread) if orphans show up."""
    with _children_lock:
        _children[:] = [p for p in _children if p.poll() is None]
        _children.append(proc)


@atexit.register
def kill_children() -> None:
    with _children_lock:
        for p in _children:
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGKILL)  # (start_new_session: its pgid is its pid)
                except OSError:
                    pass


def which(name: str) -> str | None:
    """A program on PATH, or in the usual install folders: an app started from the desktop
    often has a shorter PATH than your shell."""
    found = shutil.which(name)
    if found:
        return found
    for folder in ("~/.local/bin", "/usr/local/bin", "/opt/homebrew/bin"):
        path = os.path.join(os.path.expanduser(folder), name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return None


def open_path(target: str) -> bool:
    """A file or folder in its default app, or a URL (os.startfile's job on Windows)."""
    url = QUrl(target) if "://" in target else QUrl.fromLocalFile(target)
    return QDesktopServices.openUrl(url)


# --- one running copy, and commands for it -----------------------------------------------------

COMMANDS = ("--ask", "--selection", "--settings", "--quit")


def socket_path() -> str:
    """In XDG_RUNTIME_DIR where there is one (only you can enter it), else the temp folder."""
    folder = os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir()
    return os.path.join(folder, f"QuickEntryPlus-{os.getuid()}.sock")


def send_command(command: str, path: str | None = None) -> bool:
    """Hand a command to the running copy; False if none is running."""
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            s.connect(path or socket_path())
            s.sendall(command.encode() + b"\n")
        return True
    except OSError:
        return False


def already_running(command: str = "", path: str | None = None) -> bool:
    """True if another copy is running; it is given command ("" just checks)."""
    return send_command(command, path)


class Commands(QObject):
    """Listens for send_command() from a second copy (a desktop shortcut running
    `QuickEntryPlus --ask`, say). Only the names in COMMANDS are passed on."""

    received = Signal(str)

    def __init__(self, path: str | None = None):
        super().__init__()
        from PySide6.QtNetwork import QLocalServer

        self.path = path or socket_path()
        if os.path.exists(self.path):  # left by a crash: already_running() found nobody there
            os.remove(self.path)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)  # you only
        if not self.server.listen(self.path):
            log.warning("couldn't listen for commands: %s", self.server.errorString())
        self.server.newConnection.connect(self._accept)

    def _accept(self) -> None:
        while (sock := self.server.nextPendingConnection()) is not None:
            sock.readyRead.connect(lambda s=sock: self._read(s))
            sock.disconnected.connect(sock.deleteLater)

    def _read(self, sock) -> None:
        for line in bytes(sock.readAll()).decode("utf-8", "replace").split():
            if line in COMMANDS:
                self.received.emit(line)
            else:
                log.warning("ignored an unknown command")

    def stop(self) -> None:
        self.server.close()


# --- stand-ins for what the card edition leaves out ---------------------------------------------

class NullWatcher(QObject):
    """No pop-up watcher: the docked toolbar never appears (PORTING.md, D3)."""

    shown = Signal()
    moved = Signal()
    hidden = Signal()
    popup = 0
    before_popup = 0

    def visible(self) -> bool:
        return False

    def focused(self) -> bool:
        return False

    def stop(self) -> None:
        pass


class NullHotkeys(QObject):
    """The toolbar's hotkeys (only while the pop-up is open): never registered here."""

    triggered = Signal(str)
    conflict = Signal(str)

    def __init__(self, _hwnd=0, _bindings=None):
        super().__init__()
        self.active = False

    def set_bindings(self, bindings: dict[str, str]) -> None:
        pass

    def enable(self) -> None:
        pass

    def disable(self) -> None:
        pass


class NullKeyHook(QObject):
    """No push-to-talk or double-tap here."""

    ptt_down = Signal()
    ptt_up = Signal()
    ptt_cancel = Signal()
    double_tap = Signal()

    def __init__(self):
        super().__init__()
        from ..keyhook import KeyLogic
        self.logic = KeyLogic()

    def configure(self, ptt, tap) -> None:
        pass

    def reset(self) -> None:
        pass

    def stop(self) -> None:
        pass


class NullSessionWatch(QObject):
    changed = Signal()

    def __init__(self, _hwnd=0):
        super().__init__()

    def stop(self) -> None:
        pass

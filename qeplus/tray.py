"""Tray icon and menu, the start-with-Windows shortcut, and the single-instance guard."""

from __future__ import annotations

import ctypes
import os
import sys
import time

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QAction, QColor, QFont, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from . import __version__
from .toolbar import ACCENT

STARTUP_DIR = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs",
                           "Startup")
SHORTCUT = "Quick Entry Plus.lnk"


def icon(paused: bool = False, jobs: int = 0) -> QIcon:
    """Drawn at several sizes so the tray picks a sharp one at any scaling."""
    result = QIcon()
    for size in (16, 20, 24, 32, 40, 48, 64):
        result.addPixmap(draw(size, paused, jobs))
    return result


def draw(size: int, paused: bool = False, jobs: int = 0) -> QPixmap:
    """A rounded square with a '+', clay when active, grey when paused; with background jobs
    running, their number in a dot at the bottom right."""
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    path = QPainterPath()
    path.addRoundedRect(QRectF(0.5, 0.5, size - 1, size - 1), size * 0.26, size * 0.26)
    p.fillPath(path, QColor("#8a8780") if paused else ACCENT)
    pen = QPen(QColor("white"), max(1.5, size / 9))
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    p.setPen(pen)
    c, r = size / 2, size * 0.24
    p.drawLine(QPointF(c - r, c), QPointF(c + r, c))
    p.drawLine(QPointF(c, c - r), QPointF(c, c + r))
    if jobs:
        d = size * 0.56
        dot = QRectF(size - d, size - d, d, d)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#2b6cb0"))
        p.drawEllipse(dot)
        p.setPen(QColor("white"))
        font = QFont("Segoe UI")
        font.setPixelSize(max(6, round(d * 0.8)))
        font.setBold(True)
        p.setFont(font)
        p.drawText(dot, Qt.AlignmentFlag.AlignCenter, str(jobs) if jobs < 10 else "9+")
    p.end()
    return pm


def launch_command() -> tuple[str, str, str]:
    """(target, arguments, working dir) that start this app without a console window."""
    if getattr(sys, "frozen", False):  # the PyInstaller exe
        return sys.executable, "", os.path.dirname(sys.executable)
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return pythonw, "-m qeplus", root


def starts_with_windows(folder: str = STARTUP_DIR) -> bool:
    return os.path.exists(os.path.join(folder, SHORTCUT))


def set_starts_with_windows(enabled: bool, folder: str = STARTUP_DIR) -> None:
    path = os.path.join(folder, SHORTCUT)
    if not enabled:
        if os.path.exists(path):
            os.remove(path)
        return
    import win32com.client

    target, args, workdir = launch_command()
    link = win32com.client.Dispatch("WScript.Shell").CreateShortcut(path)
    link.TargetPath, link.Arguments, link.WorkingDirectory = target, args, workdir
    link.Description = "Quick Entry Plus: toolbar for Claude's quick entry pop-up"
    link.Save()


def already_running(name: str = "QuickEntryPlus.SingleInstance") -> bool:
    """True if another copy holds the named mutex. The handle is kept for the process lifetime."""
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    already_running.handle = kernel32.CreateMutexW(None, False, name)
    return ctypes.get_last_error() == 183  # ERROR_ALREADY_EXISTS


class Tray(QSystemTrayIcon):
    pause_toggled = Signal(bool)
    open_settings = Signal()
    open_log = Signal()
    reset_position = Signal()  # the answer bar back to its default place
    engine_setup = Signal()    # which engines work here, and how to sign in
    clear_guest = Signal()     # delete Duck.ai's profile (Guest mode), after asking
    show_jobs = Signal()       # the answer card's list of background jobs
    open_job = Signal(str)     # a job's notification was clicked ("": the Jobs list)
    quit_requested = Signal()

    def __init__(self):
        super().__init__(icon())
        self.warning = ""
        self.jobs = 0
        self.job_message: str | None = None  # the job the last notification was about
        self.job_message_at = 0.0
        self.messageClicked.connect(self._clicked)
        self.setToolTip(f"Quick Entry Plus {__version__}")
        menu = QMenu()
        self.pause_action = QAction("Pause", menu, checkable=True)
        self.pause_action.toggled.connect(self._paused)
        self.startup_action = QAction("Start with Windows", menu, checkable=True,
                                      checked=starts_with_windows())
        self.startup_action.toggled.connect(self._startup)
        menu.addAction(self.pause_action)
        menu.addAction(self.startup_action)
        menu.addSeparator()
        menu.addAction("Open settings file", self.open_settings.emit)
        menu.addAction("Open log", self.open_log.emit)
        menu.addAction("Reset position", self.reset_position.emit)
        menu.addAction("Engine setup…", self.engine_setup.emit)
        menu.addAction("Clear Guest data…", self.clear_guest.emit)
        menu.addAction("Background jobs…", self.show_jobs.emit)
        menu.addSeparator()
        menu.addAction("Quit", self.quit_requested.emit)
        self.menu = menu  # keep a reference: the tray doesn't own it
        self.setContextMenu(menu)
        # a left click toggles pause, like the menu item
        self.activated.connect(lambda reason: self.pause_action.toggle()
                               if reason == QSystemTrayIcon.ActivationReason.Trigger else None)

    def _paused(self, paused: bool) -> None:
        self.setIcon(icon(paused, self.jobs))
        self._tooltip()
        self.pause_toggled.emit(paused)

    def notify(self, title: str, text: str, job_id: str) -> None:
        """A Windows notification about a background job; clicking it opens that job. Windows
        doesn't say which notification was clicked, so a second one within a minute of the
        first makes a click open the Jobs list instead."""
        now = time.monotonic()
        recent = self.job_message is not None and now - self.job_message_at < 60
        self.job_message = "" if recent and self.job_message != job_id else job_id
        self.job_message_at = now
        self.showMessage(title, text, QSystemTrayIcon.MessageIcon.Information)

    def _clicked(self) -> None:
        job, self.job_message = self.job_message, None
        if job is not None:
            self.open_job.emit(job)

    def set_jobs(self, running: int) -> None:
        """Background jobs running or queued: a number on the icon (none: the plain icon)."""
        if running != self.jobs:
            self.jobs = running
            self.setIcon(icon(self.pause_action.isChecked(), running))
            self._tooltip()

    def set_warning(self, warning: str) -> None:
        """Claude Code's sign-in problem ('' when fine): in the tooltip, and a notification
        the first time it appears."""
        if warning and warning != self.warning:
            self.job_message = None
            self.showMessage("Quick Entry Plus", warning, QSystemTrayIcon.MessageIcon.Warning)
        self.warning = warning
        self._tooltip()

    def _tooltip(self) -> None:
        paused = " (paused)" if self.pause_action.isChecked() else ""
        # the tray truncates long tooltips: the notification carries the full text
        note = "\nWarning: check Claude Code's sign-in" if self.warning else ""
        jobs = f"\n{self.jobs} background job{'s' if self.jobs > 1 else ''}" if self.jobs else ""
        self.setToolTip(f"Quick Entry Plus {__version__}{paused}{jobs}{note}")

    def _startup(self, enabled: bool) -> None:
        try:
            set_starts_with_windows(enabled)
        except Exception:
            self.startup_action.blockSignals(True)
            self.startup_action.setChecked(starts_with_windows())
            self.startup_action.blockSignals(False)
            raise  # reaches the app's error handler: logged and shown as a toast

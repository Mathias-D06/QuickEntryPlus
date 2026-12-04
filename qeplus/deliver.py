"""Hand a captured image (plus the pop-up's draft text) to Claude.

The quick entry pop-up ignores pasted images (tested: Qt image, PNG + CF_DIB, CF_HDROP), so this
opens a new chat in the main window with Claude's own deep link and pastes there, but only after
UI Automation confirms keyboard focus is in a normal chat's message box. If that can't be
confirmed, nothing is typed or pasted: the image stays on the clipboard and the caller is told.
"""

from __future__ import annotations

import logging
import os
import sys
import time

from PySide6.QtCore import QMimeData, QObject, QTimer, Signal
from PySide6.QtGui import QGuiApplication, QImage

from . import uia
from .platform import native
from .win import VK_CONTROL, press, type_text, user32

NEW_CHAT = "claude://claude.ai/new?surface=chat&source=desktop_action"  # from Claude's app.asar
FIND_TIMEOUT = 6.0  # seconds; a new chat took 0.7 s in testing
VK_RETURN = 0x0D
log = logging.getLogger(__name__)
# Windows formats that keep clipboard content out of Win+V history and Cloud Clipboard sync
PRIVATE_FORMATS = {"ExcludeClipboardContentFromMonitorProcessing": b"\0\0\0\0",
                   "CanIncludeInClipboardHistory": b"\0\0\0\0",
                   "CanUploadToCloudClipboard": b"\0\0\0\0"}


def typing_time(text: str) -> int:
    """Milliseconds to let typed text land before the next key: SendInput only queues it.
    shortcut: a fixed ~4 characters per ms; measure on a slow PC if long questions get cut."""
    return min(150 + len(text) // 4, 10_000)


def put_on_clipboard(image: QImage | None = None, text: str | None = None) -> int:
    """Put a capture or a transcript on the clipboard, kept out of clipboard history and cloud
    sync. Returns the clipboard sequence number, to tell later whether anything replaced it."""
    data = QMimeData()
    if image is not None:
        data.setImageData(image)
    if text is not None:
        data.setText(text)
    if sys.platform != "win32":  # macOS and Linux: PORTING.md
        data.setData(native.SECRET_HINT, b"secret")  # clipboard managers skip it
        QGuiApplication.clipboard().setMimeData(data)
        return native.clipboard_seq()
    for name, value in PRIVATE_FORMATS.items():
        data.setData(f'application/x-qt-windows-mime;value="{name}"', value)
    QGuiApplication.clipboard().setMimeData(data)
    return user32.GetClipboardSequenceNumber()


class Deliverer(QObject):
    done = Signal(bool, str)  # ok, message for the user when not ok

    def __init__(self):
        super().__init__()
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self._poll)
        self.draft, self.deadline, self.clip_seq = "", 0.0, 0
        self.has_image, self.send = True, False
        self.active = False  # cleared by cancel(): a pending poll or paste then does nothing
        self.gen = 0  # each start() or cancel(): a timer from an earlier delivery does nothing

    def start(self, image: QImage | None, draft: str, send: bool = False) -> None:
        """image None: type the text only. send: press Enter afterwards (the answer card's
        hand-off), once the chat box is confirmed again."""
        self.gen += 1
        self.draft = " ".join(draft.split())  # the pop-up is single-line; never type a newline
        self.has_image, self.send = image is not None, send
        if image is not None and image.isNull():
            self._fail("The capture came out empty.", on_clipboard=False)
            return
        if image is not None:
            self.clip_seq = put_on_clipboard(image)
        try:
            os.startfile(NEW_CHAT)
        except OSError as e:
            log.warning("opening a new chat failed: %s", e)
            self._fail("Couldn't open a new Claude chat.")
            return
        self.deadline = time.monotonic() + FIND_TIMEOUT
        self.active = True
        self.timer.start()

    def cancel(self) -> None:
        """Pause: stop waiting for the chat box; nothing is typed or pasted."""
        self.active = False
        self.gen += 1
        self.timer.stop()

    def _guard(self) -> bool:
        try:
            return uia.chat_box_focused()
        except Exception as e:  # UIA calls cross into Claude's process and can fail mid-load
            log.debug("UIA check failed: %s", e)
            return False

    def _poll(self) -> None:
        if not self.active:
            self.timer.stop()
            return
        if not self._guard():
            if time.monotonic() > self.deadline:
                self.timer.stop()
                self._fail("Couldn't find Claude's chat box.")
            return
        self.timer.stop()
        if self.draft:
            type_text(self.draft + (" " if self.has_image else ""))
        gen = self.gen  # let the typed text land before the paste
        QTimer.singleShot(typing_time(self.draft), lambda: self._paste(gen))

    def _paste(self, gen: int) -> None:
        if not self.active or gen != self.gen:
            return
        if not self._guard():  # focus moved while typing: don't paste somewhere else
            self._fail("Focus left Claude's chat box.")
            return
        if self.has_image:
            if user32.GetClipboardSequenceNumber() != self.clip_seq:
                # something else was copied meanwhile: pasting now would send that to Claude
                self._fail("The clipboard changed before pasting, so nothing was pasted.",
                           on_clipboard=False)
                return
            press(VK_CONTROL, ord("V"))
            log.info("pasted screenshot into a new chat (draft: %d chars)", len(self.draft))
        if self.send:  # the pasted image needs a moment to attach
            QTimer.singleShot(500 if self.has_image else 100, lambda: self._send(gen))
            return
        self.active = False
        self.done.emit(True, "")

    def _send(self, gen: int) -> None:
        if not self.active or gen != self.gen:
            return
        self.active = False
        if not self._guard():  # never press Enter anywhere but Claude's chat box
            self._fail("Focus left Claude's chat box before sending.")
            return
        press(VK_RETURN)
        log.info("sent the question to Claude Desktop")
        self.done.emit(True, "")

    def _fail(self, why: str, on_clipboard: bool = True) -> None:
        self.active = False
        log.warning("delivery failed: %s", why)
        where = " The screenshot is on your clipboard." if on_clipboard and self.has_image else ""
        # the answer card's hand-off (send) keeps the question in the card, not the pop-up
        extra = " Your text is still in the pop-up." if self.draft and not self.send else ""
        self.done.emit(False, f"{why}{where}{extra}")

"""Global hotkeys on X11 (XGrabKey), for the answer card's own combos (D6). A Wayland desktop
lets no app grab keys: there `QuickEntryPlus --ask` from a desktop shortcut does the job, and
this class grabs nothing.

It uses its own Xlib connection, read whenever it has events (QSocketNotifier), so it needs
nothing from Qt's platform plugin. The actions it triggers send no keys, so unlike Windows'
hotkeys it fires on key-down without waiting for the modifiers to be released.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os

from PySide6.QtCore import QObject, QSocketNotifier, Signal

from ..hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, parse

log = logging.getLogger(__name__)
KEY_PRESS, KEY_RELEASE = 2, 3
SHIFT, LOCK, CONTROL, MOD1, MOD2, MOD4 = 1, 2, 4, 8, 16, 64  # Mod1 is Alt, Mod2 NumLock, Mod4 Super
X_MODS = {MOD_SHIFT: SHIFT, MOD_CONTROL: CONTROL, MOD_ALT: MOD1, MOD_WIN: MOD4}
GRAB_MODE_ASYNC = 1
# Caps Lock and Num Lock change the state too: a grab is made for each of their combinations
LOCKS = (0, LOCK, MOD2, LOCK | MOD2)


def keysym(vk: int) -> int:
    """hotkeys.parse's key code (a Windows virtual key) as an X keysym."""
    if 0x41 <= vk <= 0x5A:  # A-Z: X grabs the lower-case keysym
        return vk + 0x20
    if 0x30 <= vk <= 0x39 or vk == 0x20:  # 0-9, Space
        return vk
    if 0x70 <= vk <= 0x87:  # F1-F24
        return 0xFFBE + vk - 0x70
    return {0x09: 0xFF09, 0x0D: 0xFF0D}[vk]  # Tab, Return


def x_mods(mods: int) -> int:
    return sum(x for m, x in X_MODS.items() if mods & m)


class XKeyEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("serial", ctypes.c_ulong), ("send_event", ctypes.c_int),
                ("display", ctypes.c_void_p), ("window", ctypes.c_ulong),
                ("root", ctypes.c_ulong), ("subwindow", ctypes.c_ulong),
                ("time", ctypes.c_ulong), ("x", ctypes.c_int), ("y", ctypes.c_int),
                ("x_root", ctypes.c_int), ("y_root", ctypes.c_int), ("state", ctypes.c_uint),
                ("keycode", ctypes.c_uint), ("same_screen", ctypes.c_int)]


class XEvent(ctypes.Union):
    _fields_ = [("type", ctypes.c_int), ("xkey", XKeyEvent), ("pad", ctypes.c_long * 24)]


class XErrorEvent(ctypes.Structure):
    _fields_ = [("type", ctypes.c_int), ("display", ctypes.c_void_p),
                ("resourceid", ctypes.c_ulong), ("serial", ctypes.c_ulong),
                ("error_code", ctypes.c_ubyte), ("request_code", ctypes.c_ubyte),
                ("minor_code", ctypes.c_ubyte)]


ERROR_HANDLER = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.POINTER(XErrorEvent))
_errors: list[int] = []


@ERROR_HANDLER
def _on_error(_display, event):
    _errors.append(event.contents.error_code)  # BadAccess (10): another app holds the combo
    return 0


def _xlib():
    name = ctypes.util.find_library("X11")
    if not name:
        return None
    x = ctypes.CDLL(name)
    x.XOpenDisplay.restype = ctypes.c_void_p
    x.XOpenDisplay.argtypes = [ctypes.c_char_p]
    for f in ("XDefaultRootWindow",):
        getattr(x, f).restype = ctypes.c_ulong
        getattr(x, f).argtypes = [ctypes.c_void_p]
    x.XKeysymToKeycode.restype = ctypes.c_ubyte
    x.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x.XGrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong,
                           ctypes.c_int, ctypes.c_int, ctypes.c_int]
    x.XUngrabKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ulong]
    for f in ("XSync",):
        getattr(x, f).argtypes = [ctypes.c_void_p, ctypes.c_int]
    for f in ("XPending", "XConnectionNumber", "XFlush", "XCloseDisplay"):
        getattr(x, f).argtypes = [ctypes.c_void_p]
    x.XNextEvent.argtypes = [ctypes.c_void_p, ctypes.POINTER(XEvent)]
    x.XkbSetDetectableAutoRepeat.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    x.XSetErrorHandler.argtypes = [ERROR_HANDLER]
    x.XSetErrorHandler.restype = ERROR_HANDLER
    return x


class GlobalHotkeys(QObject):
    """The same interface as hotkeys.Hotkeys: {action: "Ctrl+Alt+Shift+Space"}, triggered(action)
    on a press, conflict(combo) for one another app already grabbed."""

    triggered = Signal(str)
    conflict = Signal(str)

    def __init__(self, _hwnd=0, bindings: dict[str, str] | None = None):
        super().__init__()
        self.active = False
        self.grabs: dict[tuple[int, int], str] = {}  # (keycode, X modifiers) -> action
        self.bindings: dict[str, str] = {}
        self.down: set[int] = set()  # keycodes held: a held key's repeats fire nothing
        self.x = self.display = self.notifier = None
        if os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"):
            self.x = _xlib()
            self.display = self.x.XOpenDisplay(None) if self.x else None
        if not self.display:
            log.info("no X11 session: the card's hotkey comes from a desktop shortcut (--ask)")
            self.set_bindings(bindings or {})
            return
        self.root = self.x.XDefaultRootWindow(self.display)
        self.x.XkbSetDetectableAutoRepeat(self.display, 1, None)
        self.notifier = QSocketNotifier(self.x.XConnectionNumber(self.display),
                                        QSocketNotifier.Type.Read, self)
        self.notifier.activated.connect(self._read)
        self.set_bindings(bindings or {})

    def set_bindings(self, bindings: dict[str, str]) -> None:
        was_active = self.active
        if was_active:
            self.disable()
        self.bindings = {name: combo for name, combo in bindings.items() if combo}
        if was_active:
            self.enable()

    def enable(self) -> None:
        if self.active or not self.display:
            return
        self.active = True
        for name, combo in self.bindings.items():
            mods, vk = parse(combo)
            code = self.x.XKeysymToKeycode(self.display, keysym(vk))
            if not code:
                log.warning("no key for %s on this keyboard", combo)
                continue
            _errors.clear()
            previous = self.x.XSetErrorHandler(_on_error)
            for lock in LOCKS:
                self.x.XGrabKey(self.display, code, x_mods(mods) | lock, self.root, 0,
                                GRAB_MODE_ASYNC, GRAB_MODE_ASYNC)
            self.x.XSync(self.display, 0)  # grab errors arrive now
            self.x.XSetErrorHandler(previous)
            if _errors:
                self._ungrab(code, x_mods(mods))
                log.warning("couldn't grab %s for %s: another app has it", combo, name)
                self.conflict.emit(combo)
            else:
                self.grabs[(code, x_mods(mods))] = name

    def disable(self) -> None:
        if not self.active:
            return
        self.active = False
        for code, mods in self.grabs:
            self._ungrab(code, mods)
        self.grabs.clear()
        self.x.XFlush(self.display)

    def _ungrab(self, code: int, mods: int) -> None:
        for lock in LOCKS:
            self.x.XUngrabKey(self.display, code, mods | lock, self.root)

    def _read(self) -> None:
        event = XEvent()
        while self.x.XPending(self.display):
            self.x.XNextEvent(self.display, ctypes.byref(event))
            key = event.xkey
            if event.type == KEY_RELEASE:
                self.down.discard(key.keycode)
            elif event.type == KEY_PRESS and key.keycode not in self.down:
                self.down.add(key.keycode)
                state = key.state & (SHIFT | CONTROL | MOD1 | MOD4)  # without the locks
                name = self.grabs.get((key.keycode, state))
                if name:
                    self.triggered.emit(name)

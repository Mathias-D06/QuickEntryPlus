"""Guest mode: Duck.ai (DuckDuckGo's private AI chat) in the answer card, for when neither
Claude nor Gemini can answer on this PC (no signed-in CLI); it comes before Local.

The panel is a plain browser view of duck.ai and nothing more: this app never types, clicks,
sends, runs scripts in or reads the page. Questions reach it by paste: the app puts them on the
clipboard and you press Ctrl+V, Enter in Duck.ai's own box (tests/check_no_script.py keeps it
that way). Its data lives in its own profile (%APPDATA%\\QuickEntryPlus\\webprofile), never
shared with your browser; "Clear Guest data" in the tray deletes it.

QtWebEngine (Chromium) is only loaded when the panel is first shown, and unloaded again 10
minutes after it's closed.
"""

from __future__ import annotations

import logging
import os
import shutil
import sys
if sys.platform == "win32":  # (elsewhere the module only has to import: PORTING.md)
    import winreg

import shiboken6
from PySide6.QtCore import QEvent, QObject, QStandardPaths, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QToolButton, QVBoxLayout, QWidget

from .settings import DIR

DUCK_URL = "https://duck.ai/"
PROFILE_DIR = os.path.join(DIR, "webprofile")
CLEAR_MARK = os.path.join(DIR, "webprofile.delete")  # delete the profile at the next start
OWN_HOSTS = ("duck.ai", "duckduckgo.com")  # Duck.ai's own pages (and their subdomains)
SECURE = ("https",)  # the microphone is only ever offered to Duck.ai's own https pages
ERR_ABORTED = -3  # Chromium: a load superseded by another, or that became a download
UNLOAD_AFTER_MS = 10 * 60 * 1000
HINT_MS = 10_000
TEXT, MUTED = "#e8e6e3", "#a6a39b"
log = logging.getLogger(__name__)


def purge_pending() -> None:
    """At start-up, before QtWebEngine runs: finish a "Clear Guest data" that couldn't delete
    the profile folder while Chromium held it."""
    if not os.path.exists(CLEAR_MARK):
        return
    shutil.rmtree(PROFILE_DIR, ignore_errors=True)
    if not os.path.exists(PROFILE_DIR):
        try:
            os.remove(CLEAR_MARK)
        except OSError:
            pass  # (tried again at the next start: never a reason not to start)
        log.info("Guest data deleted")


def own_host(url: QUrl) -> bool:
    if url.scheme() not in ("http", "https"):
        return False
    host = url.host().lower()
    return any(host == h or host.endswith("." + h) for h in OWN_HOSTS)


def mic_blocked_by_windows() -> bool:
    """Windows' privacy switches: microphone access, or desktop apps' access to it, turned off."""
    if sys.platform != "win32":  # macOS and Linux: PORTING.md
        return False  # (macOS asks by itself; Linux has no such switch)
    base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, base), (winreg.HKEY_CURRENT_USER, base),
                      (winreg.HKEY_CURRENT_USER, base + r"\NonPackaged")):
        try:
            with winreg.OpenKey(root, key) as k:
                if str(winreg.QueryValueEx(k, "Value")[0]).lower() == "deny":
                    return True
        except OSError:
            continue
    return False


def _web():
    """QtWebEngine, imported on first use: it starts Chromium, which costs memory and time.
    Duck.ai gets dark by default (prefers-color-scheme); its own theme setting still wins."""
    flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
    if "--force-dark-mode" not in flags:
        os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = (flags + " --force-dark-mode").strip()
    if sys.platform != "win32" and QApplication.instance():  # (there it follows Qt's scheme)
        QApplication.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    from PySide6 import QtWebEngineCore, QtWebEngineWidgets
    return QtWebEngineCore, QtWebEngineWidgets


def _button(text: str, tip: str) -> QToolButton:
    b = QToolButton(text=text)
    b.setToolTip(tip)
    b.setAccessibleName(tip)
    b.setCursor(Qt.CursorShape.PointingHandCursor)
    b.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # keyboard focus stays in the bar or the page
    b.setStyleSheet(f"QToolButton {{ color: {MUTED}; background: transparent; border: none;"
                    f" padding: 2px 6px; font-size: 14px; }}"
                    f"QToolButton:hover {{ color: {TEXT}; }}")
    return b


class _KeyWatch(QObject):
    """Ctrl+V or Enter pressed in the page: the hint has done its job. Only which keys were
    pressed in our own widget is seen, never what's on the page."""

    def __init__(self, panel: "GuestPanel"):
        super().__init__(panel)
        self.panel = panel

    def eventFilter(self, obj, e):
        if e.type() == QEvent.Type.KeyPress:
            paste = e.key() == Qt.Key.Key_V and e.modifiers() & Qt.KeyboardModifier.ControlModifier
            if paste or e.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.panel.hide_hint()
        return False


class GuestPanel(QWidget):
    closed = Signal()               # the header's ✕
    loaded = Signal()               # duck.ai loaded
    failed = Signal(str)            # duck.ai (not some other site) couldn't load: why
    icon_changed = Signal(QIcon)    # the site's own icon, for the logo
    mic_requested = Signal(object)  # a QWebEnginePermission: the app asks you, then answers
    message = Signal(str)           # for a toast: a download saved (or refused)

    def __init__(self, links=lambda: "panel"):
        super().__init__()
        self.links = links  # settings["guest_links"]: panel | browser
        self.profile = None
        self.view = None
        self.ready = False        # duck.ai has loaded (since the view was made)
        self.focus_on_load = False  # a question is on the clipboard: focus the page once loaded
        col = QVBoxLayout(self)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(6)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(4)
        self.icon = QLabel()
        self.icon.setFixedSize(16, 16)
        head.addWidget(self.icon)
        badge = QLabel("Guest · Duck.ai")
        badge.setStyleSheet(f"color: {MUTED}; border: 1px solid rgba(255,255,255,30);"
                            f" border-radius: 9px; padding: 1px 8px; font-size: 11px;")
        head.addWidget(badge)
        head.addStretch(1)
        self.back = _button("‹", "Back")
        self.reload_button = _button("↻", "Reload")
        self.close_button = _button("✕", "Close Duck.ai")
        self.back.clicked.connect(lambda: self.view and self.view.back())
        self.reload_button.clicked.connect(self.reload)
        self.close_button.clicked.connect(self.closed.emit)
        for b in (self.back, self.reload_button, self.close_button):
            head.addWidget(b)
        col.addLayout(head)

        # once: where your questions go
        self.note = QWidget()
        row = QHBoxLayout(self.note)
        row.setContentsMargins(0, 0, 0, 0)
        text = QLabel("Guest mode uses Duck.ai by DuckDuckGo: questions you send go to its AI "
                      "chat.")
        text.setWordWrap(True)
        text.setStyleSheet(f"color: {MUTED}; font-size: 12px;")
        row.addWidget(text, 1)
        ok = _button("✕", "Got it")
        ok.clicked.connect(self.note.hide)
        row.addWidget(ok)
        self.note.hide()
        col.addWidget(self.note)

        # duck.ai didn't load: one line and Retry, instead of Chromium's error page
        self.error = QWidget()
        row = QHBoxLayout(self.error)
        row.setContentsMargins(0, 8, 0, 8)
        self.error_text = QLabel()
        self.error_text.setTextFormat(Qt.TextFormat.PlainText)
        self.error_text.setStyleSheet(f"color: {TEXT}; font-size: 13px;")
        row.addWidget(self.error_text, 1)
        retry = QToolButton(text="Retry")
        retry.setCursor(Qt.CursorShape.PointingHandCursor)
        retry.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # (focus here would swallow Esc)
        retry.setStyleSheet(f"QToolButton {{ color: {TEXT}; background: rgba(255,255,255,14);"
                            f" border: 1px solid rgba(255,255,255,22); border-radius: 8px;"
                            f" padding: 4px 12px; font-size: 12px; }}"
                            f"QToolButton:hover {{ background: rgba(255,255,255,28); }}")
        retry.clicked.connect(self.reload)
        row.addWidget(retry)
        self.error.hide()
        col.addWidget(self.error)

        self.area = QVBoxLayout()  # the web view goes here once made
        self.area.setContentsMargins(0, 0, 0, 0)
        col.addLayout(self.area, 1)

        self.hint = QLabel("Ctrl+V, Enter", self)
        self.hint.setStyleSheet("color: #ffffff; background: rgba(222,88,51,230);"
                                " border-radius: 11px; padding: 4px 12px; font-size: 12px;")
        self.hint.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # clicks pass
        self.hint.hide()
        self.hint_timer = QTimer(self, singleShot=True, interval=HINT_MS)
        self.hint_timer.timeout.connect(self.hide_hint)
        self.unload_timer = QTimer(self, singleShot=True, interval=UNLOAD_AFTER_MS)
        self.unload_timer.timeout.connect(self.unload)
        self.delete_timer = QTimer(self, singleShot=True, interval=1500)  # Clear Guest data
        self.delete_timer.timeout.connect(self._delete_folder)
        self.keys = _KeyWatch(self)

    # --- the web view -------------------------------------------------------------------------

    def ensure_view(self) -> None:
        """Make the profile and the view (first use, or after unloading), and load duck.ai;
        after a failed load or a crash, load it again."""
        self.unload_timer.stop()
        if self.view is not None:
            if not self.error.isHidden():
                self.reload()
            return
        core, widgets = _web()
        cleared = os.path.exists(CLEAR_MARK)  # its folder couldn't be deleted yet
        if self.profile is not None and self.profile.isOffTheRecord() and not cleared:
            self.profile.deleteLater()  # (after the old page) the folder's gone: back on disk
            self.profile = None
        if self.profile is None:
            if cleared:  # nothing old is shown until the folder's deleted (at the next start)
                self.profile = core.QWebEngineProfile(self)
            else:
                self.profile = core.QWebEngineProfile("QuickEntryPlusGuest", self)
                self.profile.setPersistentStoragePath(PROFILE_DIR)
                self.profile.setCachePath(os.path.join(PROFILE_DIR, "cache"))
                self.profile.setPersistentCookiesPolicy(
                    core.QWebEngineProfile.PersistentCookiesPolicy.ForcePersistentCookies)
                self.profile.setPersistentPermissionsPolicy(
                    core.QWebEngineProfile.PersistentPermissionsPolicy.StoreOnDisk)
            self.profile.downloadRequested.connect(self._download)
        self.view = widgets.QWebEngineView()
        page = _page_class(core)(self.profile, self.view, self)
        page.setBackgroundColor(QColor("#2a2624"))
        s = page.settings()
        attr = core.QWebEngineSettings.WebAttribute
        s.setAttribute(attr.ForceDarkMode, False)  # Duck.ai's own theme setting wins
        s.setAttribute(attr.JavascriptCanAccessClipboard, False)  # Ctrl+V still pastes
        s.setAttribute(attr.JavascriptCanPaste, False)
        s.setAttribute(attr.LocalContentCanAccessRemoteUrls, False)
        self.view.setPage(page)
        # only the current page counts: one being unloaded can still report a finished load
        page.loadingChanged.connect(lambda info: self._loading(info) if self._current(page)
                                    else None)
        page.iconChanged.connect(lambda icon: self._icon(icon) if self._current(page) else None)
        page.permissionRequested.connect(
            lambda p: self._permission(p) if self._current(page) else p.deny())
        page.renderProcessTerminated.connect(lambda *_: self._crashed() if self._current(page)
                                             else None)
        self.area.addWidget(self.view)
        self.ready = False
        self.view.load(QUrl(DUCK_URL))
        log.info("Guest panel: loading Duck.ai")

    def unload(self, now: bool = False) -> None:
        """Free Chromium's memory: the page goes (Duck.ai keeps its chats in the profile).
        now: at quit, deleted at once (the event loop is ending), and the profile after it."""
        self.unload_timer.stop()
        self.hide_hint()
        self.focus_on_load = False
        view, self.view, self.ready = self.view, None, False
        if view is not None:
            self.area.removeWidget(view)
            view.hide()
            view.setParent(None)
            if now:
                shiboken6.delete(view)  # its page with it, before the profile
            else:
                view.deleteLater()  # its page with it
            log.info("Guest panel unloaded")
        if now and self.profile is not None:
            shiboken6.delete(self.profile)
            self.profile = None

    def start_unload(self) -> None:
        """Closed: unloaded 10 minutes from now, unless it's opened again first."""
        if self.view is not None:
            self.unload_timer.start()

    def home(self) -> None:
        """New: Duck.ai's start page."""
        self.error.hide()
        if self.view is None:
            self.ensure_view()
        else:
            self.view.show()
            self.view.load(QUrl(DUCK_URL))

    def reload(self) -> None:
        self.error.hide()
        if self.view is None:
            self.ensure_view()
            return
        self.view.show()
        if self.ready:
            self.view.reload()
        else:  # it never loaded: start again from duck.ai
            self.view.load(QUrl(DUCK_URL))

    def show_note(self) -> None:
        self.note.show()

    def focus_page(self) -> None:
        if self.view is not None:
            self.view.setFocus(Qt.FocusReason.OtherFocusReason)
            proxy = self.view.focusProxy()
            if proxy is not None:
                proxy.removeEventFilter(self.keys)
                proxy.installEventFilter(self.keys)

    def prompt_paste(self) -> None:
        """A question is on the clipboard: focus the page and show "Ctrl+V, Enter". While it
        loads, both wait for it (the hint's 10 seconds start once it's there)."""
        self.hint.adjustSize()
        self.hint.show()
        self.hint.raise_()
        self._place_hint()
        self.hint_timer.stop()
        if self.ready:
            self.focus_page()
            self.hint_timer.start()
        else:
            self.focus_on_load = True

    def hide_hint(self) -> None:
        self.hint_timer.stop()
        self.hint.hide()
        self.focus_on_load = False

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._place_hint()

    def _place_hint(self) -> None:
        self.hint.move((self.width() - self.hint.width()) // 2,
                       self.height() - self.hint.height() - 14)

    def has_focus_inside(self) -> bool:
        """The keyboard is in Duck.ai's page (not in the panel's own buttons)."""
        w = QApplication.focusWidget()
        view = self.view
        return bool(w and view is not None and view.isVisible()
                    and (w is view or view.isAncestorOf(w)))

    # --- what the page does ------------------------------------------------------------------

    def _current(self, page) -> bool:
        return self.view is not None and self.view.page() is page

    def _icon(self, icon) -> None:
        """Duck.ai's own icon only: another site's never becomes the logo."""
        if icon.isNull() or self.view is None or not own_host(self.view.url()):
            return
        self.icon.setPixmap(icon.pixmap(16, 16))
        self.icon_changed.emit(icon)

    def _loading(self, info) -> None:
        core, _ = _web()
        status = info.status()
        if status == core.QWebEngineLoadingInfo.LoadStatus.LoadSucceededStatus:
            if info.isErrorPage():  # (Chromium's error page "loads" too)
                return
            self.error.hide()  # any page that loads: back from an error
            if self.view is not None:
                self.view.show()
            if own_host(info.url()):
                self.ready = True
                if self.focus_on_load:
                    self.focus_on_load = False
                    self.focus_page()  # its text box exists now
                    if not self.hint.isHidden():
                        self.hint_timer.start()
                self.loaded.emit()
        elif status == core.QWebEngineLoadingInfo.LoadStatus.LoadFailedStatus:
            if info.errorCode() == ERR_ABORTED:
                return
            # never another site's address in the log: which sites you visit stays yours
            log.warning("Guest panel: %s didn't load: %s",
                        "Duck.ai" if own_host(info.url()) else "a page", info.errorString())
            if own_host(info.url()) or not self.ready:
                self.ready = False
                self._show_error("Duck.ai couldn't load (offline or blocked).")
                self.failed.emit(info.errorString() or "couldn't load")
            else:
                self._show_error("That page couldn't load.")

    def _crashed(self) -> None:
        self.ready = False  # the next question loads it again
        self._show_error("Duck.ai stopped unexpectedly.")
        self.failed.emit("its page stopped")

    def _show_error(self, text: str) -> None:
        self.error_text.setText(text)
        self.error.show()
        self.hide_hint()
        if self.view is not None:
            self.view.hide()  # not Chromium's error page

    def _permission(self, permission) -> None:
        core, _ = _web()
        kind = permission.permissionType()
        origin = permission.origin()
        if (kind == core.QWebEnginePermission.PermissionType.MediaAudioCapture
                and origin.scheme() in SECURE and own_host(origin)):
            self.mic_requested.emit(permission)  # asked once: the answer is stored on disk
            return
        log.info("Guest panel: refused %s for %s", kind.name,
                 "Duck.ai" if own_host(origin) else "another site")
        permission.deny()

    def _download(self, request) -> None:
        """Duck.ai's own downloads (images it made) go to Downloads; another site's aren't
        saved (open that site in your browser for it)."""
        page = request.page()
        # the file's own address too: a link to another site that turns out to be a download
        # never leaves Duck.ai's page, so page.url() alone would let it through
        source = request.url()
        if (page is None or not own_host(page.url())
                or not (own_host(source) or source.scheme() in ("blob", "data"))):
            log.info("Guest panel: refused a download from another site")
            request.cancel()
            self.message.emit("Downloads only come from Duck.ai here: open that site in your "
                              "browser to download from it.")
            return
        folder = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DownloadLocation)
        request.setDownloadDirectory(folder)
        request.accept()
        request.isFinishedChanged.connect(lambda: self._downloaded(request))

    def _downloaded(self, request) -> None:
        core, _ = _web()
        if request.state() == core.QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            self.message.emit("Saved to " + os.path.join(request.downloadDirectory(),
                                                         request.downloadFileName()))

    def open_outside(self, url: QUrl) -> None:
        log.info("Guest panel: a link opened in the browser")
        QDesktopServices.openUrl(url)

    # --- Clear Guest data ----------------------------------------------------------------------

    def clear_data(self) -> None:
        """Cookies, cache, history, permissions and Duck.ai's own saved data: all of it. The
        folder is deleted as soon as Chromium lets go of it, else at the next start."""
        self.unload()
        self.note.hide()
        self.error.hide()
        self.icon.clear()
        profile, self.profile = self.profile, None
        try:
            with open(CLEAR_MARK, "w"):
                pass
        except OSError as e:
            log.warning("couldn't mark the Guest data for deletion: %s", e)
        if profile is not None:
            profile.cookieStore().deleteAllCookies()
            profile.clearHttpCache()
            profile.clearAllVisitedLinks()
            for permission in profile.listAllPermissions():
                permission.reset()
            profile.deleteLater()  # after the page (deleted first, above)
        # until the folder's gone (CLEAR_MARK), nothing old is loaded again (ensure_view)
        self.delete_timer.start()  # one owned timer: clearing twice deletes once

    def _delete_folder(self) -> None:
        if self.profile is not None and not self.profile.isOffTheRecord():
            return  # (a profile on disk is in use again: never delete under it)
        shutil.rmtree(PROFILE_DIR, ignore_errors=True)
        if not os.path.exists(PROFILE_DIR):
            try:
                os.remove(CLEAR_MARK)
            except OSError:
                pass
            log.info("Guest data deleted")
        else:
            log.info("Guest data: the folder is deleted at the next start")


_PAGE = None


def _page_class(core):
    """The page: links and pop-ups stay in the panel (or go to your browser, by setting)."""
    global _PAGE
    if _PAGE is not None:
        return _PAGE

    class Page(core.QWebEnginePage):
        def __init__(self, profile, view, panel: GuestPanel):
            super().__init__(profile, view)
            self.panel = panel
            self.catchers: set = set()  # "browser"-mode pop-ups, kept until they're done

        def acceptNavigationRequest(self, url, kind, main_frame):
            if url.scheme() not in ("http", "https", "about", "data", "blob"):
                log.info("Guest panel: refused a %s: link", url.scheme())
                return False  # no file:, mailto:, or apps' own protocols
            clicked = kind == core.QWebEnginePage.NavigationType.NavigationTypeLinkClicked
            if (main_frame and clicked and self.panel.links() == "browser"
                    and url.scheme() in ("http", "https") and not own_host(url)):
                self.panel.open_outside(url)
                return False
            return True

        def createWindow(self, _kind):
            if self.panel.links() != "browser":
                return self  # pop-ups and target=_blank: here, and Back returns
            catcher = _Catcher(self.profile(), self)
            self.catchers.add(catcher)
            return catcher

    class _Catcher(core.QWebEnginePage):
        """A new window, in "browser" mode: its first real address goes to your browser
        (Duck.ai's own pages to the panel), and it's gone. One that never gets an address is
        dropped after a few seconds."""

        def __init__(self, profile, page):
            super().__init__(profile, page)
            self.page = page
            QTimer.singleShot(5000, self.done)

        def acceptNavigationRequest(self, url, kind, main_frame):
            if url.scheme() in ("about", "blob", "data"):
                return True  # (a pop-up starts at about:blank, then goes somewhere)
            if own_host(url):
                self.page.setUrl(url)
            elif url.scheme() in ("http", "https"):
                self.page.panel.open_outside(url)
            self.done()
            return False

        def done(self) -> None:
            # (the 5-second timer can fire after the panel unloaded and deleted this page)
            if shiboken6.isValid(self) and self in self.page.catchers:
                self.page.catchers.discard(self)
                self.deleteLater()

    _PAGE = Page
    return Page

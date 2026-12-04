"""Import before making an App in a self-check: every file the app keeps in
%APPDATA%\\QuickEntryPlus (settings, Recent, the bar's positions, screenshots waiting to be sent,
Guest mode's profile) goes to a temporary folder instead, and the clipboard is put back at exit.
So a check never reads your settings, deletes your pending screenshots or loses your clipboard.
Use settings_file() for the App's settings: App(settings_file()).
"""

import atexit
import os
import sys
import tempfile

from qeplus import app as qapp
from qeplus import askbar, claude_cli, guest, sessions, settings
from qeplus.win import restore_clipboard, snapshot_clipboard

TMP = tempfile.mkdtemp(prefix="qeplus-check-")
claude_cli.WORKSPACE = os.path.join(TMP, "workspace")
claude_cli.ATTACHMENTS = qapp.ATTACHMENTS = os.path.join(claude_cli.WORKSPACE, "attachments")
os.makedirs(claude_cli.ATTACHMENTS)
qapp.STATE = os.path.join(TMP, "state.json")
askbar.POSITIONS = os.path.join(TMP, "positions.json")
sessions.PATH = os.path.join(TMP, "sessions.json")
guest.PROFILE_DIR = os.path.join(TMP, "webprofile")
guest.CLEAR_MARK = os.path.join(TMP, "webprofile.delete")

# shortcut: off Windows the clipboard isn't saved and put back (CI has nobody's clipboard);
# add a Qt-based snapshot if these checks are run by hand on a desktop you use
_clipboard = snapshot_clipboard() if sys.platform == "win32" else None
if _clipboard is not None:
    atexit.register(restore_clipboard, _clipboard)


def settings_file() -> settings.Settings:
    """Defaults, in the temporary folder (the check changes .values as it needs)."""
    return settings.Settings(os.path.join(TMP, "settings.json"))

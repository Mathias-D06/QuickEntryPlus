"""Fails if Quick Entry Plus could script Duck.ai's page or read what's on it. Guest mode is a
plain browser view: questions get there by paste, and you send them yourself. So nowhere in the
app's code:
- no JavaScript run in a page, no user scripts, no web channel, no console messages read,
- no page content read (toHtml/toPlainText on a page, find-in-page, printing, editing actions),
- and in qeplus/guest.py: no synthetic input at all (no key or mouse events sent, nothing from
  win.py's press/type_text), and the page can't touch the clipboard by itself.
(app.py does import press/type_text: they type into Claude's own pop-up, never the page.)
Run: .venv\\Scripts\\python tests\\check_no_script.py
"""

import ast
import glob
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CODE = glob.glob(os.path.join(ROOT, "qeplus", "*.py")) + [os.path.join(ROOT, "run.py")]
BANNED_CALLS = {"runJavaScript", "toHtml", "toPlainText", "setWebChannel", "webChannel",
                "scripts", "findText", "triggerAction", "printToPdf", "print", "save",
                "selectedText", "hasSelection", "action", "pageAction"}  # (a page's QAction)
PAGE_ONLY = {"print", "save", "action", "pageAction"}  # print(), QImage.save elsewhere aren't
BANNED_NAMES = {"QWebEngineScript", "QWebEngineScriptCollection", "QWebChannel"}
BANNED_METHODS = {"javaScriptConsoleMessage"}
# (file, name): the answer card's own QTextDocument, not a web page
ALLOWED = {("askbar.py", "toHtml")}
GUEST_INPUT = {"sendEvent", "postEvent", "press", "type_text", "SendInput", "keybd_event",
               "mouse_event"}
NO_CLIPBOARD = {"JavascriptCanAccessClipboard", "JavascriptCanPaste"}  # set to False in guest.py


def check(name: str, source: str) -> list[str]:
    """Every rule broken in one file's source."""
    problems = []
    for node in ast.walk(ast.parse(source, name)):
        where = f"{name}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Attribute) and node.attr in BANNED_CALLS \
                and (name, node.attr) not in ALLOWED:
            if not (node.attr in PAGE_ONLY and name != "guest.py"):
                problems.append(f"{where}: .{node.attr}")
        if isinstance(node, ast.Name) and node.id in BANNED_NAMES:
            problems.append(f"{where}: {node.id}")
        if isinstance(node, (ast.ImportFrom, ast.Import)):
            for alias in node.names:
                if alias.name.split(".")[-1] in BANNED_NAMES:
                    problems.append(f"{where}: imports {alias.name}")
        if isinstance(node, ast.FunctionDef) and node.name in BANNED_METHODS:
            problems.append(f"{where}: reads the page's {node.name}")
        if name == "guest.py":
            if isinstance(node, ast.Attribute) and node.attr in GUEST_INPUT:
                problems.append(f"{where}: sends input (.{node.attr})")
            if isinstance(node, ast.Name) and node.id in GUEST_INPUT:
                problems.append(f"{where}: sends input ({node.id})")
            if isinstance(node, ast.ImportFrom) and (node.module or "").endswith("win"):
                problems.append(f"{where}: imports win.py (key presses)")
    if name == "guest.py":
        problems += [f"guest.py: the page must not reach the clipboard ({s} set to False)"
                     for s in NO_CLIPBOARD - _set_false(source)]
    return problems


def _set_false(source: str) -> set[str]:
    """Settings turned off in code (not comments): calls like setAttribute(attr.X, False)."""
    off = set()
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                and node.func.attr == "setAttribute" and len(node.args) == 2
                and isinstance(node.args[0], ast.Attribute)
                and isinstance(node.args[1], ast.Constant) and node.args[1].value is False):
            off.add(node.args[0].attr)
    return off


# the checker itself catches every rule (a planted violation each), and lets the allowed through
CLEAN_GUEST = "s.setAttribute(a.JavascriptCanAccessClipboard, False)\n" \
              "s.setAttribute(a.JavascriptCanPaste, False)\n"
for name, sample in (("app.py", "page.runJavaScript('x')"), ("app.py", "view.findText('x')"),
                     ("app.py", "from PySide6.QtWebChannel import QWebChannel"),
                     ("app.py", "x = QWebEngineScript()"),
                     ("app.py", "def javaScriptConsoleMessage(self): pass"),
                     ("guest.py", CLEAN_GUEST + "view.pageAction(1)"),
                     ("guest.py", CLEAN_GUEST + "QApplication.sendEvent(view, e)"),
                     ("guest.py", CLEAN_GUEST + "type_text('x')"),
                     ("guest.py", CLEAN_GUEST + "from .win import press"),
                     ("guest.py", "# s.setAttribute(a.JavascriptCanAccessClipboard, False)\n"
                                  "s.setAttribute(a.JavascriptCanPaste, False)\n")):
    assert check(name, sample), f"the check missed: {sample!r} in {name}"
assert not check("guest.py", CLEAN_GUEST), check("guest.py", CLEAN_GUEST)
assert not check("askbar.py", "doc.toHtml()\nimg.save('x.png')")  # the card's own document

problems = []
for path in CODE:
    problems += check(os.path.basename(path), open(path, encoding="utf-8").read())
if problems:
    print("Duck.ai's page could be scripted or read:\n  " + "\n  ".join(problems))
    sys.exit(1)
print("no scripting or reading of the Guest page: all checks passed")

"""Fails if Quick Entry Plus could script Duck.ai's page or read what's on it. Guest mode is a
plain browser view: questions get there by paste, and you send them yourself. So nowhere in the
app's code:
- no JavaScript run in a page, no user scripts, no web channel, no console messages read,
- no page content read (toHtml/toPlainText on a page, find-in-page, printing, editing actions),
- and in qeplus/guest.py: no synthetic input at all (no key or mouse events sent, nothing from
  win.py's press/type_text), and the page can't touch the clipboard by itself.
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
                "selectedText", "hasSelection", "action", "pageAction"}  # (a page's QAction to trigger)
BANNED_NAMES = {"QWebEngineScript", "QWebEngineScriptCollection", "QWebChannel"}
BANNED_METHODS = {"javaScriptConsoleMessage"}
# (file, name): the answer card's own QTextDocument, not a web page
ALLOWED = {("askbar.py", "toHtml")}
GUEST_INPUT = {"sendEvent", "postEvent", "press", "type_text", "SendInput", "keybd_event",
               "mouse_event"}

problems = []
for path in CODE:
    name = os.path.basename(path)
    tree = ast.parse(open(path, encoding="utf-8").read(), path)
    for node in ast.walk(tree):
        where = f"{name}:{getattr(node, 'lineno', '?')}"
        if isinstance(node, ast.Attribute) and node.attr in BANNED_CALLS \
                and (name, node.attr) not in ALLOWED:
            if node.attr in ("print", "save", "action", "pageAction") and name != "guest.py":
                continue  # (print(), QImage.save and the like elsewhere aren't a page's)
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

guest_code = open(os.path.join(ROOT, "qeplus", "guest.py"), encoding="utf-8").read()
for setting in ("JavascriptCanAccessClipboard, False", "JavascriptCanPaste, False"):
    if setting not in guest_code:
        problems.append(f"guest.py: the page must not reach the clipboard ({setting})")

# the check itself catches what it should
sample = ast.parse("page.runJavaScript('x')\nfrom PySide6.QtWebChannel import QWebChannel\n")
assert any(isinstance(n, ast.Attribute) and n.attr == "runJavaScript" for n in ast.walk(sample))

if problems:
    print("Duck.ai's page could be scripted or read:\n  " + "\n  ".join(problems))
    sys.exit(1)
print("no scripting or reading of the Guest page: all checks passed")

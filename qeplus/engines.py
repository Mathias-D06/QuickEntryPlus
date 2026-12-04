"""Which engines can answer on this PC, and which one to use when the chosen one can't.

Answering engines (in the card): Claude (Claude Code, claude.ai sign-in), Gemini (agy, Google
sign-in) and Local (Ollama, optional). Hand-offs (the question leaves the card): Claude Desktop,
then the browser. All checks are non-interactive commands run off the Qt thread, with no keys in
their environment; results are cached and re-checked when the bar opens if anything was missing.
"""

from __future__ import annotations

import glob
import logging
import os
import shutil
import subprocess
import sys
import threading

from PySide6.QtCore import QObject, Signal

from . import claude_cli
from .platform import native
from .agy_cli import find_agy
from .claude_cli import account_problem, auth_status, cli_env, find_cli

ANSWERING = ("claude", "gemini", "local")   # the logo's cycle, in this order
# the question leaves the card's own answers: Duck.ai's panel (Guest mode, by paste), then
# Claude Desktop, then the browser
HANDOFFS = ("duck", "desktop", "browser")
# when your choice can't answer: Claude, Gemini, Duck.ai, Local, Claude Desktop, the browser
FALLBACK = ("claude", "gemini", "duck", "local", "desktop", "browser")
NAMES = {"claude": "Claude", "gemini": "Gemini", "local": "Local", "duck": "Duck.ai",
         "desktop": "Claude Desktop", "browser": "the browser"}
LOCAL_MODEL = "gemma3:4b"  # ~3 GB, runs on a laptop CPU or GPU, reads screenshots
# before a check has finished: try the CLIs (a failure then falls back), but never Local; Duck.ai
# is set by the app (guest_mode, and whether duck.ai loads)
UNCHECKED = {"claude": True, "gemini": True, "local": False, "duck": True, "desktop": True,
             "browser": True}
log = logging.getLogger(__name__)


def find_ollama() -> str | None:
    if sys.platform != "win32":  # macOS and Linux: PORTING.md
        return native.which("ollama")
    on_path = shutil.which("ollama.exe")
    if on_path:
        return on_path
    local = os.environ.get("LOCALAPPDATA", "")
    default = os.path.join(local, "Programs", "Ollama", "ollama.exe") if local else ""
    return default if default and os.path.isfile(default) else None


def _run(args: list[str], timeout: float = 30) -> subprocess.CompletedProcess:
    """A check command, in the kill-on-close job: quitting mid-check leaves nothing behind."""
    proc = subprocess.Popen(args, env=cli_env(), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, encoding="utf-8", errors="replace",
                            **claude_cli.SPAWN)
    try:
        claude_cli._contain(proc)
        out, err = proc.communicate(timeout=timeout)
    except BaseException:
        proc.kill()
        proc.communicate()
        raise
    return subprocess.CompletedProcess(args, proc.returncode, out, err)


def check_claude() -> tuple[bool, str]:
    cli = find_cli()
    if cli is None:
        return False, "Claude Code isn't installed"
    status = auth_status(cli)
    if not account_problem(status, cli):
        return True, ""
    if status.get("loggedIn"):  # Console, Bedrock or Vertex: would be billed as API use
        return False, "Claude is signed in, but not with your Claude account"
    return False, "Claude isn't signed in"


def check_gemini() -> tuple[bool, str]:
    agy = find_agy()
    if agy is None:
        return False, "Gemini (agy) isn't installed"
    out = _run([agy, "models"])  # lists models only for a signed-in account
    signed_in = out.returncode == 0 and "gemini-" in out.stdout
    return (True, "") if signed_in else (False, "Gemini isn't signed in")


def local_models(ollama: str) -> list[str] | None:
    """The downloaded models, or None when Ollama isn't running (the list comes from it)."""
    out = _run([ollama, "list"])
    if out.returncode != 0:
        return None
    # NAME  ID  SIZE  MODIFIED; the first line is the header
    return [line.split()[0] for line in out.stdout.splitlines()[1:] if line.strip()]


def has_model(models: list[str], model: str) -> bool:
    """`gemma3:4b` matches gemma3:4b; a name without a tag matches its :latest."""
    want = model if ":" in model else model + ":latest"
    return want in models


def check_local(enabled: bool, model: str) -> tuple[bool, str]:
    if not enabled:
        return False, "Local is off"
    ollama = find_ollama()
    if ollama is None:
        return False, "Ollama isn't installed"
    models = local_models(ollama)
    if models is None:
        return False, "Ollama isn't running (start the Ollama app)"
    if not has_model(models, model):
        return False, f"{model} isn't downloaded"
    return True, ""


def desktop_installed() -> bool:
    if sys.platform != "win32":  # macOS and Linux: PORTING.md
        return native.desktop_installed()
    local = os.environ.get("LOCALAPPDATA", "")
    return bool(local and (glob.glob(os.path.join(local, "Packages", "Claude_*"))  # the MSIX app
                           or os.path.isfile(os.path.join(local, "AnthropicClaude",
                                                          "claude.exe"))))


def choose(selected: str, status: dict[str, tuple[bool, str]]) -> str:
    """The engine to use: the one you chose if it works, else the next that does, in FALLBACK's
    order: Claude, Gemini, Duck.ai, Local, Claude Desktop, then the browser (always there)."""
    order = [selected] + [e for e in FALLBACK if e != selected]
    return next((e for e in order if status.get(e, (UNCHECKED[e], ""))[0]), "browser")


def login_command(engine: str, model: str = LOCAL_MODEL) -> list[str] | None:
    """What a setup button runs in a terminal window: sign in, or download the local model."""
    if engine == "claude":
        cli = find_cli()
        return [cli, "auth", "login"] if cli else None
    if engine == "gemini":
        agy = find_agy()
        return [agy, "acp", "--login"] if agy else None
    if engine == "local":
        ollama = find_ollama()
        return [ollama, "pull", model] if ollama else None
    return None


class Engines(QObject):
    """status[engine] = (available, reason). An unchecked CLI counts as available, so the first
    question isn't held up; a failure then marks it (and the card falls back)."""

    changed = Signal()
    _result = Signal(str, int, bool, str)  # from worker threads

    def __init__(self, local_settings=lambda: (False, LOCAL_MODEL)):
        super().__init__()
        self.local_settings = local_settings
        self.status: dict[str, tuple[bool, str]] = {"browser": (True, "")}
        self.checking: set[str] = set()
        self.gens: dict[str, int] = {}  # a newer check (or mark) makes an older result stale
        self._result.connect(self._set)

    def check(self, *engines: str) -> None:
        """Check these engines (all, given none) now, superseding any check still running."""
        for engine in engines or ANSWERING + ("desktop",):
            gen = self.gens[engine] = self.gens.get(engine, 0) + 1
            self.checking.add(engine)
            local = self.local_settings()  # read here, on the Qt thread: the settings now
            threading.Thread(target=self._work, args=(engine, gen, local), daemon=True).start()

    def check_missing(self) -> None:
        """When the bar opens: only what wasn't available (or was never checked), and isn't
        being checked already."""
        missing = [e for e in ANSWERING + ("desktop",)
                   if not self.status.get(e, (False,))[0] and e not in self.checking]
        if missing:
            self.check(*missing)

    def mark(self, engine: str, reason: str) -> None:
        """An engine failed with a sign-in or not-installed error: unavailable from now on."""
        gen = self.gens[engine] = self.gens.get(engine, 0) + 1
        self._set(engine, gen, False, reason)

    def _work(self, engine: str, gen: int, local: tuple[bool, str]) -> None:
        try:
            if engine == "claude":
                result = check_claude()
            elif engine == "gemini":
                result = check_gemini()
            elif engine == "local":
                result = check_local(*local)
            else:
                result = (desktop_installed(), "Claude Desktop isn't installed")
        except Exception as e:  # a hung or broken CLI counts as unavailable
            log.warning("checking %s failed: %s", engine, e)
            result = (False, f"{NAMES[engine]} couldn't be checked")
        try:
            self._result.emit(engine, gen, result[0], "" if result[0] else result[1])
        except RuntimeError:  # the app quit while this check ran
            pass

    def _set(self, engine: str, gen: int, ok: bool, reason: str) -> None:
        if gen != self.gens.get(engine):
            return  # a newer check or a mark() has the say
        self.checking.discard(engine)
        if self.status.get(engine) != (ok, reason):
            log.info("engine %s: %s", engine, "available" if ok else reason)
        self.status[engine] = (ok, reason)
        self.changed.emit()

    def set_status(self, engine: str, ok: bool, reason: str = "") -> None:
        """For what the app knows itself (Duck.ai: guest_mode, and whether duck.ai loads)."""
        if self.status.get(engine) != (ok, reason):
            self.status[engine] = (ok, reason)
            self.changed.emit()

    def available(self, engine: str) -> bool:
        return self.status.get(engine, (UNCHECKED[engine], ""))[0]

    def reason(self, engine: str) -> str:
        return self.status.get(engine, (True, ""))[1]

    def signed_in_cli(self) -> bool:
        """Claude or Gemini answers in the card (known, not just unchecked)."""
        return any(self.status.get(e, (False,))[0] for e in ("claude", "gemini"))


def open_terminal(args: list[str]) -> subprocess.Popen:
    """A new console window (Windows Terminal hosts it when that's your default terminal),
    running args with no keys in its environment; on an error it stays open until a key is
    pressed, so you can read it. The caller waits for it to close."""
    if sys.platform != "win32":  # macOS and Linux: PORTING.md
        return native.open_terminal(args, cli_env())
    shell = os.environ.get("ComSpec") or "cmd.exe"
    if any('"' in a or "%" in a for a in args):  # (cmd.exe expands %...% even in quotes)
        raise ValueError(f"can't pass {args!r} through cmd.exe safely")
    quoted = " ".join(f'"{a}"' for a in args)  # & | ^ < > stay literal inside quotes
    line = f'"{shell}" /s /c "{quoted} || pause"'
    return subprocess.Popen(line, env=cli_env(), creationflags=subprocess.CREATE_NEW_CONSOLE)

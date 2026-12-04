"""The Local engine: a model on this PC through the Ollama command line (`ollama run`), free and
offline, no key. Off by default (settings: local_engine, ollama_model).

`ollama run` keeps no memory between runs, so every question carries the conversation so far.
The model has no tools: it sees only the text it's given and the screenshots named in it (as
./attachments/... paths, which is how the Ollama CLI takes images). One process per question,
in the same kill-on-close job as the other engines.
"""

from __future__ import annotations

import codecs
import logging
import os
import re
import subprocess
import sys
import threading
import uuid
from collections import deque

if sys.platform == "win32":  # (elsewhere the module only has to import: PORTING.md)
    import pywintypes

from . import claude_cli
from .claude_cli import ClaudeSession, discard_attachment
from .engines import LOCAL_MODEL, find_ollama

BRIEF = ("You are a quick desktop assistant. Answer concisely; the user is in the middle of "
         "other work.")
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
UNFINISHED = re.compile(r"\x1b(\[[0-9;?]*)?$")  # an escape cut off at the end of a chunk
log = logging.getLogger(__name__)


class OllamaSession(ClaudeSession):
    NAME = "Ollama"

    def __init__(self, model=lambda: LOCAL_MODEL):
        super().__init__()
        self.model = model
        self.files: list[str] = []

    def check_account(self) -> None:
        """Nothing to sign in to."""

    def start(self) -> None:
        """No warm process: each question is one `ollama run`."""

    def ask(self, text: str, images: list[str] = ()) -> None:
        cli = find_ollama()
        if cli is None:
            for path in images:
                discard_attachment(path)
            self.failed.emit("Ollama isn't installed, so Local can't answer.")
            return
        self.stop()
        self.cli = cli
        self.session_id = self.session_id or uuid.uuid4().hex  # Recent needs an id
        prompt = [BRIEF]
        if self.fallback:  # no memory of its own: always the conversation so far
            prompt.append("Our conversation so far, for context:\n\n" + self.fallback)
        prompt.append("Question:\n" + text)
        refs = []
        for path in images:  # only real files in our attachments folder, never a link
            inside = os.path.normcase(os.path.realpath(os.path.dirname(path))) == \
                os.path.normcase(os.path.realpath(claude_cli.ATTACHMENTS))
            if not inside or os.path.islink(path) or " " in os.path.basename(path):
                continue
            refs.append("./attachments/" + os.path.basename(path))
        if refs:
            prompt.append("Attached image" + ("s" if len(refs) > 1 else "") + ": "
                          + " ".join(refs))
        os.makedirs(claude_cli.WORKSPACE, exist_ok=True)  # a clean PC: nothing made it yet
        try:
            proc = subprocess.Popen([cli, "run", self.model(), "--nowordwrap"],
                                    cwd=claude_cli.WORKSPACE, env=claude_cli.cli_env(),
                                    stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                    stderr=subprocess.PIPE,
                                    creationflags=subprocess.CREATE_NO_WINDOW)
        except OSError as e:
            log.error("couldn't start Ollama: %s", e)
            for path in images:
                discard_attachment(path)
            self.failed.emit("Couldn't start Ollama. Try again.")
            return
        try:
            claude_cli._contain(proc)
        except (OSError, pywintypes.error) as e:  # never run it outside the kill-on-close job
            log.error("couldn't contain Ollama: %s", e)
            claude_cli._kill(proc)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                pipe.close()
            for path in images:
                discard_attachment(path)
            self.failed.emit("Couldn't start Ollama safely. Try again.")
            return
        self.proc, self.busy, self.files = proc, True, list(images)
        self.gen += 1
        stderr: deque[str] = deque(maxlen=32)
        drain = threading.Thread(target=self._drain, args=(proc, stderr), daemon=True)
        drain.start()
        threading.Thread(target=self._run, daemon=True,
                         args=(proc, self.gen, "\n\n".join(prompt), stderr, drain)).start()

    def _run(self, proc: subprocess.Popen, gen: int, prompt: str, stderr: deque,
             drain: threading.Thread) -> None:
        try:
            proc.stdin.write(prompt.encode("utf-8"))
        except (OSError, ValueError):
            pass  # it exited early (a missing model, say): its error is on stderr
        try:
            proc.stdin.close()
        except (OSError, ValueError):
            pass
        try:
            decode = codecs.getincrementaldecoder("utf-8")(errors="replace")
            tail = ""
            while chunk := proc.stdout.read1(256):
                text = tail + decode.decode(chunk)
                cut = UNFINISHED.search(text)  # keep a split escape for the next chunk
                text, tail = (text[:cut.start()], text[cut.start():]) if cut else (text, "")
                piece = ANSI.sub("", text)
                if piece:
                    self._event.emit(gen, "text", piece)
            last = ANSI.sub("", tail + decode.decode(b"", final=True))
            if last:
                self._event.emit(gen, "text", last)
        except (OSError, ValueError):
            pass
        finally:
            proc.stdout.close()
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            claude_cli._kill(proc)
        drain.join(1)  # all of stderr, before reading it
        if proc.returncode == 0:
            self._event.emit(gen, "done", None)
        else:
            self._event.emit(gen, "error", "\n".join(stderr).strip()
                             or "Ollama stopped unexpectedly.")

    def _relay(self, gen: int, kind: str, payload) -> None:
        if gen != self.gen:
            return
        if kind in ("done", "error"):
            for path in self.files:  # it has read them
                discard_attachment(path)
            self.files, self.proc = [], None
        if kind == "error":
            self.busy = False
            log.warning("Ollama: %s", str(payload)[:500])
            self.failed.emit(str(payload).splitlines()[-1][:300])
            return
        super()._relay(gen, kind, payload)

    def stop(self) -> None:
        for path in self.files:
            discard_attachment(path)
        self.files = []
        proc, self.proc, self.busy, self.last = self.proc, None, False, None
        self.gen += 1
        if proc and proc.poll() is None:  # off the Qt thread: killing waits for it to end
            threading.Thread(target=claude_cli._kill, args=(proc,), daemon=True).start()

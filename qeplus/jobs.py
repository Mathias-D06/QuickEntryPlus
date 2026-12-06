"""Background jobs: a question to Claude Code or Gemini 4 Hydrogen that keeps running after the
card closes, with a notification when the answer is ready.

Each job is one `claude -p` / `agy -p` run in the card's workspace, so the card can resume the
session afterwards. The CLI writes its stream-json straight into jobs\\<id>.jsonl: nothing passes
through the app, and nothing written so far is lost if the app crashes. Each run is started
suspended, put in its own kill-on-close Windows job, then resumed, so not even a child it starts
at once can escape: Cancel ends the whole process tree, and so does the app going away (a quit,
signing out, a crash). A worker thread feeds it the question and waits for it; everything else
happens on the Qt thread, so the manager needs no locks.

No API keys (cli_env), no settings files, no MCP servers. Claude's only tools are web search and
fetch (job_web). Gemini can read files only to see a job's screenshots, and a job with
screenshots gets no web: agy can't limit reading to one folder, and file reading plus the web
could send your files somewhere. Claude stops after job_max_turns turns, both after
job_timeout_minutes. At most max_jobs run at once; the rest queue. jobs.json keeps the last 30.
"""

from __future__ import annotations

import base64
import ctypes
import json
import logging
import os
import secrets
import shutil
import subprocess
import threading
import time

import pywintypes
import shiboken6
import win32api
import win32con
import win32job
from PySide6.QtCore import QObject, QTimer, Signal

from . import agy_cli, claude_cli
from .sessions import write_json
from .settings import DIR

JOBS_DIR = os.path.join(DIR, "jobs")
ENGINES = ("claude", "gemini")
ACTIVE = ("queued", "running")
STATUSES = ACTIVE + ("done", "failed", "cancelled", "interrupted")
KEEP = 30
# the rules lifted from agy_cli.DENY for a job with the web
WEB_RULES = ("read_url(*)", "url(*)", "http(*)", "web(*)", "search_web(*)")
PROMPT = ("You are running a background task for the user, who has gone back to other work and "
          "will read your answer later. Answer completely and stay on the question. If you can "
          "search the web, do when it helps, and name your sources. You can't run commands or "
          "change files.")
CREATE_SUSPENDED, PROCESS_SUSPEND_RESUME = 0x4, 0x800
_ntdll = ctypes.WinDLL("ntdll")
_ntdll.NtResumeProcess.argtypes = [ctypes.c_void_p]
_ntdll.NtResumeProcess.restype = ctypes.c_long
log = logging.getLogger(__name__)


def index_path() -> str:
    return os.path.join(JOBS_DIR, "jobs.json")


def output_path(job: dict, ext: str = "jsonl") -> str:
    return os.path.join(JOBS_DIR, f"{job['id']}.{ext}")


def images_dir() -> str:
    """Inside the workspace: agy opens images as @paths relative to it."""
    return os.path.join(claude_cli.WORKSPACE, "job-images")


def own_image(path: str) -> bool:
    """A file in the jobs' own image folder (never a link): the only files a job reads or the
    app deletes, whatever jobs.json says."""
    folder = os.path.normcase(os.path.realpath(images_dir()))
    return (isinstance(path, str) and not os.path.islink(path)
            and os.path.normcase(os.path.realpath(os.path.dirname(path))) == folder)


def find_cli(engine: str) -> str | None:
    return claude_cli.find_cli() if engine == "claude" else agy_cli.find_agy()


def program(args: list[str]) -> list[str]:
    """The command line actually started (the self-check swaps in its fake CLIs here)."""
    return args


def command(job: dict, cli: str, settings) -> list[str]:
    web = settings["job_web"]
    if job["engine"] == "claude":
        tools = "WebSearch,WebFetch" if web else ""
        args = [cli, "-p", "--input-format", "stream-json", "--output-format", "stream-json",
                "--verbose", "--include-partial-messages", "--restricted", "--tools", tools,
                "--permission-prompts", "none", "--setting-sources", "", "--strict-mcp-config",
                "--max-turns", str(settings["job_max_turns"]), "--system-prompt", PROMPT]
        return args + (["--allowedTools", tools] if web else [])
    deny = list(agy_cli.DENY)
    if not job["images"]:  # files are read only to see screenshots: none, no reading at all
        deny.append("read_file(*)")
        if web:
            deny = [d for d in deny if d not in WEB_RULES]
    return [cli, "--model", f"gemini-4-hydrogen-{settings['hydrogen_level']}", "--sandbox",
            "--disable-slash-commands", "--settings", json.dumps({"permissions": {"deny": deny}}),
            "-p=", "--input-format", "stream-json", "--output-format", "stream-json",
            "--print-timeout", f"{settings['job_timeout_minutes'] * 60}s"]


def message(job: dict) -> bytes:
    """The one stream-json message: the question, and its screenshots (inline for Claude, as
    @paths for agy, which opens them itself)."""
    images = [p for p in job["images"] if own_image(p) and os.path.isfile(p)]
    if job["engine"] == "claude":
        content = []
        for path in images:
            with open(path, "rb") as f:
                content.append({"type": "image", "source": {
                    "type": "base64", "media_type": "image/png",
                    "data": base64.b64encode(f.read()).decode()}})
        content.append({"type": "text", "text": job["prompt"]})  # (PROMPT is its system prompt)
        line = {"type": "user", "message": {"role": "user", "content": content}}
    else:
        text = f"{PROMPT}\n\n{job['prompt']}"  # agy has no system-prompt flag
        refs = [f"@{os.path.relpath(p, claude_cli.WORKSPACE).replace(os.sep, '/')}"
                for p in images]
        if refs:
            text += f"\n\nAttached image{'s' if len(refs) > 1 else ''}: " + " ".join(refs)
        line = {"event": "user", "message": {"role": "user",
                                             "content": [{"type": "text", "text": text}]}}
    return (json.dumps(line) + "\n").encode()


class Reader:
    """A job's output file, read as it grows: each call parses only the lines added since."""

    def __init__(self, job: dict):
        self.engine, self.path, self.offset = job["engine"], output_path(job), 0
        self.pieces: list[str] = []  # finished messages' text
        self.current = ""            # the message being streamed (Claude's partial messages)
        self.streamed = False        # this message came as deltas (its full copy isn't added)
        self.final: str | None = None
        self.session, self.error, self.activity, self.ok = None, "", "", False

    def update(self) -> dict:
        try:
            with open(self.path, "rb") as f:
                f.seek(self.offset)
                data = f.read()
        except OSError:
            data = b""
        end = data.rfind(b"\n") + 1  # whole lines only: the last one may still be coming
        self.offset += end
        for raw in data[:end].splitlines():
            try:
                ev = json.loads(raw)
            except ValueError:
                continue
            if isinstance(ev, dict):
                (self._claude if self.engine == "claude" else self._agy)(ev)
        text = self.final if self.final is not None else "".join(self.pieces) + self.current
        return {"text": text.strip(), "error": self.error, "session": self.session,
                "activity": self.activity, "ok": self.ok}

    def _claude(self, ev: dict) -> None:
        if claude_cli.valid_session_id(ev.get("session_id")):
            self.session = ev["session_id"]
        kind = ev.get("type")
        if kind == "stream_event":
            inner = ev.get("event") if isinstance(ev.get("event"), dict) else {}
            delta = inner.get("delta") if isinstance(inner.get("delta"), dict) else {}
            if inner.get("type") == "message_start":
                self.streamed = False
            if delta.get("type") == "text_delta" and isinstance(delta.get("text"), str):
                self.current += delta["text"]
                self.streamed, self.activity = True, "Writing…"
        elif kind == "assistant":
            message = ev.get("message") if isinstance(ev.get("message"), dict) else {}
            content = message.get("content") if isinstance(message.get("content"), list) else []
            texts = [b["text"] for b in content if isinstance(b, dict)
                     and b.get("type") == "text" and isinstance(b.get("text"), str)]
            if self.current:
                self.pieces.append(self.current + "\n\n")
                self.current = ""
            elif texts and not self.streamed:  # (streamed: this is the same text again)
                self.pieces.append("".join(texts) + "\n\n")
            for block in content:
                if isinstance(block, dict) and block.get("type") == "tool_use":
                    self.activity = ("Searching the web…" if block.get("name") == "WebSearch"
                                     else "Reading a web page…")
        elif kind == "result":
            if ev.get("is_error") or ev.get("subtype") == "error_max_turns":
                errors = ev.get("errors") if isinstance(ev.get("errors"), list) else []
                self.error = ("max_turns" if ev.get("subtype") == "error_max_turns"
                              else "; ".join(map(str, errors)) or str(ev.get("result") or "")
                              or "Claude couldn't finish this.")
            else:
                self.ok = True
                if isinstance(ev.get("result"), str) and ev["result"].strip():
                    self.final = ev["result"]

    def _agy(self, ev: dict) -> None:
        kind = ev.get("event")
        if kind == "init" and claude_cli.valid_session_id(ev.get("conversation_id")):
            self.session = ev["conversation_id"]
        elif kind == "step_update" and isinstance(ev.get("step_update"), dict):
            step = ev["step_update"]
            if step.get("step_type") == "agent_response" and isinstance(step.get("text_delta"),
                                                                        str):
                self.pieces.append(step["text_delta"])
                self.activity = "Writing…"
            elif step.get("step_type") == "tool":
                self.activity = ("Searching the web…" if step.get("tool_name") == "search_web"
                                 else "Working…")
        elif kind == "result" and isinstance(ev.get("result"), dict):
            result = ev["result"]
            if result.get("status") == "SUCCESS":
                self.ok = True
            else:
                self.error = str(result.get("error") or "") or "Gemini couldn't finish this."
            if isinstance(result.get("response"), str) and result["response"].strip():
                self.final = result["response"]


_readers: dict[str, Reader] = {}


def read(job: dict) -> dict:
    """What its output says so far: text (the answer, or as much as there is), error, session
    (its id, for resuming), activity (what it's doing now) and ok (it finished)."""
    reader = _readers.get(job["id"])
    if reader is None or reader.path != output_path(job):
        reader = _readers[job["id"]] = Reader(job)
    return reader.update()


def _time(v, optional: bool = True) -> bool:
    return (v is None and optional) or (isinstance(v, (int, float)) and not isinstance(v, bool))


def _valid(j) -> bool:
    ok = (isinstance(j, dict) and isinstance(j.get("id"), str) and j["id"].isalnum()
          and len(j["id"]) <= 32 and j.get("engine") in ENGINES
          and isinstance(j.get("prompt"), str) and isinstance(j.get("title"), str)
          and isinstance(j.get("images"), list) and j.get("status") in STATUSES
          and "session" in j and (j["session"] is None or claude_cli.valid_session_id(j["session"]))
          and isinstance(j.get("error"), str) and _time(j.get("created"), optional=False)
          and _time(j.get("started")) and _time(j.get("ended")))
    if ok:  # any other path is ignored: never read, never deleted
        j["images"] = [p for p in j["images"] if own_image(p)]
    return ok


def load() -> tuple[list[dict], list[dict], bool]:
    """(the saved jobs, those just found interrupted, whether jobs.json may be written). Jobs
    still queued or running belonged to an app that went away without a Quit (a crash, a
    restart). An unreadable file is kept as jobs.json.bad; one that can't be opened right now
    (locked) is left alone, and not saved over this time."""
    path = index_path()
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, list):
            raise ValueError("not a list")
    except FileNotFoundError:
        return [], [], True
    except ValueError as e:
        log.warning("jobs.json unreadable (%s); keeping it as jobs.json.bad", e)
        try:
            os.replace(path, path + ".bad")
        except OSError:
            pass
        return [], [], True
    except OSError as e:
        log.warning("couldn't open jobs.json (%s); not saving over it this time", e)
        return [], [], False
    jobs = [j for j in data if _valid(j)]
    gone = [j for j in jobs if j["status"] in ACTIVE]
    for job in gone:
        _interrupt(job, "Interrupted: Quick Entry Plus closed while this was running.")
    return jobs, gone, True


def _interrupt(job: dict, why: str) -> None:
    job["status"], job["ended"], job["error"] = "interrupted", time.time(), why
    job["session"] = read(job)["session"] or job["session"]  # Open can still resume it


class JobManager(QObject):
    """jobs: newest first. changed fires on any change; finished(job) when one ends by itself
    (done or failed: not when you cancel it). can_run(engine) is '' while that engine may run
    a job, else why not (it's asked again before each start: a retry, a job leaving the queue)."""

    changed = Signal()
    finished = Signal(dict)
    _exited = Signal(str)  # from a worker thread: that job's process has ended

    def __init__(self, settings, can_run=lambda engine: ""):
        super().__init__()
        self.settings, self.can_run = settings, can_run
        self.jobs, self.interrupted, self.writable = load()  # (the app reports those once)
        self.runs: dict[str, tuple] = {}  # id: (process, its Windows job, its time limit)
        self.closed = False  # after shutdown(): nothing starts again
        self._exited.connect(self._ended)
        if self.interrupted:
            self._save()

    # --- asking ------------------------------------------------------------------------------

    def submit(self, engine: str, prompt: str, images: list[str], title: str) -> dict:
        """Queue a job; it owns the screenshots from now on (moved out of the attachments)."""
        job = {"id": secrets.token_hex(6), "engine": engine, "prompt": prompt,
               "title": " ".join(title.split())[:200] or "Untitled", "images": [],
               "status": "queued", "created": time.time(), "started": None, "ended": None,
               "session": None, "error": ""}
        try:
            os.makedirs(images_dir(), exist_ok=True)
            for n, path in enumerate(images):
                dest = os.path.join(images_dir(), f"{job['id']}-{n}.png")
                shutil.move(path, dest)
                job["images"].append(dest)
        except OSError as e:
            log.warning("couldn't keep a screenshot for a job: %s", e)
        self.jobs.insert(0, job)
        self._prune()
        self.pump()
        return job

    def retry(self, job_id: str) -> dict | None:
        """The same question again, as a new job. None if it can't be: still running, or a
        screenshot of it is gone (without it the question isn't the same, and a Gemini job
        without screenshots gets the web instead)."""
        old = self.get(job_id)
        if old is None or old["status"] in ACTIVE:
            return None
        copies = []
        for n, path in enumerate(old["images"]):  # the old job keeps its own (Open shows it)
            spare = os.path.join(images_dir(), f"{secrets.token_hex(6)}-{n}.png")
            try:
                shutil.copyfile(path, spare)
                copies.append(spare)
            except OSError as e:
                log.warning("couldn't copy a screenshot for the retry: %s", e)
                for copy in copies:
                    os.remove(copy)
                return None
        return self.submit(old["engine"], old["prompt"], copies, old["title"])

    def cancel(self, job_id: str) -> None:
        job = self.get(job_id)
        if job is None or job["status"] not in ACTIVE:
            return
        was = job["status"]
        job["status"], job["error"], job["ended"] = "cancelled", "Cancelled.", time.time()
        if was == "running":
            self._terminate(job_id)  # _ended() tidies up when the process has gone
        else:
            self._save()
            self.changed.emit()

    def shutdown(self) -> None:
        """Quitting (or Windows signing out): every job still going is ended now and marked
        Interrupted, for Retry (or Open) next time. Nothing starts after this."""
        if self.closed:
            return
        self.closed = True
        for job in self.jobs:
            if job["status"] in ACTIVE:
                _interrupt(job, "Interrupted: Quick Entry Plus was quit while this was running.")
        runs, self.runs = list(self.runs.values()), {}
        for _, handle, timer in runs:
            timer.stop()
            timer.deleteLater()
            _end(handle)
        for proc, _, _ in runs:
            try:
                proc.wait(2)
            except subprocess.TimeoutExpired:
                pass
        self._save()

    # --- reading -----------------------------------------------------------------------------

    def get(self, job_id: str) -> dict | None:
        return next((j for j in self.jobs if j["id"] == job_id), None)

    def count(self, status: str) -> int:
        return sum(j["status"] == status for j in self.jobs)

    def active(self) -> int:
        return sum(j["status"] in ACTIVE for j in self.jobs)

    # --- running -----------------------------------------------------------------------------

    def pump(self) -> None:
        """Start queued jobs while there are free slots (max_jobs), oldest first."""
        if self.closed:
            return
        for job in reversed(self.jobs):
            if job["status"] == "queued" and len(self.runs) < self.settings["max_jobs"]:
                self._start(job)
        self._save()
        self.changed.emit()

    def _start(self, job: dict) -> None:
        why = self.can_run(job["engine"])
        if why:  # signed out, or not your Claude account, since it was asked
            self._fail(job, why)
            return
        cli = find_cli(job["engine"])
        if cli is None:
            name = "Claude Code" if job["engine"] == "claude" else "The Antigravity CLI (agy)"
            self._fail(job, f"{name} isn't installed on this PC.")
            return
        try:
            data = message(job)
            os.makedirs(JOBS_DIR, exist_ok=True)
            os.makedirs(claude_cli.WORKSPACE, exist_ok=True)
            if job["engine"] == "gemini":
                agy_cli.lock_workspace()  # the hook for the tools its rules don't reach
            with open(output_path(job), "wb") as out, open(output_path(job, "err"), "wb") as err:
                proc = subprocess.Popen(
                    program(command(job, cli, self.settings)), cwd=claude_cli.WORKSPACE,
                    env=claude_cli.cli_env(), stdin=subprocess.PIPE, stdout=out, stderr=err,
                    creationflags=subprocess.CREATE_NO_WINDOW | CREATE_SUSPENDED)
        except OSError as e:
            self._fail(job, f"Couldn't start it ({e}).")
            return
        handle = None
        try:  # suspended until it's in its own kill-on-close job: nothing it starts escapes
            handle = claude_cli._kill_on_close_job()
            process = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
                                           | PROCESS_SUSPEND_RESUME, False, proc.pid)
            try:
                win32job.AssignProcessToJobObject(handle, process)
                if _ntdll.NtResumeProcess(int(process)) != 0:
                    raise OSError("couldn't resume it")
            finally:
                win32api.CloseHandle(process)
        except Exception as e:  # never run one we can't stop
            log.error("couldn't contain a background job: %s", e)
            claude_cli._kill(proc)
            if handle is not None:
                _end(handle)
            self._fail(job, "Couldn't start it safely. Try again.")
            return
        job["status"], job["started"] = "running", time.time()
        # agy stops itself at the limit (keeping what it wrote); this is the backstop, and
        # Claude's only limit
        grace = 60_000 if job["engine"] == "gemini" else 0
        timer = QTimer(self, singleShot=True,
                       interval=int(self.settings["job_timeout_minutes"] * 60_000) + grace)
        timer.timeout.connect(lambda i=job["id"]: self._timed_out(i))
        timer.start()
        self.runs[job["id"]] = (proc, handle, timer)
        self._save()  # on disk as running from now on: a crash shows it as interrupted
        threading.Thread(target=self._feed, args=(proc, data, job["id"]), daemon=True).start()
        log.info("background job %s started (%s)", job["id"], job["engine"])

    def _feed(self, proc: subprocess.Popen, data: bytes, job_id: str) -> None:
        """Worker thread: the one message (then end of input: it answers, then exits), and
        wait for it to finish."""
        try:
            proc.stdin.write(data)
            proc.stdin.close()
        except OSError:
            pass  # it has already gone: its output says why
        proc.wait()
        if not self.closed and shiboken6.isValid(self):
            self._exited.emit(job_id)

    def _timed_out(self, job_id: str) -> None:
        job = self.get(job_id)
        if job and job["status"] == "running":
            job["status"], job["ended"] = "failed", time.time()
            job["error"] = (f"Stopped at the time limit ({self.settings['job_timeout_minutes']}"
                            " min, job_timeout_minutes). What it wrote so far is kept.")
            self._terminate(job_id)

    def _terminate(self, job_id: str) -> None:
        run = self.runs.get(job_id)
        if run:
            try:
                win32job.TerminateJobObject(run[1], 1)
            except pywintypes.error as e:
                log.warning("couldn't end background job %s: %s", job_id, e)

    def _ended(self, job_id: str) -> None:
        run = self.runs.pop(job_id, None)
        if run is None or self.closed:
            return
        _, handle, timer = run
        timer.stop()
        timer.deleteLater()
        _end(handle, terminate=False)  # (closing it kills anything it left behind)
        job = self.get(job_id)
        if job is None:
            return
        result = read(job)
        job["session"] = result["session"] or job["session"]
        if job["status"] == "running":
            job["ended"] = time.time()
            if result["ok"]:
                job["status"] = "done"
            else:
                job["status"], job["error"] = "failed", self._why(job, result["error"])
        log.info("background job %s: %s", job_id, job["status"])
        if job["status"] in ("done", "failed"):
            self.finished.emit(job)
        self.pump()  # (saves)

    def _why(self, job: dict, error: str) -> str:
        if error == "max_turns":
            return (f"Stopped after {self.settings['job_max_turns']} turns (job_max_turns). "
                    "What it wrote so far is kept.")
        if "print timeout" in error.lower():
            return (f"Stopped at the time limit ({self.settings['job_timeout_minutes']} min, "
                    "job_timeout_minutes). What it wrote so far is kept.")
        if not error:
            try:
                with open(output_path(job, "err"), "rb") as f:
                    f.seek(max(0, os.path.getsize(output_path(job, "err")) - 4096))
                    error = f.read().decode(errors="replace")
            except OSError:
                error = ""
        cli = find_cli(job["engine"])
        return (claude_cli.friendly_error(error, cli) if job["engine"] == "claude"
                else agy_cli.friendly_error(error, cli))

    def _fail(self, job: dict, error: str) -> None:
        """It couldn't start (pump() saves the list)."""
        job["status"], job["error"], job["ended"] = "failed", error, time.time()
        log.warning("background job %s couldn't start: %s", job["id"], error)
        self.finished.emit(job)

    # --- the saved list ----------------------------------------------------------------------

    def _prune(self) -> None:
        keep, drop = [], []
        for job in self.jobs:
            (keep if len(keep) < KEEP or job["status"] in ACTIVE else drop).append(job)
        self.jobs = keep
        for job in drop:
            _readers.pop(job["id"], None)
            paths = [output_path(job), output_path(job, "err")]
            for path in paths + [p for p in job["images"] if own_image(p)]:
                try:
                    os.remove(path)
                except OSError:
                    pass

    def _save(self) -> None:
        if not self.writable:
            return
        try:
            write_json(index_path(), self.jobs)
        except OSError as e:
            log.warning("couldn't save the jobs list: %s", e)


def _end(handle, terminate: bool = True) -> None:
    """End everything in a run's Windows job (closing the handle does too: kill-on-close)."""
    try:
        if terminate:
            win32job.TerminateJobObject(handle, 1)
    except pywintypes.error as e:
        log.warning("couldn't end a background job: %s", e)
    finally:
        try:
            win32api.CloseHandle(handle)
        except pywintypes.error:
            pass

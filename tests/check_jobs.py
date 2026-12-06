"""Self-check for background jobs (Ctrl+Enter), against tests/fake_claude.py and fake_agy.py: no
network, no sign-in, no key. Ctrl+Enter starts a job and closes the card; the locked-down command
lines (web tools only, turn and time limits, no key in the environment); the output file; the
notification and Recent; Open continuing the job's session; the queue (max_jobs), Cancel (no
process left), the time limit, Retry; Guest mode refusing; quitting and crashing (Interrupted);
reading real CLI output (max turns, agy's time limit).
Run: .venv\\Scripts\\python tests\\check_jobs.py
"""

import json
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from isolate import TMP, settings_file  # noqa: E402  (no real AppData, clipboard put back)
import win32api  # noqa: E402
import win32con  # noqa: E402
from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402
from PySide6.QtWidgets import QApplication, QMessageBox  # noqa: E402

from qeplus import app as qapp  # noqa: E402
from qeplus import agy_cli, claude_cli, jobs, sessions, settings  # noqa: E402

qt = QApplication([])
tmp = tempfile.mkdtemp(prefix="qeplus-jobs-")
CLAUDE_LOG, AGY_LOG = os.path.join(tmp, "claude.log"), os.path.join(tmp, "agy.log")
os.environ.update({"FAKE_CLAUDE_LOG": CLAUDE_LOG, "FAKE_AGY_LOG": AGY_LOG, "FAKE_CLAUDE_MODE": "",
                   "FAKE_AGY_MODE": "", "ANTHROPIC_API_KEY": "sk-fake", "GEMINI_API_KEY": "g"})
jobs.find_cli = lambda engine: rf"C:\fake\{engine}.exe"
jobs.program = lambda args: [sys.executable, os.path.join(
    ROOT, "tests", "fake_claude.py" if args[0].endswith("claude.exe") else "fake_agy.py")] + args[1:]


def pump(s=0.1, until=None):
    end = time.monotonic() + s
    while time.monotonic() < end and not (until and until()):
        qt.processEvents()
        time.sleep(0.01)


def logged(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f]


def alive(pid):
    try:
        h = win32api.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    except win32api.error:
        return False
    try:
        import win32process
        return win32process.GetExitCodeProcess(h) == 259  # STILL_ACTIVE
    finally:
        win32api.CloseHandle(h)


# 1. reading real CLI output (as recorded in the feasibility runs)
def parse(engine, events, **job):
    job = {"id": "parsecheck", "engine": engine, "session": None, **job}
    jobs._readers.pop(job["id"], None)  # (a new file under the same name)
    os.makedirs(jobs.JOBS_DIR, exist_ok=True)
    with open(jobs.output_path(job), "w", encoding="utf-8") as f:
        f.write("\n".join(json.dumps(e) for e in events) + "\nhalf a line {\n")
    return jobs.read(job)


r = parse("claude", [
    {"type": "system", "subtype": "init", "session_id": "s-1", "tools": ["WebSearch"]},
    {"type": "assistant", "message": {"content": [{"type": "tool_use", "name": "WebSearch"}]}},
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Python 3.15.2"}]}},
    {"type": "result", "subtype": "success", "is_error": False, "session_id": "s-1",
     "result": "The latest is Python 3.15.2."}])
assert r["ok"] and r["session"] == "s-1" and r["text"] == "The latest is Python 3.15.2.", r
r = parse("claude", [
    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Partial"}]}},
    {"type": "result", "subtype": "error_max_turns", "is_error": True, "session_id": "s-2"}])
assert not r["ok"] and r["error"] == "max_turns" and r["text"] == "Partial", r
r = parse("claude", [{"type": "assistant", "message": {"content": [
    {"type": "tool_use", "name": "WebFetch"}]}}, {"type": "system", "session_id": "bad id; rm"},
    {"type": "assistant", "message": "not a dict"}, {"type": "assistant", "message": {
        "content": "not a list"}}])
assert r["activity"] == "Reading a web page…" and r["session"] is None, r
# partial messages (--include-partial-messages): streamed text, then the same message whole,
# counted once; a stopped job keeps the turn it was writing
delta = lambda t: {"type": "stream_event", "event": {"type": "content_block_delta",  # noqa: E731
                                                     "delta": {"type": "text_delta", "text": t}}}
start = {"type": "stream_event", "event": {"type": "message_start"}}
r = parse("claude", [start, delta("Hel"), delta("lo"), {"type": "assistant", "message": {
    "content": [{"type": "text", "text": "Hello"}]}}, start, delta("Still wri")], id="parse2")
assert r["text"] == "Hello\n\nStill wri" and not r["ok"], r
# read as the file grows: a half-written last line waits for the rest
job_g = {"id": "grow", "engine": "claude", "session": None}
with open(jobs.output_path(job_g), "wb") as f:
    f.write(b'{"type": "system", "session_id": "s-9"}\n{"type": "res')
assert jobs.read(job_g)["session"] == "s-9" and not jobs.read(job_g)["ok"]
with open(jobs.output_path(job_g), "ab") as f:
    f.write(b'ult", "is_error": false, "result": "grown"}\n')
assert jobs.read(job_g)["ok"] and jobs.read(job_g)["text"] == "grown"
r = parse("gemini", [
    {"event": "init", "conversation_id": "c-1"},
    {"event": "step_update", "step_update": {"step_type": "tool", "tool_name": "search_web"}},
    {"event": "step_update", "step_update": {"step_type": "agent_response", "text_delta": "Ess"}},
    {"event": "result", "result": {"status": "ERROR", "response": "Essay (partial)",
                                   "error": "print timeout after 8s"}}])
assert not r["ok"] and r["session"] == "c-1" and r["text"] == "Essay (partial)", r
assert "timeout" in r["error"], r

# 2. settings: the limits are checked
values, problems = settings.validate({"max_jobs": 9, "job_timeout_minutes": 0, "job_web": "yes",
                                      "job_max_turns": True})
assert values["max_jobs"] == 3 and values["job_timeout_minutes"] == 15 and values["job_web"]
assert values["job_max_turns"] == 10 and len(problems) == 4, problems

# 3. Ctrl+Enter: a job on Claude, the card closes, a notification when it's done
a = qapp.App(settings_file())
for s in (a.claude, a.gemini, a.local):  # the card's own sessions never start in this check
    s.start = s.check_account = lambda: None
a.engines.check = a.engines.check_missing = lambda *_: None
a.engines.status.update({"claude": (True, ""), "gemini": (True, ""), "local": (False, "off")})
toasts, notes, counts = [], [], []
a.toast.show_message = toasts.append


class FakeTray:
    def notify(self, title, text, job_id):
        notes.append((title, text, job_id))

    def set_jobs(self, n):
        counts.append(n)


a.tray = FakeTray()
w = a.ask
a.open_ask()
pump(0.3)
w.input.setText("first job")
QTest.keyClick(w.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
assert len(a.jobs.jobs) == 1 and not w.turns, "Ctrl+Enter is not a foreground question"
job = a.jobs.jobs[0]
assert job["engine"] == "claude" and job["title"] == "first job" and job["status"] == "running"
assert "Running in the background on Claude" in toasts[-1], toasts
pump(1)
assert not w.isVisible(), "the card closes"
assert 1 in counts and w.jobs_chip.text() == "1 running", (counts, w.jobs_chip.text())
pump(15, until=lambda: job["status"] != "running")
assert job["status"] == "done" and job["session"] == "fake-session-1", job
assert notes[-1] == ("Claude finished", "first job", job["id"]), notes
assert counts[-1] == 0 and os.path.getsize(jobs.output_path(job)) > 0, "the output is on disk"
call = logged(CLAUDE_LOG)
args, env = call[0]["args"], call[0]["env"]
assert "--restricted" in args and args[args.index("--tools") + 1] == "WebSearch,WebFetch", args
assert "--include-partial-messages" in args
assert args[args.index("--allowedTools") + 1] == "WebSearch,WebFetch"
assert args[args.index("--max-turns") + 1] == "10" and "--strict-mcp-config" in args
assert args[args.index("--permission-prompts") + 1] == "none"
assert args[args.index("--setting-sources") + 1] == ""
assert "ANTHROPIC_API_KEY" not in env and "GEMINI_API_KEY" not in env, "a key reached the CLI"
assert call[1]["msg"]["message"]["content"][-1]["text"] == "first job"
assert sessions.load()[0]["id"] == "fake-session-1", "a finished job is in Recent"
# Open (the notification's click): the answer in the card, continued in the same session
a.open_job(job["id"])
pump(0.3)
assert w.isVisible() and w.turns == [["first job", "hello world", ""]], w.turns
assert a.claude.session_id == "fake-session-1" and a.model == "claude"

# 4. Gemini, with a screenshot and selected text, mid-conversation; web tools only
a.model = "gemini"
a.engines.status["claude"] = (False, "Claude isn't signed in")
shot = os.path.join(claude_cli.ATTACHMENTS, "capture-1.png")
open(shot, "wb").write(b"\x89PNG fake")
w.add_attachment(shot)
w.set_context("some selected text", "Selected text")
a.ask_background("what's this?")
job2 = a.jobs.jobs[0]
assert job2["engine"] == "gemini" and not os.path.exists(shot), "the job owns the screenshot"
assert job2["images"] and os.path.isfile(job2["images"][0])
assert not w.attachments and not w.context
pump(15, until=lambda: job2["status"] != "running")
assert job2["status"] == "done", job2
call = logged(AGY_LOG)
args = call[0]["args"]
deny = json.loads(args[args.index("--settings") + 1])["permissions"]["deny"]
# a screenshot means file reading, so no web for this one (never both)
assert "command(*)" in deny and "write_file(*)" in deny and "web(*)" in deny, deny
assert "read_file(*)" not in deny and deny == agy_cli.DENY, "the card's own list, exactly"
assert "--sandbox" in args and args[args.index("--print-timeout") + 1] == "900s", args
text = call[1]["msg"]["message"]["content"][0]["text"]
assert text.startswith(jobs.PROMPT) and "@job-images/" in text and "some selected text" in text
assert "Our conversation so far" in text and "hello world" in text, "the conversation went along"
assert "GEMINI_API_KEY" not in call[0]["env"]
assert os.path.isfile(os.path.join(claude_cli.WORKSPACE, ".agents", "hooks.json")), \
    "the hook for the tools agy's rules don't reach is in place before a Gemini job"
assert notes[-1][0] == "Gemini finished"
job3 = {"id": "x", "engine": "gemini", "images": []}  # no screenshot: the web, and no reading
deny = json.loads(jobs.command(job3, "agy.exe", a.settings)[6])["permissions"]["deny"]
assert "web(*)" not in deny and "search_web(*)" not in deny and "read_file(*)" in deny, deny
assert set(agy_cli.DENY) - set(jobs.WEB_RULES) <= set(deny), "only the web is lifted"
a.settings.values["job_web"] = False  # no web: agy's full deny list, Claude no tools at all
deny = json.loads(jobs.command(job3, "agy.exe", a.settings)[6])["permissions"]["deny"]
assert "web(*)" in deny and "read_file(*)" in deny, "no screenshot: no reading, web or not"
job3["engine"] = "claude"
claude_args = jobs.command(job3, "claude.exe", a.settings)
assert claude_args[claude_args.index("--tools") + 1] == "" and "--allowedTools" not in claude_args
a.settings.values["job_web"] = True

# 5. the queue (max_jobs), Cancel (no process left, no notification), the chip
a.engines.status["claude"] = (True, "")
a.model = "claude"
a.settings.values["max_jobs"] = 1
os.environ["FAKE_CLAUDE_MODE"] = "stubborn"  # answers, then stays 5 s
before = len(notes)
first, second = (a.jobs.submit("claude", q, [], q) for q in ("slow one", "waiting one"))
assert first["status"] == "running" and second["status"] == "queued"
assert w.jobs_chip.text() == "1 running · 1 queued" and counts[-1] == 2
pid = a.jobs.runs[first["id"]][0].pid
pump(1.5)
a.jobs.cancel(first["id"])
pump(3, until=lambda: second["status"] == "running")
assert first["status"] == "cancelled" and not alive(pid), "a cancelled job left its process"
assert second["status"] == "running", "the queued job starts when a slot frees up"
a.jobs.cancel(second["id"])
pump(3, until=lambda: not a.jobs.runs)
assert len(notes) == before, "cancelling isn't a notification"
# raising max_jobs starts what's queued at once (when settings.json changes)
a.settings.values["max_jobs"] = 0
held = a.jobs.submit("claude", "held", [], "held")
assert held["status"] == "queued"
a.settings.values["max_jobs"] = 3
a.apply_settings()
assert held["status"] == "running"
pump(10, until=lambda: not a.jobs.runs)
# a job leaving the queue (or a retry) is checked again: no Claude on a sign-in that bills
a.claude.problem = "Claude Code is signed in with an API key, not your Claude account"
blocked = a.jobs.retry(held["id"])
assert blocked["status"] == "failed" and "API key" in blocked["error"], blocked
assert notes[-1][0] == "Claude couldn't finish"
a.claude.problem = ""
# a job without a session opens in its own model (and a new conversation)
a.model = "gemini"
a.open_job(blocked["id"])
pump(0.3)
assert a.model == "claude" and w.turns[-1][2].startswith("Claude Code is signed in"), w.turns
a.close_ask()

# 6. the time limit: stopped, what it wrote is kept, and you're told
a.settings.values["job_timeout_minutes"] = 0.02  # (1.2 s; settings.json allows 1 to 120)
slow = a.jobs.submit("claude", "too slow", [], "too slow")
pump(10, until=lambda: slow["id"] not in a.jobs.runs)
assert slow["status"] == "failed" and "time limit" in slow["error"], slow
assert notes[-1][:2] == ("Claude couldn't finish", "too slow")
a.settings.values["job_timeout_minutes"] = 15
os.environ["FAKE_CLAUDE_MODE"] = ""

# 7. the Jobs list: status, preview, buttons; Retry runs it again
a.show_jobs()
pump(0.3)
assert w.isVisible() and w.jobs_shown()
rows = {k[0]: k[1] for k in w.jobs_list.key}
assert rows[slow["id"]] == ("Open", "Retry") and rows[blocked["id"]] == ("Retry",), rows
assert len(rows) == 5, "five rows at most"
titles = [t.text() for t, _, _ in w.jobs_list.labels]
assert any(t.startswith("Claude: too slow") for t in titles), titles
w.jobs_list.action.emit("retry", slow["id"])
again = a.jobs.jobs[0]
assert again["prompt"] == "too slow" and again["id"] != slow["id"]
pump(15, until=lambda: again["status"] == "done")
assert again["status"] == "done"
# a screenshot that's gone: no retry (without it, a Gemini job would get the web instead)
os.remove(job2["images"][0])
n = len(a.jobs.jobs)
a.on_job_action("retry", job2["id"])
assert len(a.jobs.jobs) == n and "screenshot is gone" in toasts[-1], toasts[-1]
a.close_ask()  # closed and opened again: the list's clock runs again
a.open_ask()
pump(0.2)
assert w.jobs_shown() and a.jobs_timer.isActive()
w.jobs_list.closed.emit()
a.close_ask()
# two notifications close together: Windows can't say which was clicked, so the list opens
t = qapp.Tray()
t.showMessage = lambda *_: None
opened = []
t.open_job.connect(opened.append)
t.notify("Claude finished", "one", "j1")
t.messageClicked.emit()
t.notify("Claude finished", "two", "j2")
t.notify("Gemini finished", "three", "j3")
t.messageClicked.emit()
assert opened == ["j1", ""], opened

# 8. Guest mode: no background jobs, and the question isn't lost
a.engines.status.update({"claude": (False, "Claude isn't signed in"),
                         "gemini": (False, "agy isn't signed in")})
assert a.engine() == "duck"
n = len(a.jobs.jobs)
a.open_ask()
pump(0.3)
w.input.setText("guest question")
QTest.keyClick(w.input, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
assert len(a.jobs.jobs) == n and "Guest mode can't run background jobs" in toasts[-1], toasts
assert w.input.text() == "guest question"
a.close_ask()
a.engines.status.update({"claude": (True, ""), "gemini": (True, "")})

# 9. Quit with a job running: asked first; then it's ended and marked Interrupted
os.environ["FAKE_CLAUDE_MODE"] = "stubborn"
running = a.jobs.submit("claude", "at quit", [], "at quit")
pid = a.jobs.runs[running["id"]][0].pid
pump(1.5)  # (it has said which session it is)
real_question = QMessageBox.question
QMessageBox.question = lambda *_: QMessageBox.StandardButton.No
assert not a.confirm_quit(), "quit while a job runs asks first"
QMessageBox.question = real_question
a.jobs.shutdown()
assert running["status"] == "interrupted" and not alive(pid) and not a.jobs.runs
assert running["session"] == "fake-session-1", "Open can still resume an interrupted job"
a.jobs.shutdown()  # (again, as Qt quits: nothing happens)
assert a.jobs.submit("claude", "after quit", [], "x")["status"] == "queued", "nothing starts"
# a crash (or a restart) leaves "running" in jobs.json: the next start marks it, and says so
data = json.load(open(jobs.index_path(), encoding="utf-8"))
data = [j for j in data if j["id"] == running["id"]] + [j for j in data if j["id"] != running["id"]]
data[0]["status"], data[0]["session"] = "running", None
outside = os.path.join(tmp, "not-a-job-image.png")
open(outside, "wb").write(b"keep me")
data[0]["images"] = [outside]  # a path outside the jobs' folder: never read, never deleted
data.append({"id": "broken", "engine": "claude"})  # missing fields: dropped
sessions.write_json(jobs.index_path(), data)
b = jobs.JobManager(a.settings)
assert [j["id"] for j in b.interrupted] == [running["id"]] and b.jobs[0]["status"] == "interrupted"
assert b.jobs[0]["session"] == "fake-session-1", "the session is read back from its output"
assert b.jobs[0]["images"] == [] and all(j["id"] != "broken" for j in b.jobs)
assert jobs.JobManager(a.settings).interrupted == [], "reported once"
a.jobs = b
a.report_interrupted()
assert notes[-1][0] == "Background jobs interrupted" and notes[-1][2] == "", notes
os.environ["FAKE_CLAUDE_MODE"] = ""

# 10. a corrupt jobs.json is ignored, and the list keeps the last 30
open(jobs.index_path(), "w").write("{not json")
assert jobs.load() == ([], [], True) and os.path.exists(jobs.index_path() + ".bad"), \
    "a corrupt jobs.json is kept aside, not overwritten"
c = jobs.JobManager(a.settings)
c.settings.values["max_jobs"] = 0  # (nothing starts: only the list is checked)
for i in range(35):
    c.submit("claude", f"q{i}", [], f"q{i}")
assert len(c.jobs) == 35, "queued jobs are never dropped"
for j in c.jobs:
    j["status"] = "cancelled"
c.jobs[-1]["images"] = [outside]  # (only possible by editing jobs.json: still never deleted)
c._prune()
assert len(c.jobs) == jobs.KEEP and c.jobs[0]["title"] == "q34"
assert os.path.exists(outside), "pruning deleted a file outside the jobs' folder"
assert TMP in jobs.JOBS_DIR

print("background jobs: all checks passed")

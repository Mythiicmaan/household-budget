"""The watcher that restarts the app on new commits, and the git reading it relies on.

The "server" here is a tiny stand-in Python program, never the real app: nothing binds port
8765 and nothing touches a real data folder (BUDGET_DATA_DIR points at a temp folder).
"""

from __future__ import annotations

import io
import re
import subprocess
import sys
import time
from collections import deque
from pathlib import Path

import pytest

from budget import gitref, watch
from budget.gitref import Head, read_head
from budget.watch import Watcher

A = "a" * 40
B = "b" * 40
C = "c" * 40

# Stand-ins for the server.
POLITE = [sys.executable, "-c", "import sys; sys.stdin.buffer.read(); sys.exit(0)"]
STUBBORN = [sys.executable, "-c", "import time; time.sleep(60)"]
CRASHES = [
    sys.executable,
    "-c",
    "import sys; print('ImportError: boom', file=sys.stderr); sys.exit(3)",
]


# ---------------------------------------------------------------- reading .git


def make_git(tmp_path: Path, head: str, refs: dict[str, str] | None = None, packed: str = ""):
    git = tmp_path / ".git"
    git.mkdir()
    (git / "HEAD").write_text(head + "\n", encoding="utf-8")
    for name, sha in (refs or {}).items():
        f = git / name
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(sha + "\n", encoding="utf-8")
    if packed:
        (git / "packed-refs").write_text(packed, encoding="utf-8")
    return tmp_path


def test_branch_and_commit_from_a_loose_ref(tmp_path):
    repo = make_git(tmp_path, "ref: refs/heads/main", {"refs/heads/main": A})
    assert read_head(repo) == Head("main", A)


def test_commit_from_packed_refs(tmp_path):
    packed = (
        f"# pack-refs with: peeled fully-peeled sorted\n{B} refs/heads/other\n{A} refs/heads/main\n"
    )
    repo = make_git(tmp_path, "ref: refs/heads/main", packed=packed)
    assert read_head(repo) == Head("main", A)


def test_loose_ref_wins_over_packed(tmp_path):
    repo = make_git(
        tmp_path, "ref: refs/heads/main", {"refs/heads/main": B}, packed=f"{A} refs/heads/main\n"
    )
    assert read_head(repo).commit == B


def test_other_branch_and_detached_head(tmp_path):
    repo = make_git(tmp_path, "ref: refs/heads/feature", {"refs/heads/feature": C})
    assert read_head(repo) == Head("feature", C)
    (repo / ".git" / "HEAD").write_text(A + "\n", encoding="utf-8")
    assert read_head(repo) == Head(None, A)


def test_unreadable_means_none(tmp_path):
    assert read_head(tmp_path) == Head(None, None)  # no .git at all
    repo = make_git(tmp_path, "ref: refs/heads/main", {"refs/heads/main": "not-a-hash"})
    assert read_head(repo) == Head("main", None)


def test_this_repo_reads_cleanly():
    if not (gitref.ROOT / ".git").is_dir():
        pytest.skip("not a git checkout")
    commit = read_head().commit
    assert commit is None or re.fullmatch(r"[0-9a-f]{40}", commit)


# ---------------------------------------------------------------- when to restart


class FakeGit:
    def __init__(self, branch: str | None = "main", commit: str | None = A):
        self.head = Head(branch, commit)

    def set(self, branch: str | None, commit: str | None) -> None:
        self.head = Head(branch, commit)

    def __call__(self, repo: Path) -> Head:
        return self.head


class FakeTime:
    def __init__(self):
        self.now = 0.0
        self.sleeps: list[float] = []

    def sleep(self, s: float) -> None:
        self.sleeps.append(s)
        self.now += s

    def clock(self) -> float:
        return self.now


def decider(tmp_path, git: FakeGit) -> Watcher:
    (tmp_path / ".git").mkdir(exist_ok=True)
    w = Watcher(POLITE, tmp_path, read_head=git)
    w.running_commit = A
    return w


def test_no_restart_while_main_is_unchanged(tmp_path):
    w = decider(tmp_path, FakeGit("main", A))
    assert w.new_commit() is None
    assert w.new_commit() is None


def test_new_commit_needs_two_checks_in_a_row(tmp_path):
    git = FakeGit("main", B)
    w = decider(tmp_path, git)
    assert w.new_commit() is None  # first sighting
    assert w.new_commit() == B


def test_a_commit_that_keeps_moving_waits(tmp_path):
    git = FakeGit("main", B)
    w = decider(tmp_path, git)
    assert w.new_commit() is None
    git.set("main", C)
    assert w.new_commit() is None  # B was never seen twice
    assert w.new_commit() == C


def test_other_branches_and_detached_head_never_restart(tmp_path):
    git = FakeGit("feature", B)
    w = decider(tmp_path, git)
    assert w.new_commit() is None
    assert w.new_commit() is None
    git.set(None, B)
    assert w.new_commit() is None
    assert w.new_commit() is None
    git.set("main", None)  # unreadable for a moment
    assert w.new_commit() is None
    assert w.new_commit() is None


def test_waits_while_git_is_busy(tmp_path):
    w = decider(tmp_path, FakeGit("main", B))
    lock = tmp_path / ".git" / "index.lock"
    lock.write_text("", encoding="utf-8")
    assert w.new_commit() is None
    assert w.new_commit() is None
    lock.unlink()
    assert w.new_commit() is None  # seen once with git idle
    assert w.new_commit() == B


# ---------------------------------------------------------------- the server process


@pytest.fixture
def watchers():
    made: list[Watcher] = []
    yield made
    for w in made:
        w.stop_timeout = 2
        w.stop()


def started(watchers, command, tmp_path, git=None, t=None, **kw) -> Watcher:
    t = t or FakeTime()
    w = Watcher(
        command,
        tmp_path,
        read_head=git or FakeGit("main", A),
        sleep=t.sleep,
        clock=t.clock,
        **kw,
    )
    watchers.append(w)
    w.start()
    return w


def test_stop_asks_politely_first(tmp_path, watchers):
    w = started(watchers, POLITE, tmp_path)
    proc = w.proc
    w.stop()
    assert proc.returncode == 0  # it saw stdin close and exited by itself


def test_stop_ends_a_server_that_ignores_the_request(tmp_path, watchers, caplog):
    w = started(watchers, STUBBORN, tmp_path, stop_timeout=0.5)
    proc = w.proc
    began = time.monotonic()
    w.stop()
    assert proc.returncode not in (None, 0)
    assert time.monotonic() - began < 10
    assert "did not stop" in caplog.text


def test_new_commit_on_main_restarts_the_server(tmp_path, watchers):
    git = FakeGit("main", A)
    w = started(watchers, POLITE, tmp_path, git=git)
    first = w.proc
    assert w.running_commit == A
    git.set("main", B)
    w.step()
    assert w.proc is first  # seen once: not yet
    w.step()
    assert w.proc is not first
    assert first.returncode == 0
    assert w.running_commit == B
    assert w.proc.poll() is None


def test_crash_restarts_with_a_growing_pause_and_logs_its_last_lines(tmp_path, watchers, caplog):
    t = FakeTime()
    w = started(watchers, CRASHES, tmp_path, t=t, backoff=(2.0, 5.0, 15.0))
    w.proc.wait(timeout=30)
    w.step()
    assert w.failures == 1
    assert "exit code 3" in caplog.text
    assert "ImportError: boom" in caplog.text
    w.proc.wait(timeout=30)
    w.step()
    assert w.failures == 2
    assert t.sleeps == [5.0, 2.0, 5.0, 5.0]  # poll, pause 2; poll, pause 5


def test_a_long_healthy_run_resets_the_pause(tmp_path, watchers):
    t = FakeTime()
    w = started(watchers, CRASHES, tmp_path, t=t, backoff=(2.0, 5.0, 15.0))
    w.failures = 4
    t.now += 3600  # it ran for an hour before stopping
    w.proc.wait(timeout=30)
    w.step()
    assert w.failures == 1


def test_a_new_commit_cuts_the_pause_short(tmp_path, watchers):
    t = FakeTime()
    git = FakeGit("main", A)
    w = started(watchers, CRASHES, tmp_path, git=git, t=t, backoff=(60.0,))
    w.proc.wait(timeout=30)
    git.set("main", B)  # the fix lands
    w.step()
    assert sum(t.sleeps) < 60
    assert w.running_commit == B


def test_drain_keeps_only_the_last_lines():
    script = "import sys\nfor i in range(100): print(f'line {i}', file=sys.stderr)"
    proc = subprocess.Popen(  # noqa: S603 - this Python running a fixed stand-in script
        [sys.executable, "-c", script],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    tail = deque(maxlen=40)
    watch._drain(proc, tail)
    proc.wait(timeout=30)
    assert len(tail) == 40
    assert tail[-1] == "line 99"


# ---------------------------------------------------------------- Windows: server ends with watcher


win_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows job objects")


@win_only
def test_job_structure_matches_windows():
    import ctypes

    basic, extended = watch._job_structs()
    if ctypes.sizeof(ctypes.c_void_p) == 8:
        assert (ctypes.sizeof(basic), ctypes.sizeof(extended)) == (64, 144)


PARENT = """
import subprocess, sys, time
from budget import watch
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
watch.assign_to_job(watch.kill_on_close_job(), child)
print(child.pid, flush=True)
time.sleep(120)
"""


def _exits_within(pid: int, seconds: float) -> bool:
    import ctypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.OpenProcess.restype = ctypes.c_void_p
    handle = k.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
    if not handle:
        return True  # already gone
    try:
        return k.WaitForSingleObject(ctypes.c_void_p(handle), int(seconds * 1000)) == 0
    finally:
        k.CloseHandle(ctypes.c_void_p(handle))


@win_only
def test_server_ends_when_the_watcher_ends():
    parent = subprocess.Popen(  # noqa: S603 - this Python running a fixed stand-in script
        [sys.executable, "-c", PARENT],
        cwd=gitref.ROOT,
        stdout=subprocess.PIPE,
        text=True,
    )
    try:
        child_pid = int(parent.stdout.readline())
        assert not _exits_within(child_pid, 0.5)  # alive while the watcher is
        parent.kill()
        parent.wait(timeout=30)
        assert _exits_within(child_pid, 15)
    finally:
        parent.kill()


# ---------------------------------------------------------------- the commands


def test_server_stops_when_stdin_closes(monkeypatch):
    from budget.__main__ import exit_when_stdin_closes

    class Server:
        should_exit = False

    monkeypatch.setattr(sys, "stdin", io.TextIOWrapper(io.BytesIO(b"anything")))
    s = Server()
    exit_when_stdin_closes(s)
    assert s.should_exit


@pytest.fixture
def cli(monkeypatch, tmp_path):
    import budget.__main__ as cli

    monkeypatch.setenv("BUDGET_DATA_DIR", str(tmp_path / "data"))
    return cli


def test_default_command_is_the_watcher(cli, monkeypatch, tmp_path):
    calls = []
    monkeypatch.setattr(watch, "run", lambda logs, port: calls.append((logs, port)) or 0)
    assert cli.main([]) == 0  # what the scheduled task runs
    assert cli.main(["watch"]) == 0
    assert cli.main(["--port", "8799"]) == 0
    logs = tmp_path / "data" / "logs"
    assert calls == [(logs, 8765), (logs, 8765), (logs, 8799)]


def test_serve_runs_the_server_directly(cli, monkeypatch):
    calls = []

    def fake_serve(cfg, port, watched=False):
        calls.append((port, watched))
        return 0

    monkeypatch.setattr(cli, "serve", fake_serve)
    assert cli.main(["serve"]) == 0
    assert cli.main(["serve", "--watched", "--port", "8799"]) == 0
    assert calls == [(8765, False), (8799, True)]


def test_server_command_runs_serve_under_the_watcher_on_its_port():
    assert watch.server_command(8799)[1:] == [
        "-m",
        "budget",
        "serve",
        "--watched",
        "--port",
        "8799",
    ]


def test_watcher_logs_to_its_own_file_not_app_log(tmp_path):
    assert not watch.log.name.startswith("budget.")
    assert watch.log.name != "budget"
    watch.setup_logging(tmp_path)
    try:
        watch.log.info("hello from the watcher")
        for h in watch.log.handlers:
            h.flush()
        assert "hello from the watcher" in (tmp_path / "watch.log").read_text(encoding="utf-8")
        assert not (tmp_path / "app.log").exists()
    finally:
        for h in list(watch.log.handlers):
            watch.log.removeHandler(h)
            h.close()
        watch.log.propagate = True  # so caplog still sees it in the other tests

"""Keep the app running, and restart it when a new commit lands on ``main``.

``python -m budget`` (what the scheduled task runs) starts this watcher. The watcher runs
the server as a child process (``python -m budget serve --watched --port N``) and every few
seconds reads which commit the code folder is on. When ``main`` has moved to a new commit, it
asks the server to finish up, waits for it to exit, and starts it again on the new code. A
commit therefore goes live in a few seconds, with no admin window. Uncommitted edits and
other branches never trigger a restart.

- The new commit has to be seen on two checks in a row, with no git operation in progress,
  so a commit or pull that is still being written doesn't cause a restart.
- The server is asked to stop by closing its stdin, which lets requests that are already
  running finish. If it hasn't exited within ``stop_timeout`` seconds, it is ended.
- If the server stops by itself, it is started again after a pause that grows with each
  quick failure, up to a minute. The last lines it printed go into ``logs/watch.log`` (the
  server keeps writing its own ``logs/app.log``). A new commit (the fix) is started right
  away instead of waiting out the pause.
- On Windows, the server is put in a job object that ends it when the watcher ends, so a
  server never outlives its watcher and holds on to the port.

This module only uses the standard library and ``gitref``, so a broken commit can't take
the watcher down. The watcher's own changes take effect at the next full restart
(``scripts/restart.ps1`` or a reboot).
"""

from __future__ import annotations

import contextlib
import logging
import os
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from logging.handlers import RotatingFileHandler
from pathlib import Path

from . import gitref

log = logging.getLogger("budget_watch")  # not under "budget": the server owns app.log


def setup_logging(logs_dir: Path) -> None:
    logs_dir.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        logs_dir / "watch.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s: %(message)s"))
    log.setLevel(logging.INFO)
    log.addHandler(handler)
    log.propagate = False


def server_command(port: int) -> list[str]:
    return [sys.executable, "-m", "budget", "serve", "--watched", "--port", str(port)]


def short(commit: str | None) -> str:
    return commit[:10] if commit else "unknown"


class Watcher:
    def __init__(
        self,
        command: list[str],
        repo: Path = gitref.ROOT,
        *,
        branch: str = "main",
        poll: float = 5.0,
        stop_timeout: float = 20.0,
        backoff: tuple[float, ...] = (2.0, 5.0, 15.0, 30.0, 60.0),
        healthy_after: float = 60.0,
        read_head: Callable[[Path], gitref.Head] = gitref.read_head,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.command = command
        self.repo = repo
        self.branch = branch
        self.poll = poll
        self.stop_timeout = stop_timeout
        self.backoff = backoff
        self.healthy_after = healthy_after
        self.read_head = read_head
        self.sleep = sleep
        self.clock = clock
        self.proc: subprocess.Popen | None = None
        self.running_commit: str | None = None
        self.started_at = 0.0
        self.failures = 0  # quick failures in a row
        self.pending: str | None = None
        self.tail: deque[str] = deque(maxlen=40)
        self._drainer: threading.Thread | None = None
        self._job = None

    # ------------------------------------------------------------ the decision

    def new_commit(self) -> str | None:
        """The commit to switch to, or None.

        Only when the folder is on ``branch``, that branch points somewhere other than the
        running code, no git operation holds the index lock, and the same commit was seen on
        the previous check too.
        """
        head = self.read_head(self.repo)
        if head.branch != self.branch or not head.commit or head.commit == self.running_commit:
            self.pending = None
            return None
        if (self.repo / ".git" / "index.lock").exists():
            return None
        if head.commit != self.pending:
            self.pending = head.commit
            return None
        return head.commit

    # ------------------------------------------------------------ the server process

    def start(self) -> None:
        self.running_commit = self.read_head(self.repo).commit
        self.pending = None
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        # The command is our own fixed list (this Python, "-m budget serve ..."), no shell.
        self.proc = subprocess.Popen(  # noqa: S603
            self.command,
            cwd=self.repo,
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,  # uvicorn's access log goes here: keep it off the disk
            stderr=subprocess.PIPE,
            creationflags=flags,
        )
        self.started_at = self.clock()
        self.tail = deque(maxlen=40)
        self._drainer = threading.Thread(target=_drain, args=(self.proc, self.tail), daemon=True)
        self._drainer.start()
        self._end_with_watcher(self.proc)
        log.info("started the app (pid %s) on commit %s", self.proc.pid, short(self.running_commit))

    def stop(self) -> None:
        p = self.proc
        if p is None or p.poll() is not None:
            return
        with contextlib.suppress(OSError):
            p.stdin.close()  # the server's cue to finish what it's doing and exit
        try:
            p.wait(timeout=self.stop_timeout)
        except subprocess.TimeoutExpired:
            log.warning("the app did not stop within %ss, so it was ended", self.stop_timeout)
            p.kill()
            p.wait(timeout=10)

    def _end_with_watcher(self, proc: subprocess.Popen) -> None:
        if sys.platform != "win32":
            return
        try:
            if self._job is None:
                self._job = kill_on_close_job()
            assign_to_job(self._job, proc)
        except OSError as exc:  # not fatal: restart.ps1 still stops every "-m budget" process
            log.warning("could not tie the app to the watcher (%s)", exc)

    # ------------------------------------------------------------ the loop

    def step(self) -> None:
        """One check: restart after a crash, or on a new commit."""
        self.sleep(self.poll)
        if self.proc is not None and self.proc.poll() is not None:
            self._after_exit()
            return
        commit = self.new_commit()
        if commit:
            log.info("main moved to %s: restarting the app", short(commit))
            self.stop()
            self.failures = 0
            self.start()

    def _after_exit(self) -> None:
        code = self.proc.returncode
        ran = self.clock() - self.started_at
        if self._drainer is not None:
            self._drainer.join(timeout=2)  # so the tail holds its very last lines
        self.failures = 1 if ran >= self.healthy_after else self.failures + 1
        wait = self.backoff[min(self.failures, len(self.backoff)) - 1]
        log.error(
            "the app stopped by itself (exit code %s, after %.0fs); starting it again in %.0fs",
            code,
            ran,
            wait,
        )
        if self.tail:
            log.error("its last lines:\n  %s", "\n  ".join(self.tail))
        deadline = self.clock() + wait
        while self.clock() < deadline:
            self.sleep(min(self.poll, deadline - self.clock()))
            if self.new_commit():
                log.info("a new commit arrived; starting it now")
                break
        self.start()

    def run(self) -> int:
        log.info("watcher started (pid %s), following %s", os.getpid(), self.branch)
        self.start()
        try:
            while True:
                self.step()
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
            log.info("watcher stopped")
        return 0


def _drain(proc: subprocess.Popen, tail: deque[str]) -> None:
    """Keep only the server's last lines of output in memory, for the log if it crashes."""
    for raw in proc.stderr:
        tail.append(raw.decode("utf-8", "replace").rstrip())


def run(logs_dir: Path, port: int) -> int:
    setup_logging(logs_dir)
    return Watcher(server_command(port)).run()


# ---------------------------------------------------------------- Windows job object

_KILL_ON_JOB_CLOSE = 0x2000
_EXTENDED_LIMIT_INFORMATION = 9


def _job_structs():
    import ctypes
    from ctypes import wintypes

    class Basic(ctypes.Structure):
        _fields_ = [
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        ]

    class IoCounters(ctypes.Structure):
        _fields_ = [
            (name, ctypes.c_uint64)
            for name in ("Read", "Write", "Other", "ReadBytes", "WriteBytes", "OtherBytes")
        ]

    class Extended(ctypes.Structure):
        _fields_ = [
            ("BasicLimitInformation", Basic),
            ("IoInfo", IoCounters),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        ]

    return Basic, Extended


def _kernel32():
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.SetInformationJobObject.restype = wintypes.BOOL
    k.SetInformationJobObject.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
    ]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    return k


def kill_on_close_job():
    """A job whose processes all end when its last handle closes (when the watcher ends)."""
    import ctypes

    k = _kernel32()
    job = k.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    _, Extended = _job_structs()
    info = Extended()
    info.BasicLimitInformation.LimitFlags = _KILL_ON_JOB_CLOSE
    ok = k.SetInformationJobObject(
        job, _EXTENDED_LIMIT_INFORMATION, ctypes.byref(info), ctypes.sizeof(info)
    )
    if not ok:
        raise ctypes.WinError(ctypes.get_last_error())
    return job


def assign_to_job(job, proc: subprocess.Popen) -> None:
    import ctypes

    if not _kernel32().AssignProcessToJobObject(job, int(proc._handle)):
        raise ctypes.WinError(ctypes.get_last_error())

"""Cross-session run records: atomic writes, exclusive locks, state machine, recovery data.

Layout under ``<root>/runs/<run_id>/``::

    manifest.json
    status.json
    attempts/<n>/{task.json, events.jsonl, stderr.log, report.md, result.json}

This module owns record structure and state transitions only: no git inspection,
no event-stream parsing, no retry budget. Every function takes the root or run
directory explicitly and never resolves a repository root on its own.

State machine: ``defined -> running -> finished | failed | timeout | stopped``.
Every running-to-terminal transition and every write-back takes the exclusive
run lock; the lock file records the owning pid so a crashed holder is detected
as stale and taken over instead of blocking recovery forever.
"""
from __future__ import annotations

import contextlib
import ctypes
import json
import os
import secrets
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

STATES = ("defined", "running", "finished", "failed", "timeout", "stopped")
_TERMINAL_STATES = ("finished", "failed", "timeout", "stopped")
_GATE_OUTCOMES = ("passed", "failed")
_REPLACE_RETRIES = 10

# 恢复判定清单为冻结协议文案,逐字与规格一致
_RUNNING_CHECKLIST = (
    "进程是否仍存活(无法从记录判定)",
    "分支 HEAD 是否已产生提交",
    "未提交差异是否存在",
    "门禁记录是否存在",
)
_UNREPORTED_SESSION = "会话已建立但未回报(疑似提交后中断)"


class StateError(Exception):
    """Invalid run record, forbidden transition or malformed request."""


class LockedError(StateError):
    """Another live process holds the run lock."""


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def _utc_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _dump(data) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"


def atomic_write(path, data: str | bytes) -> None:
    """Write ``data`` via a temp file in the target directory, then os.replace.

    Concurrent replaces onto the same path transiently fail with PermissionError
    on Windows (racing MoveFileEx); a short retry absorbs that without breaking
    the all-or-nothing replace.
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = data.encode("utf-8") if isinstance(data, str) else data
    handle, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        for attempt in range(_REPLACE_RETRIES):
            try:
                os.replace(tmp_name, path)
                return
            except PermissionError:
                if attempt + 1 == _REPLACE_RETRIES:
                    raise
                time.sleep(0.002 * (attempt + 1))
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)


def _read_json(path: Path, label: str) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise StateError(f"cannot read {label}: {exc}") from exc
    if not isinstance(data, dict):
        raise StateError(f"{label} is not a JSON object")
    return data


def _load_status(run_dir: Path) -> dict:
    return _read_json(run_dir / "status.json", "status.json")


def _load_manifest(run_dir: Path) -> dict:
    return _read_json(run_dir / "manifest.json", "manifest.json")


def _write_status(run_dir: Path, status: dict) -> None:
    status["updated_at"] = _now()
    atomic_write(run_dir / "status.json", _dump(status))


def create_run(root, *, workflow_id, host, role, unit_id, repo, worktree, branch,
               base_commit, base_branch, requested) -> Path:
    """Create runs/<run_id>/ with the frozen manifest and status schemas; state starts at defined."""
    run_id = f"{role}-{unit_id}-{_utc_stamp()}-{secrets.token_hex(2)}"
    run_dir = Path(root) / "runs" / run_id
    try:
        run_dir.mkdir(parents=True)
    except FileExistsError as exc:
        raise StateError(f"run id collision: {run_id}") from exc
    manifest = {
        "run_id": run_id,
        "workflow_id": workflow_id,
        "host": host,
        "role": role,
        "unit_id": unit_id,
        "repo": repo,
        "worktree": worktree,
        "branch": branch,
        "base_commit": base_commit,
        "base_branch": base_branch,
        "requested": requested,
        "cli": None,
        "contract_version": None,
        "created_at": _now(),
    }
    status = {
        "run_id": run_id,
        "workflow_id": workflow_id,
        "role": role,
        "unit_id": unit_id,
        "host": host,
        "state": "defined",
        "attempt": 0,
        "process_exit": None,
        "deliverable": None,
        "gate_result": None,
        "updated_at": _now(),
    }
    atomic_write(run_dir / "manifest.json", _dump(manifest))
    atomic_write(run_dir / "status.json", _dump(status))
    return run_dir


def start_attempt(run_dir, task: dict) -> Path:
    """Open the next attempt with its task.json; refuse while an attempt is still running."""
    run_dir = Path(run_dir)
    with lock(run_dir):
        status = _load_status(run_dir)
        if status["state"] not in STATES:
            raise StateError(f"corrupted status state {status['state']!r}; refuse to continue")
        if status["state"] == "running":
            raise StateError(f"attempt {status.get('attempt')} is still running; close it first")
        number = int(status.get("attempt", 0)) + 1
        attempt_dir = run_dir / "attempts" / str(number)
        # exist_ok=True:崩溃残留的半成品尝试目录允许重开同一编号重试
        attempt_dir.mkdir(parents=True, exist_ok=True)
        atomic_write(attempt_dir / "task.json", _dump(task))
        status["state"] = "running"
        status["attempt"] = number
        status["process_exit"] = None
        status["deliverable"] = None
        status["gate_result"] = None
        _write_status(run_dir, status)
        return attempt_dir


def close_attempt(run_dir, *, state, process_exit=None, note=None) -> None:
    """Close the running attempt with a terminal state (e.g. timeout/stopped interruption)."""
    if state not in _TERMINAL_STATES:
        raise StateError(f"close_attempt requires a terminal state, got {state!r}")
    run_dir = Path(run_dir)
    with lock(run_dir):
        status = _load_status(run_dir)
        if status["state"] != "running":
            raise StateError(f"close_attempt is only allowed from running, got {status['state']!r}")
        status["state"] = state
        status["process_exit"] = process_exit
        if note is not None:
            status["note"] = note
        _write_status(run_dir, status)


def finish_attempt(run_dir, *, state, process_exit, deliverable, result_data: dict) -> Path:
    """Write attempts/<n>/result.json and close out; only allowed from running."""
    if state not in _TERMINAL_STATES:
        raise StateError(f"finish_attempt requires a terminal state, got {state!r}")
    run_dir = Path(run_dir)
    with lock(run_dir):
        status = _load_status(run_dir)
        if status["state"] != "running":
            raise StateError(f"finish_attempt is only allowed from running, got {status['state']!r}")
        number = int(status.get("attempt", 0))
        if number < 1:
            raise StateError(f"no active attempt to finish (attempt={number})")
        payload = dict(result_data)
        payload["state"] = state
        payload["process_exit"] = process_exit
        payload["deliverable"] = deliverable
        payload["finished_at"] = _now()
        result_path = run_dir / "attempts" / str(number) / "result.json"
        atomic_write(result_path, _dump(payload))
        status["state"] = state
        status["process_exit"] = process_exit
        status["deliverable"] = deliverable
        _write_status(run_dir, status)
        return result_path


def record_gate(run_dir, outcome) -> None:
    """Record the host-merged gate outcome on a terminal run."""
    if outcome not in _GATE_OUTCOMES:
        raise StateError(f"unknown gate outcome: {outcome!r}")
    run_dir = Path(run_dir)
    with lock(run_dir):
        status = _load_status(run_dir)
        if status["state"] not in _TERMINAL_STATES:
            raise StateError(f"gate result requires a terminal state, got {status['state']!r}")
        status["gate_result"] = outcome
        _write_status(run_dir, status)


def manifest_update(run_dir, patch: dict) -> None:
    """Shallow-merge ``patch`` into manifest.json under lock."""
    run_dir = Path(run_dir)
    with lock(run_dir):
        manifest = _load_manifest(run_dir)
        manifest.update(patch)
        atomic_write(run_dir / "manifest.json", _dump(manifest))


def read_run(run_dir) -> dict:
    """Read-only snapshot: manifest, status and per-attempt file presence, no lock."""
    run_dir = Path(run_dir)
    manifest = _load_manifest(run_dir)
    status = _load_status(run_dir)
    attempts = []
    attempts_root = run_dir / "attempts"
    if attempts_root.is_dir():
        for entry in attempts_root.iterdir():
            if entry.is_dir() and entry.name.isdigit():
                attempts.append({
                    "n": int(entry.name),
                    "has_result": (entry / "result.json").is_file(),
                    "has_events": (entry / "events.jsonl").is_file(),
                })
    attempts.sort(key=lambda item: item["n"])
    return {"manifest": manifest, "status": status, "attempts": attempts}


def needs_verification(run_dir) -> list[str]:
    """Recovery checklist for a run still marked running; empty for every other state."""
    run_dir = Path(run_dir)
    status = _load_status(run_dir)
    if status["state"] != "running":
        return []
    checklist = list(_RUNNING_CHECKLIST)
    try:
        attempt = int(status.get("attempt", 0))
    except (TypeError, ValueError) as exc:
        raise StateError(f"corrupted attempt number in status: {status.get('attempt')!r}") from exc
    attempt_dir = run_dir / "attempts" / str(attempt)
    if (attempt_dir / "events.jsonl").is_file() and not (attempt_dir / "result.json").is_file():
        checklist.append(_UNREPORTED_SESSION)
    return checklist


def _pid_alive(pid: object) -> bool:
    """Best-effort liveness check for the pid recorded in a lock file."""
    if not isinstance(pid, int) or pid <= 0:
        return False
    if os.name == "nt":
        # Windows 上 os.kill 会真的杀进程,判活必须走 OpenProcess 查询句柄
        query_limited_information = 0x1000
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = ctypes.c_void_p
        kernel32.OpenProcess.argtypes = (ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32)
        handle = kernel32.OpenProcess(query_limited_information, False, pid)
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        return False
    return True


class RunLock:
    """Exclusive writer lock for one run directory, backed by a ``.lock`` pid file."""

    def __init__(self, run_dir):
        self.run_dir = Path(run_dir)
        self.path = self.run_dir / ".lock"
        self._held = False

    def acquire(self) -> "RunLock":
        self.run_dir.mkdir(parents=True, exist_ok=True)
        while True:
            try:
                handle = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                if not self._break_stale():
                    raise LockedError(f"run is locked by a live process: {self.path}")
                continue
            try:
                os.write(handle, _dump({"pid": os.getpid(), "created_at": _now()}).encode("utf-8"))
            finally:
                os.close(handle)
            self._held = True
            return self

    def _break_stale(self) -> bool:
        """Remove the lock file when its owner is dead or unreadable; False when alive."""
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError:
            return True  # 读不到:判活失败,按 stale 接管
        try:
            pid = json.loads(raw).get("pid")
        except (json.JSONDecodeError, AttributeError):
            return True  # 锁内容损坏:崩溃残留,接管
        if _pid_alive(pid):
            return False
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        return True

    def release(self) -> None:
        if self._held:
            self._held = False
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass

    def __enter__(self) -> "RunLock":
        return self.acquire()

    def __exit__(self, exc_type, exc, tb) -> bool:
        self.release()
        return False


def lock(run_dir) -> RunLock:
    """Return an exclusive writer lock; acquired on ``__enter__``, released on ``__exit__``."""
    return RunLock(run_dir)

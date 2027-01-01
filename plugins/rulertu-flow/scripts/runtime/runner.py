"""Generic CLI process primitives shared by role dispatchers.

resolve_cli locates a shell-free executable (explicit path, native install or
npm wrapper; the codex wrapper takes its node from RULERTU_CODEX_NODE when
set, else the first node on PATH), run_events runs a command with delegation
text on stdin while capturing the event stream and stderr, and probe_cli
reports the version behind a resolved prefix. Model/profile/role argument
assembly stays with the callers (codex_exec and the planner/executor
dispatchers), never here.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import signal
import subprocess
import threading
import sys
import tempfile
import time
from pathlib import Path

# Windows npm wrappers: CLI name -> (package, entry inside the package, needs node)
_NPM_WRAPPERS = {
    "codex": ("@openai/codex", Path("bin") / "codex.js", True),
    "claude": ("@anthropic-ai/claude-code", Path("bin") / "claude.exe", False),
}


class RunError(Exception):
    """CLI resolution or environment problem raised by the runner primitives."""


def resolve_cli(name: str, *, explicit: str | None = None, platform_name: str | None = None) -> list[str]:
    """Return a shell-free executable prefix, including npm's Windows wrapper case."""
    if explicit:
        path = Path(explicit)
        if not path.is_file():
            raise RunError(f"explicit CLI not found: {explicit}")
        return [str(path)]
    platform_name = platform_name or os.name
    if platform_name != "nt":
        executable = shutil.which(name)
        if executable:
            return [executable]
        raise RunError(f"CLI is not installed: {name}")
    for extension in (".exe", ".com"):
        executable = shutil.which(f"{name}{extension}")
        if executable:
            return [executable]
    wrapper = shutil.which(f"{name}.cmd")
    if wrapper and name in _NPM_WRAPPERS:
        package, entry, needs_node = _NPM_WRAPPERS[name]
        entrypoint = Path(wrapper).parent / "node_modules" / package / entry
        node = None
        override = os.environ.get("RULERTU_CODEX_NODE") if name == "codex" else None
        if override:
            # 双架构共存机(Windows ARM64 装了 x64 codex 平台包)无法靠 PATH 首个 node 启动:
            # 指定了就用,找不到即抛 RunError,不回退 PATH。
            override_path = Path(override)
            if not override_path.is_file():
                raise RunError(f"RULERTU_CODEX_NODE not found: {override}")
            node = str(override_path)
        elif needs_node:
            node = shutil.which("node.exe") or shutil.which("node")
        if node and entrypoint.is_file():
            return [node, str(entrypoint)]
        if not needs_node and entrypoint.is_file():
            return [str(entrypoint)]
    raise RunError(f"no shell-free Windows executable found for: {name}")


def repository_for(anchor: Path | None = None) -> Path:
    """Resolve repo root from the anchor file's directory, or the process cwd when None."""
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"],
        cwd=str(anchor.parent) if anchor else None,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return Path(result.stdout.strip()).resolve()


def artifact_paths(output: Path) -> tuple[Path, Path, Path]:
    stem = output.with_suffix("")
    return Path(f"{stem}.events.jsonl"), Path(f"{stem}.stderr.log"), Path(f"{stem}.log")


def write_log(log: Path, returncode: int, events_path: Path, stderr_path: Path) -> tuple[str, str]:
    events_text = events_path.read_text(encoding="utf-8", errors="replace")
    stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
    log.write_text(
        f"exit_code={returncode}\nevents={events_path.name}\nstderr={stderr_path.name}\n"
        f"\n[events]\n{events_text}\n[stderr]\n{stderr_text}",
        encoding="utf-8",
    )
    return events_text, stderr_text


def seconds(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except ValueError:
        value = 0
    if not math.isfinite(value) or not 0 < value <= 86400:
        raise RunError(f"{name} must be in (0, 86400] seconds")
    return value


def extract_thread_id(events_text: str) -> str | None:
    for line in events_text.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "thread.started":
            value = event.get("thread_id")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def wait_with_cleanup(proc: subprocess.Popen, timeout: float, heartbeat: float, *, label: str) -> int:
    """Wait with heartbeat messages, then kill only this invocation's process tree on timeout."""
    start = time.monotonic()
    try:
        while True:
            remaining = timeout - (time.monotonic() - start)
            if remaining <= 0:
                raise subprocess.TimeoutExpired(label, timeout)
            try:
                return proc.wait(timeout=min(remaining, heartbeat))
            except subprocess.TimeoutExpired:
                elapsed = time.monotonic() - start
                if elapsed < timeout:
                    print(f"Waiting for {label} ({elapsed:.1f}s elapsed)", file=sys.stderr, flush=True)
    finally:
        # The npm launcher can own a second process. Only target this invocation.
        if proc.poll() is None:
            try:
                if os.name == "nt":
                    subprocess.run(["taskkill.exe", "/PID", str(proc.pid), "/T", "/F"],
                                   capture_output=True, timeout=5, check=False)
                else:
                    os.killpg(proc.pid, signal.SIGKILL)
            except (OSError, subprocess.TimeoutExpired):
                pass
            if proc.poll() is None:
                proc.kill()
            proc.wait()


def run_events(
    prefix: list[str],
    *,
    cwd: Path,
    stdin_text: str,
    events_path: Path,
    stderr_path: Path,
    timeout: float,
    heartbeat: float,
    label: str,
    env: dict[str, str] | None = None,
) -> int:
    """Run prefix with delegation text on stdin; stdout/stderr land on the given paths.

    env=None inherits the parent environment untouched. On timeout or spawn
    failure the process tree is cleaned up and -1 is returned. stdin_text is
    fed from a daemon thread so oversized delegations never block the caller
    past the timeout when the child exits without consuming stdin.
    """
    with events_path.open("w", encoding="utf-8", newline="\n") as events, stderr_path.open(
        "w", encoding="utf-8", newline="\n"
    ) as errors:
        try:
            with subprocess.Popen(
                prefix, cwd=cwd, stdin=subprocess.PIPE, stdout=events, stderr=errors,
                env=env, start_new_session=os.name != "nt",
            ) as proc:
                def feed_stdin():
                    try:
                        if stdin_text:
                            proc.stdin.write(stdin_text.encode("utf-8"))
                        proc.stdin.close()
                    except (OSError, ValueError):
                        pass  # child may exit without reading stdin; its exit code decides
                threading.Thread(target=feed_stdin, daemon=True).start()
                code = wait_with_cleanup(proc, timeout, heartbeat, label=label)
        except (OSError, subprocess.TimeoutExpired) as exc:
            print(f"process failure: {exc}", file=errors)
            code = -1
    return code


def probe_cli(prefix: list[str], *, timeout: float = 15) -> dict:
    """Return {"argv", "version", "error"} for `prefix --version`; never raises."""
    argv = [*prefix, "--version"]
    try:
        completed = subprocess.run(
            argv,
            cwd=tempfile.gettempdir(),
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return {"argv": argv, "version": None, "error": str(exc)}
    # 退出码非 0 一律报错:崩溃页脚里的版本样式数字串(如 Node.js v24.12.0)不是 CLI 版本。
    if completed.returncode != 0:
        return {
            "argv": argv,
            "version": None,
            "error": f"probe failed with exit code {completed.returncode}",
        }
    match = re.search(r"\d+\.\d+[^\s]*", f"{completed.stdout}\n{completed.stderr}")
    if match:
        return {"argv": argv, "version": match.group(0), "error": None}
    return {
        "argv": argv,
        "version": None,
        "error": f"no version string in output (exit={completed.returncode})",
    }

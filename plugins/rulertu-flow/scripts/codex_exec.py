"""Plugin-level Codex CLI exec layer, shared by plugin skills.

Usage: codex_exec.py <output> <prompt> [session-id]
"""
from __future__ import annotations

import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Sequence

EXIT_INPUT, EXIT_PROCESS, EXIT_PROTOCOL = 2, 3, 4
ACTIVE = "RULERTU_CODEX_ACTIVE"


class CodexExecError(Exception):
    """Input or environment problem that maps to exit code 2."""


def resolve_cli(name: str, *, platform_name: str | None = None) -> list[str]:
    """Return a shell-free executable prefix, including npm's Windows wrapper case."""
    platform_name = platform_name or os.name
    if platform_name != "nt":
        executable = shutil.which(name)
        if executable:
            return [executable]
        raise CodexExecError(f"CLI is not installed: {name}")
    for extension in (".exe", ".com"):
        executable = shutil.which(f"{name}{extension}")
        if executable:
            return [executable]
    wrapper = shutil.which(f"{name}.cmd")
    if wrapper and name == "codex":
        node = shutil.which("node.exe") or shutil.which("node")
        entrypoint = Path(wrapper).parent / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if node and entrypoint.is_file():
            return [node, str(entrypoint)]
    raise CodexExecError(f"no shell-free Windows executable found for: {name}")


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


def active_profile() -> str:
    # CODEX_PROFILE 优先（如注入 -p glm 规避宿主账号配额）；未设置时回退旧名
    # CODEX_REVIEW_PROFILE，保持存量环境兼容；两者都未设置时无 profile。
    for name in ("CODEX_PROFILE", "CODEX_REVIEW_PROFILE"):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def build_command(prefix: list[str], repo: Path, output: Path, session_id: str | None, prompt: str) -> list[str]:
    profile = active_profile()
    prof = ["-p", profile] if profile else []
    if session_id:
        return prefix + ["exec", *prof, "resume", session_id, "--json", "-o", str(output), prompt]
    return prefix + ["exec", *prof, "-s", "read-only", "-C", str(repo), "--json", "-o", str(output), prompt]


def extract_thread_id(events: str) -> str | None:
    for line in events.splitlines():
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(event, dict) and event.get("type") == "thread.started":
            value = event.get("thread_id")
            if isinstance(value, str) and value.strip():
                return value.strip()
    return None


def artifact_paths(output: Path) -> tuple[Path, Path, Path]:
    stem = output.with_suffix("")
    return Path(f"{stem}.events.jsonl"), Path(f"{stem}.stderr.log"), Path(f"{stem}.log")


def write_log(log: Path, returncode: int, events: Path, stderr: Path) -> tuple[str, str]:
    events_text = events.read_text(encoding="utf-8", errors="replace")
    stderr_text = stderr.read_text(encoding="utf-8", errors="replace")
    log.write_text(
        f"exit_code={returncode}\nevents={events.name}\nstderr={stderr.name}\n"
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
        raise CodexExecError(f"{name} must be in (0, 86400] seconds")
    return value


def wait_for_cli(proc: subprocess.Popen, timeout: float, heartbeat: float) -> int:
    start = time.monotonic()
    try:
        while True:
            remaining = timeout - (time.monotonic() - start)
            if remaining <= 0:
                raise subprocess.TimeoutExpired("codex", timeout)
            try:
                return proc.wait(timeout=min(remaining, heartbeat))
            except subprocess.TimeoutExpired:
                elapsed = time.monotonic() - start
                if elapsed < timeout:
                    print(f"Waiting for Codex ({elapsed:.1f}s elapsed)", file=sys.stderr, flush=True)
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


def run_codex(
    prefix: list[str],
    repo: Path,
    output: Path,
    session_id: str | None,
    prompt: str,
    *,
    timeout: float,
    heartbeat: float,
) -> int:
    output.parent.mkdir(parents=True, exist_ok=True)
    events_path, stderr_path, log_path = artifact_paths(output)
    with tempfile.TemporaryDirectory(dir=output.parent, prefix=".codex-") as directory:
        candidate = Path(directory) / "answer.md"
        with events_path.open("w", encoding="utf-8", newline="\n") as events, stderr_path.open(
            "w", encoding="utf-8", newline="\n"
        ) as errors:
            try:
                with subprocess.Popen(
                    build_command(prefix, repo, candidate, session_id, prompt),
                    cwd=repo, stdin=subprocess.DEVNULL, stdout=events, stderr=errors,
                    env={**os.environ, ACTIVE: "1"}, start_new_session=os.name != "nt",
                ) as proc:
                    code = wait_for_cli(proc, timeout, heartbeat)
            except (OSError, subprocess.TimeoutExpired) as exc:
                print(f"process failure: {exc}", file=errors)
                code = -1
        events_text, _ = write_log(log_path, code, events_path, stderr_path)
        if code:
            return EXIT_PROCESS
        thread_id = extract_thread_id(events_text) or session_id
        answer = ""
        if not candidate.is_symlink() and candidate.is_file():
            try:
                answer = candidate.read_text(encoding="utf-8-sig").strip()
            except UnicodeDecodeError:
                pass
        if not thread_id or not answer:
            print("protocol error: missing session or invalid final answer", file=sys.stderr)
            return EXIT_PROTOCOL
        candidate.replace(output)
    print(f"SESSION_ID={thread_id}")
    return 0


def parse_inputs(argv: list[str]) -> tuple[Path, str, str | None]:
    if len(argv) not in {3, 4}:
        raise CodexExecError("usage: codex_exec.py <output> <prompt> [session-id]")
    output = Path(argv[1]).expanduser().resolve()
    if not argv[2].strip():
        raise CodexExecError("prompt must not be empty")
    if not argv[1].strip() or output.is_dir() or output in artifact_paths(output):
        raise CodexExecError("output must name a file distinct from its logs")
    session = argv[3].strip() if len(argv) == 4 else None
    if session == "":
        raise CodexExecError("session must not be blank")
    return output, argv[2], session


def main(argv: Sequence[str], *, timeout: float | None = None) -> int:
    try:
        if os.environ.get(ACTIVE):
            raise CodexExecError("recursive Codex dispatch refused")
        if timeout is None:
            timeout = seconds("RULERTU_CODEX_TIMEOUT", 3600)
        heartbeat = seconds("RULERTU_CODEX_HEARTBEAT", 60)
        output, prompt, session = parse_inputs(list(argv))
        repo = repository_for()
        prefix = resolve_cli("codex")
    except (OSError, subprocess.SubprocessError, CodexExecError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    try:
        return run_codex(prefix, repo, output, session, prompt, timeout=timeout, heartbeat=heartbeat)
    except OSError as exc:
        print(f"artifact error: {exc}", file=sys.stderr)
        return EXIT_PROCESS


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

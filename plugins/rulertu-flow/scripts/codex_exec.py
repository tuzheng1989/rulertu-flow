"""Plugin-level Codex CLI exec layer, shared by plugin skills.

Usage: codex_exec.py <output> <prompt> [session-id]
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Sequence

from runtime import runner

EXIT_INPUT, EXIT_PROCESS, EXIT_PROTOCOL = 2, 3, 4
ACTIVE = "RULERTU_CODEX_ACTIVE"

# Generic primitives live in runtime.runner; re-exported so codex_exec.<name>
# keeps working for existing callers and tests.
RunError = runner.RunError
seconds = runner.seconds
repository_for = runner.repository_for
artifact_paths = runner.artifact_paths
write_log = runner.write_log
extract_thread_id = runner.extract_thread_id
wait_with_cleanup = runner.wait_with_cleanup
run_events = runner.run_events
resolve_cli = runner.resolve_cli


class CodexExecError(Exception):
    """Input or environment problem that maps to exit code 2."""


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
        # The prompt travels as argv (codex contract); stdin stays an empty, closed pipe.
        code = run_events(
            build_command(prefix, repo, candidate, session_id, prompt),
            cwd=repo, stdin_text="",
            events_path=events_path, stderr_path=stderr_path,
            timeout=timeout, heartbeat=heartbeat, label="Codex",
            env={**os.environ, ACTIVE: "1"},
        )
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
    except (OSError, subprocess.SubprocessError, CodexExecError, RunError) as exc:
        print(f"input error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    try:
        return run_codex(prefix, repo, output, session, prompt, timeout=timeout, heartbeat=heartbeat)
    except OSError as exc:
        print(f"artifact error: {exc}", file=sys.stderr)
        return EXIT_PROCESS


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))

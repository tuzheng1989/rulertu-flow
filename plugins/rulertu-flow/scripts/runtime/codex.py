"""Codex CLI dispatcher for the external Executor role (unit branch + worktree).

execute dispatches one unit task to a fresh Codex session inside the unit
worktree, verifies the resulting commit against the declared file boundary and
records the run through the state module. repair resumes the session recorded
in the run manifest with the binding persisted at dispatch time; a missing
session never falls back to a new session. Process failures are terminal:
no automatic retry, no re-run.
"""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

from runtime import contracts, runner, state

RECURSION_MARKER = "RULERTU_AGENT_ACTIVE"

# 与 contracts.load_contract 相同的插件定位规则:runtime 包上两级的 references
BINDINGS = Path(contracts.__file__).resolve().parents[2] / "references" / "bindings.toml"

_REPAIR_STATES = ("finished", "failed")
_REQUIRED_TASK_LISTS = ("allow_files", "scoring_commands", "deps_merged")


class ExecutorError(ValueError):
    """Delegation, dispatch or repair refused before or after the Codex process."""


def build_first_command(prefix: list[str], binding: dict, worktree, output) -> list[str]:
    """Frozen argv for a fresh Codex session; the trailing "-" reads the prompt from stdin.

    思考档走 --effort 专用旗标(codex 0.180.0 实测;旧的 -c model_reasoning_effort 已弃用)。
    """
    return [*prefix, "exec", "-p", binding["profile"], "-m", binding["model"],
            "--effort", binding["reasoning"],
            "-s", "workspace-write", "-C", str(worktree),
            "--json", "-o", str(output), "-"]


def build_repair_command(prefix: list[str], binding: dict, session_id, output) -> list[str]:
    """Frozen argv for resuming a session: same profile/model/reasoning as the first run."""
    return [*prefix, "exec", "resume", session_id,
            "-p", binding["profile"], "-m", binding["model"],
            "--effort", binding["reasoning"],
            "--json", "-o", str(output), "-"]


def preflight(task: dict, *, codex_home: Path | None = None) -> dict:
    """Refuse dispatch when the codex profile config or any required task field is missing."""
    errors: list[str] = []
    binding = contracts.binding_for(contracts.load_bindings(BINDINGS), task["host"], "executor")
    home = (Path(codex_home) if codex_home is not None
            else Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser())
    profile = home / f"{binding['profile']}.config.toml"
    if not profile.is_file():
        errors.append(f"codex profile config is missing: {profile}")
    worktree = Path(task["worktree"])
    if not worktree.is_dir():
        errors.append(f"worktree directory is missing: {task['worktree']}")
    else:
        head = subprocess.run(
            ["git", "-C", str(worktree), "-c", "core.quotepath=false",
             "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, encoding="utf-8", check=False)
        if head.returncode != 0:
            errors.append(f"cannot read worktree branch: {head.stderr.strip()}")
        elif head.stdout.strip() != task["branch"]:
            errors.append(f"worktree on wrong branch: expected {task['branch']!r}, "
                          f"got {head.stdout.strip()!r}")
    for field in _REQUIRED_TASK_LISTS:
        value = task.get(field)
        if not isinstance(value, list) or not value:
            errors.append(f"task field required as non-empty list: {field}")
    return {"ok": not errors, "errors": errors}


def verify_commit(worktree: Path, branch: str, base_commit: str, allow_files: list[str]) -> dict:
    """Check branch, committed delta and file boundary with read-only git commands; never raises."""
    worktree = Path(worktree)
    if not worktree.is_dir():
        return {"ok": False, "errors": [f"worktree directory is missing: {worktree}"],
                "commit": None, "changed_files": []}
    errors: list[str] = []
    commit: str | None = None
    changed: list[str] = []

    def git(*args: str) -> subprocess.CompletedProcess:
        # quotepath=false:非 ASCII 文件名保持原文输出,否则八进制转义会误判越界
        return subprocess.run(["git", "-c", "core.quotepath=false", *args], cwd=worktree,
                              capture_output=True, text=True, encoding="utf-8", check=False)

    head = git("rev-parse", "--abbrev-ref", "HEAD")
    if head.returncode != 0:
        errors.append(f"git rev-parse HEAD failed: {head.stderr.strip()}")
        return {"ok": False, "errors": errors, "commit": None, "changed_files": []}
    current = head.stdout.strip()
    if current != branch:
        errors.append(f"HEAD on wrong branch: expected {branch!r}, got {current!r}")
    quiet = git("diff", "--quiet", f"{base_commit}..HEAD")
    if quiet.returncode == 0:
        errors.append(f"no commit between {base_commit} and HEAD")
    elif quiet.returncode == 1:
        commit = git("rev-parse", "HEAD").stdout.strip()
        listing = git("diff", "--name-only", f"{base_commit}..HEAD")
        if listing.returncode != 0:
            errors.append(f"git diff --name-only failed: {listing.stderr.strip()}")
        else:
            changed = [line for line in listing.stdout.splitlines() if line.strip()]
            # allow_files 一律按 Path 的 posix 形态归一化后比较
            allowed = {Path(item).as_posix() for item in allow_files}
            outside = [name for name in changed if name not in allowed]
            if outside:
                errors.append("changes outside the file boundary: " + ", ".join(outside))
    else:
        errors.append(f"git diff failed: {quiet.stderr.strip()}")
    return {"ok": not errors, "errors": errors, "commit": commit, "changed_files": changed}


def build_delegation(contract: str, task: dict) -> str:
    """Assemble the executor contract plus the delegation header built from the task."""
    lines = [
        contract.rstrip("\n"),
        "",
        "---",
        "",
        "## 委派头",
        "",
        f"- 单元:{task['unit_id']} — {task['unit_goal']}",
        "- 文件边界(只允许这些路径):",
        *(f"  - {item}" for item in task["allow_files"]),
        "- 依赖单元已合并:",
        *(f"  - {item}" for item in task["deps_merged"]),
        f"- 验收标准:{task['acceptance']}",
        "- 判分命令(全绿才提交):",
        *(f"  - {item}" for item in task["scoring_commands"]),
        f"- 提交规则:提交到当前分支({task['branch']}),不推送、不合并、不改主工作区",
        "- 回报:实际改动文件、命令文本、退出码、提交说明",
    ]
    return "\n".join(lines) + "\n"


def _binding_for_task(task: dict, bindings: dict | None) -> dict:
    return contracts.binding_for(
        bindings or contracts.load_bindings(BINDINGS), task["host"], "executor")


def _brief(*, run_id: str, attempt: Path, process: str, boundary, commit,
           changed: list[str], blockers: list[str]) -> dict:
    """主会话回执(brief-reports U2):process/boundary/tests 三层判定分开。

    只带文件数不回传清单;blockers 与错误不截断;测试结论恒标未核实——
    判分命令未由插件复跑,不能从 ok 推出测试通过。完整产物留在尝试目录。
    """
    return {"run_id": run_id, "attempt": int(attempt.name), "attempt_dir": str(attempt),
            "process": process, "boundary": boundary, "tests": "unverified",
            "commit": commit, "file_count": len(changed), "blockers": blockers,
            "unverified": ["判分命令未由插件复跑,测试结论不能从 ok 推出"]}


def _finish(*, run_dir: Path, attempt: Path, task: dict, code: int,
            session: str | None, argv: list[str]) -> dict:
    """Close the attempt: process failure and boundary violations stay failed/invalid."""
    argv_text = " ".join(str(part) for part in argv)
    run_id = Path(run_dir).name
    if code != 0:
        # 进程失败即终局:不重试、不重跑;边界核验不再进行
        errors = [f"process exit {code}"]
        state.finish_attempt(run_dir, state="failed", process_exit=code, deliverable="invalid",
                             result_data={"session_id": session, "errors": errors,
                                          "commands": argv_text})
        return {"ok": False, "run_id": run_id, "session_id": session,
                "errors": errors, "attempt_dir": str(attempt),
                "brief": _brief(run_id=run_id, attempt=attempt, process=f"exit {code}",
                                boundary="not-checked", commit=None, changed=[],
                                blockers=list(errors))}
    verify = verify_commit(Path(task["worktree"]), task["branch"], task["base_commit"],
                           task["allow_files"])
    if not verify["ok"]:
        state.finish_attempt(run_dir, state="failed", process_exit=code, deliverable="invalid",
                             result_data={"session_id": session, "commit": verify["commit"],
                                          "changed_files": verify["changed_files"],
                                          "errors": verify["errors"], "commands": argv_text})
        return {"ok": False, "run_id": run_id, "session_id": session,
                "errors": verify["errors"], "commit": verify["commit"],
                "changed_files": verify["changed_files"], "attempt_dir": str(attempt),
                "brief": _brief(run_id=run_id, attempt=attempt, process="ok",
                                boundary=verify["errors"], commit=verify["commit"],
                                changed=verify["changed_files"],
                                blockers=list(verify["errors"]))}
    state.finish_attempt(run_dir, state="finished", process_exit=code, deliverable="valid",
                         result_data={"session_id": session, "commit": verify["commit"],
                                      "changed_files": verify["changed_files"],
                                      "commands": argv_text, "exit_code": code})
    return {"ok": True, "run_id": run_id, "session_id": session, "commit": verify["commit"],
            "changed_files": verify["changed_files"], "attempt_dir": str(attempt),
            "brief": _brief(run_id=run_id, attempt=attempt, process="ok", boundary="ok",
                            commit=verify["commit"], changed=verify["changed_files"],
                            blockers=[])}


def execute(task: dict, *, flow_root: Path, timeout: float | None = None,
            heartbeat: float | None = None, cli_path: str | None = None,
            bindings: dict | None = None, on_run_id=None) -> dict:
    """Dispatch one unit to a fresh Codex session and verify its commit; no retry on failure."""
    if os.environ.get(RECURSION_MARKER):
        raise ExecutorError(
            f"recursion guard: {RECURSION_MARKER} is already set in this environment")
    binding = _binding_for_task(task, bindings)
    problems = preflight(task)
    if not problems["ok"]:
        raise ExecutorError("executor preflight failed: " + "; ".join(problems["errors"]))
    delegation = build_delegation(contracts.load_contract("executor"), task)
    run_dir = state.create_run(
        flow_root, workflow_id=task["workflow_id"], host=task["host"], role="executor",
        unit_id=task["unit_id"], repo=task["repo"], worktree=task["worktree"],
        branch=task["branch"], base_commit=task["base_commit"], base_branch=task["base_branch"],
        requested={"profile": binding["profile"], "model": binding["model"],
                   "reasoning": binding["reasoning"]},
    )
    attempt = state.start_attempt(run_dir, {"task": dict(task), "delegation": delegation})
    if on_run_id:
        on_run_id(run_dir.name)  # 与 claude.run_planner 对齐:run 记录建立后、子进程启动前输出
    prefix = runner.resolve_cli(binding["cli"], explicit=cli_path)
    argv = build_first_command(prefix, binding, task["worktree"], attempt / "report.md")
    code = runner.run_events(
        argv, cwd=Path(task["worktree"]), stdin_text=delegation,
        events_path=attempt / "events.jsonl", stderr_path=attempt / "stderr.log",
        timeout=timeout or runner.seconds("RULERTU_EXECUTOR_TIMEOUT", 3600),
        heartbeat=heartbeat or runner.seconds("RULERTU_EXECUTOR_HEARTBEAT", 60),
        label="Codex Executor", env={**os.environ, RECURSION_MARKER: "1"},
    )
    session = runner.extract_thread_id((attempt / "events.jsonl").read_text(errors="replace"))
    return _finish(run_dir=run_dir, attempt=attempt, task=task, code=code,
                   session=session, argv=argv)


def _normalized(value) -> str:
    return os.path.normcase(os.path.normpath(str(value)))


def _manifest_binding(manifest: dict) -> dict:
    """Rebuild the executor binding persisted at dispatch time from the run manifest.

    profile/model/reasoning must come from the manifest; only the invariant cli
    name is taken from the shipped binding table, so a caller cannot override
    the original binding via arguments or a tampered task host.
    """
    requested = manifest.get("requested")
    if (not isinstance(requested, dict)
            or not all(requested.get(key) for key in ("profile", "model", "reasoning"))):
        raise ExecutorError("run manifest is missing the requested executor binding")
    binding = dict(contracts.binding_for(
        contracts.load_bindings(BINDINGS), manifest["host"], "executor"))
    binding["profile"] = requested["profile"]
    binding["model"] = requested["model"]
    binding["reasoning"] = requested["reasoning"]
    return binding


def _last_session(run_dir: Path, attempts: list[dict]) -> str | None:
    """Read result_data["session_id"] of the highest-numbered attempt; None when absent."""
    if not attempts:
        return None
    last = max(attempts, key=lambda item: item["n"])
    result_path = run_dir / "attempts" / str(last["n"]) / "result.json"
    if not result_path.is_file():
        return None
    try:
        result_data = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ExecutorError(f"cannot read last attempt result: {exc}") from exc
    session = result_data.get("session_id") if isinstance(result_data, dict) else None
    return session if isinstance(session, str) and session.strip() else None


def repair(task: dict, run_dir: Path, *, timeout: float | None = None,
           heartbeat: float | None = None, cli_path: str | None = None,
           bindings: dict | None = None) -> dict:
    """Resume the recorded executor session; the binding comes from the run record."""
    if os.environ.get(RECURSION_MARKER):
        raise ExecutorError(
            f"recursion guard: {RECURSION_MARKER} is already set in this environment")
    record = state.read_run(run_dir)
    manifest = record["manifest"]
    if (manifest.get("role") != "executor"
            or manifest.get("unit_id") != task["unit_id"]
            or manifest.get("branch") != task["branch"]
            or _normalized(manifest.get("worktree")) != _normalized(task["worktree"])):
        raise ExecutorError(
            "run mismatch: repair refuses runs from another executor unit, branch or worktree")
    run_dir = Path(run_dir)
    session = _last_session(run_dir, record["attempts"])
    if not session:
        raise ExecutorError("no session to resume; refusing to start a new session")
    if record["status"].get("state") not in _REPAIR_STATES:
        raise ExecutorError(
            f"repair requires a finished or failed run, got {record['status'].get('state')!r}")
    binding = _manifest_binding(manifest)
    delegation = build_delegation(contracts.load_contract("executor"), task)
    attempt = state.start_attempt(run_dir, {"task": dict(task), "delegation": delegation})
    prefix = runner.resolve_cli(binding["cli"], explicit=cli_path)
    argv = build_repair_command(prefix, binding, session, attempt / "report.md")
    code = runner.run_events(
        argv, cwd=Path(task["worktree"]), stdin_text=delegation,
        events_path=attempt / "events.jsonl", stderr_path=attempt / "stderr.log",
        timeout=timeout or runner.seconds("RULERTU_EXECUTOR_TIMEOUT", 3600),
        heartbeat=heartbeat or runner.seconds("RULERTU_EXECUTOR_HEARTBEAT", 60),
        label="Codex Executor", env={**os.environ, RECURSION_MARKER: "1"},
    )
    resumed = runner.extract_thread_id((attempt / "events.jsonl").read_text(errors="replace"))
    return _finish(run_dir=run_dir, attempt=attempt, task=task, code=code,
                   session=resumed, argv=argv)

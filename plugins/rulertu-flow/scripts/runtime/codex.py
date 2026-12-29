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

# 首次实施执行说明:何时停止比较方案、何时用一次真实执行替代继续推演;
# 预期红测是开发反馈,不误记为正式门禁失败。文案单一来源,SKILL.md 逐字引用(测试钉住)。
FIRST_RUN_NOTES = (
    "核对本单元的公开入口、既定取舍和最近的同类实现。能沿用现有实现时，选择一条符合约束的路径。"
    "先通过公开接口写出并运行能复现目标差距的测试，确认失败原因符合预期，再完成最小实现。"
    "只有测试结果、实际接口或依赖与预期冲突时，才重新审视已定方案。\n\n"
    "定向测试用于开发反馈。实现完成后仍运行全部单元判分命令和受影响测试。"
    "正式判分失败就停止，不提交，向主控返回失败命令、关键原文和证据位置。"
    "需要改变公共契约、文件边界或验收标准时按原规则上报。"
)

# 返修说明:只补差异不撤约束;现场不匹配上报不盲改;仍只修一次,门禁再红即停。
REPAIR_NOTES = (
    "返修不撤掉原目标和边界，不把主控猜测写成必须采用的修法。\n\n"
    "对合并后才出现的问题，先确认原 worktree 能否复现、是否缺少集成依赖。"
    "现场不匹配时上报，不在旧基点盲改。\n\n"
    "仍由同一 Executor 修一次，门禁再红即停。审计员保留独立复跑和自主判断。"
)

_REPAIR_FIELDS = ("failure", "repro", "evidence", "keep", "reverify")
_REPAIR_LABELS = {"failure": "失败行为", "repro": "最小复现", "evidence": "证据位置",
                  "keep": "保持条件", "reverify": "复验"}
_MAX_HINTS = 3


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
    """Frozen argv for resuming a session: same binding triple as the first run.

    0.180.0 实测:binding 旗标(-p/-m/--effort)必须放在 resume 子命令之前
    (exec 层旗标);resume 子命令只认 --json/-o 与会话参数,子命令后给 -p 直接
    "unexpected argument" 拒绝。profile 上下文缺失时 resume 以默认 provider 校验
    会话记录,报 "model provider no longer configured" 拒绝续接。
    """
    return [*prefix, "exec",
            "-p", binding["profile"], "-m", binding["model"],
            "--effort", binding["reasoning"],
            "resume", session_id,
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
    errors += _hints_errors(task.get("implementation_hints"))
    errors += _repair_context_errors(task.get("repair_context"))
    return {"ok": not errors, "errors": errors}


def _hints_errors(hints) -> list[str]:
    """实施线索校验:可选;出现时必须是非空字符串列表且不超过三条。"""
    if hints is None:
        return []
    if not isinstance(hints, list):
        return ["implementation_hints must be a list of strings when present"]
    errors = []
    if len(hints) > _MAX_HINTS:
        errors.append(f"implementation_hints allows at most {_MAX_HINTS} items, got {len(hints)}")
    if any(not isinstance(item, str) or not item.strip() for item in hints):
        errors.append("implementation_hints items must be non-empty strings")
    return errors


def _repair_context_errors(ctx) -> list[str]:
    """返修证据校验:可选;出现时必须恰有五项且全为字符串,failure 非空。"""
    if ctx is None:
        return []
    if not isinstance(ctx, dict):
        return ["repair_context must be an object when present"]
    errors = []
    unknown = sorted(set(ctx) - set(_REPAIR_FIELDS))
    if unknown:
        errors.append("repair_context has unknown fields: " + ", ".join(unknown))
    missing = [field for field in _REPAIR_FIELDS if field not in ctx]
    if missing:
        errors.append("repair_context is missing fields: " + ", ".join(missing))
    for field in _REPAIR_FIELDS:
        if field in ctx and not isinstance(ctx[field], str):
            errors.append(f"repair_context field must be a string: {field}")
    if isinstance(ctx.get("failure"), str) and not ctx["failure"].strip():
        errors.append("repair_context failure must be non-empty")
    return errors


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


def build_delegation(contract: str, task: dict, *, hints=None, repair_context=None,
                     repair_target: str | None = None) -> str:
    """Assemble the executor contract plus the delegation header built from the task.

    首次与返修共用委派头,内容分开:首次恒附执行说明、可选实施线索;
    返修(repair_target 给出时)渲染返修对象与返修证据,不再附执行说明。
    """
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
    if repair_target is not None:
        lines += [
            "",
            "## 返修",
            "",
            f"返修对象:{repair_target}",
            "",
            REPAIR_NOTES,
        ]
        if repair_context:
            lines += ["", "## 返修证据", "", "| 项目 | 内容 |", "|---|---|"]
            lines += [f"| {_REPAIR_LABELS[field]} | {repair_context[field]} |"
                      for field in _REPAIR_FIELDS]
    else:
        lines += ["", "## 执行说明", "", FIRST_RUN_NOTES]
        if hints:
            lines += ["", "## 实施线索", ""]
            lines += [f"{number}. {text}" for number, text in enumerate(hints, 1)]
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
    delegation = build_delegation(contracts.load_contract("executor"), task,
                                  hints=task.get("implementation_hints"))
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


def _last_attempt_result(run_dir: Path, attempts: list[dict]) -> tuple[int, dict] | None:
    """Return (attempt_number, result_data) of the highest-numbered attempt; None when absent."""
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
    return (last["n"], result_data) if isinstance(result_data, dict) else None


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
    found = _last_attempt_result(run_dir, record["attempts"])
    session = None
    if found:
        candidate = found[1].get("session_id")
        session = candidate if isinstance(candidate, str) and candidate.strip() else None
    if not session:
        raise ExecutorError("no session to resume; refusing to start a new session")
    if record["status"].get("state") not in _REPAIR_STATES:
        raise ExecutorError(
            f"repair requires a finished or failed run, got {record['status'].get('state')!r}")
    context = task.get("repair_context")
    problems = _repair_context_errors(context)
    if problems:
        raise ExecutorError("repair_context rejected: " + "; ".join(problems))
    binding = _manifest_binding(manifest)
    commit = found[1].get("commit")
    target = f"单元 {task['unit_id']}、尝试 {found[0]}、被检提交 {commit if commit else '无'}"
    delegation = build_delegation(contracts.load_contract("executor"), task,
                                  repair_context=context, repair_target=target)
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

"""Unified cross-host role dispatch entry for implement-plan.

Usage (repo root as the working directory):
  agent.py doctor --host <host>
  agent.py run planner|executor --host <host> --task <task.json>
  agent.py prepare auditor --host <host> --task <task.json>
  agent.py record auditor --run-id <id> --result <report.md> [--evidence LEVEL]
  agent.py status --run-id <id>
  agent.py resume --run-id <id> --task <task.json>

Exit codes: 0 ok; 1 recorded failure; 2 input/configuration refusal.
The native auditor is dispatched by the host itself; agent.py only prepares
the delegation and records the returned report — it never claims a native
subagent was created.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PLUGIN_ROOT / "scripts"))

from runtime import auditor, claude, codex, contracts, runner, state  # noqa: E402
import read_role  # noqa: E402  同目录脚本,复用契约布局解析

EXIT_OK, EXIT_FAILED, EXIT_INPUT = 0, 1, 2
BINDINGS = PLUGIN_ROOT / "references" / "bindings.toml"
EVIDENCE_LEVELS = ("none", "text-only", "interface-evidence")


class InputError(ValueError):
    """Malformed CLI input or task file."""


def load_task(path: str) -> dict:
    try:
        task = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise InputError(f"cannot read task file: {exc}") from exc
    if not isinstance(task, dict):
        raise InputError("task file must contain a JSON object")
    return task


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False, indent=2))


def _require(task: dict, keys: tuple[str, ...]) -> None:
    missing = [key for key in keys if not task.get(key)]
    if missing:
        raise InputError(f"task missing required keys: {', '.join(missing)}")


def _align_host(task: dict, host: str) -> dict:
    task.setdefault("host", host)
    if task["host"] != host:
        raise InputError(f"task host {task['host']!r} conflicts with --host {host!r}")
    return task


def _binding(host: str, role: str) -> dict:
    return contracts.binding_for(contracts.load_bindings(BINDINGS), host, role)


def _repo_root() -> Path:
    return runner.repository_for()


def _flow_root() -> Path:
    return _repo_root() / ".flow"


def _run_dir(run_id: str) -> Path:
    run_dir = _flow_root() / "runs" / run_id
    if not run_dir.is_dir():
        raise InputError(f"unknown run id: {run_id}")
    return run_dir


def _print_run_id(run_id: str) -> None:
    print(f"RUN_ID={run_id}", flush=True)


def _brief_payload(result: dict, role: str) -> dict:
    """--brief 模式(brief-reports U3):只筛选要回传的字段;错误与阻塞项不截断。

    完整产物留在 run 记录与尝试目录,主会话按需展开;错误列表原样回传,不做截断。
    """
    if role == "planner":
        return {"ok": result.get("ok"), "run_id": result.get("run_id"),
                "valid": result.get("valid"), "unit_count": result.get("unit_count"),
                "candidate_path": result.get("candidate_path"),
                "model_observed": result.get("model_observed"),
                "model_match": result.get("model_match"),
                "errors": result.get("errors", [])}
    return {"ok": result.get("ok"), "run_id": result.get("run_id"),
            "commit": result.get("commit"), "brief": result.get("brief"),
            "errors": result.get("errors", [])}


def _parse_evidence_ref(value: str) -> tuple[str, int]:
    """解析执行证据引用 RUN_ID:ATTEMPT;不接受路径形态,缺 attempt 即拒绝。"""
    run_id, separator, attempt_text = value.partition(":")
    run_id, attempt_text = run_id.strip(), attempt_text.strip()
    if not separator or not run_id or not attempt_text.isdigit():
        raise InputError(f"--executor-evidence must be RUN_ID:ATTEMPT, got {value!r}")
    if any(token in run_id for token in ("/", "\\", "..")):
        raise InputError(f"--executor-evidence run id must be a plain run id, got {run_id!r}")
    return run_id, int(attempt_text)


def _resolve_executor_evidence(task: dict, reference: str | None) -> dict | None:
    """定位并核对执行证据引用:工作流、单元与对应提交,缺可信关联即拒绝。

    拒绝回退到最新尝试:引用的 attempt 没有已落盘 result.json 就按缺口报告,
    不自动改用更新的尝试顶替。
    """
    if not reference:
        return None
    ref_run_id, ref_attempt = _parse_evidence_ref(reference)
    ref_run_dir = _run_dir(ref_run_id)  # 未知 run id → InputError
    manifest = state.read_run(ref_run_dir)["manifest"]
    if manifest["role"] != "executor":
        raise InputError(f"evidence run {ref_run_id} is not an executor run")
    if manifest.get("workflow_id") != task["workflow_id"]:
        raise InputError(f"evidence run {ref_run_id} belongs to another workflow")
    unit_id = task.get("unit_id")
    if not unit_id:
        raise InputError("task unit_id is required when --executor-evidence is given")
    if manifest.get("unit_id") != unit_id:
        raise InputError(f"evidence run {ref_run_id} belongs to another unit")
    attempt_dir = ref_run_dir / "attempts" / str(ref_attempt)
    if not attempt_dir.is_dir() or not (attempt_dir / "result.json").is_file():
        raise InputError(
            f"evidence attempt {ref_attempt} of {ref_run_id} has no recorded result; "
            "refusing to fall back to a later attempt")
    result_data = json.loads((attempt_dir / "result.json").read_text(encoding="utf-8-sig"))
    commit = result_data.get("commit") if isinstance(result_data, dict) else None
    expected = task.get("expected_commit")
    if expected and commit != expected:
        raise InputError(f"evidence attempt {ref_attempt} commit {commit!r} "
                         f"does not match expected {expected!r}")
    return {"run_id": ref_run_id, "attempt": ref_attempt, "commit": commit,
            "result_path": str(attempt_dir / "result.json")}


def _profile_status(profile: str) -> dict:
    home = Path(os.environ.get("CODEX_HOME", "~/.codex")).expanduser()
    path = home / f"{profile}.config.toml"
    return {"exists": path.is_file(), "path": str(path),
            "hint": None if path.is_file() else f"missing profile file: {path}"}


def _cli_source(argv: list[str] | None) -> str | None:
    """Infer where the resolved prefix came from; mirrors runner's resolution order."""
    if not argv:
        return None
    if len(argv) > 1:
        return "npm-wrapper"
    return "explicit-or-native"


def _contract_version() -> str | None:
    """Active subagents cache version in marketplace layouts; None in source layout."""
    import re

    try:
        root = read_role.subagents_root(PLUGIN_ROOT, None)
    except (ValueError, OSError):
        return None  # 缓存目录整体缺失等环境缺口:版本留空,不让 doctor 整体失败
    return root.name if re.fullmatch(r"\d+\.\d+\.\d+", root.name) else None


def cmd_doctor(args) -> int:
    contract_version = _contract_version()
    roles: dict = {}
    for role in contracts.ROLES:
        binding = _binding(args.host, role)
        entry: dict = {"kind": binding["kind"], "model": binding["model"],
                       "reasoning": binding["reasoning"]}
        if binding["kind"] == "external":
            entry["cli"] = binding["cli"]
            try:
                prefix = runner.resolve_cli(binding["cli"])
                entry["resolved"] = {**runner.probe_cli(prefix), "source": _cli_source(prefix)}
            except runner.RunError as exc:
                entry["resolved"] = {"argv": None, "version": None, "error": str(exc), "source": None}
            if role == "executor":
                entry["profile"] = _profile_status(binding["profile"])
        else:
            entry["cli"] = None  # native: the host itself dispatches, nothing to resolve
        try:
            contracts.load_contract(role)
            entry["contract"] = {"ok": True, "error": None}
        except contracts.ContractError as exc:
            entry["contract"] = {"ok": False, "error": str(exc)}
        roles[role] = entry
    emit({"host": args.host, "contract_version": contract_version, "roles": roles})
    return EXIT_OK


def cmd_run(args) -> int:
    task = load_task(args.task)
    if args.role == "planner":
        _require(task, ("workflow_id", "plan_text", "decisions", "repo"))
        _align_host(task, args.host)
        result = claude.run_planner(task, flow_root=_flow_root(), on_run_id=_print_run_id)
    else:
        _require(task, ("workflow_id", "unit_id", "unit_goal", "allow_files", "deps_merged",
                        "acceptance", "scoring_commands", "risk", "repo", "worktree",
                        "branch", "base_commit", "base_branch"))
        _align_host(task, args.host)
        result = codex.execute(task, flow_root=_flow_root(), on_run_id=_print_run_id)
    emit(_brief_payload(result, args.role) if args.brief else result)
    return EXIT_OK if result.get("ok") else EXIT_FAILED


def cmd_prepare(args) -> int:
    task = load_task(args.task)
    _require(task, ("workflow_id", "target", "base", "questions", "scoring_commands"))
    if not isinstance(task["questions"], list) or not isinstance(task["scoring_commands"], list):
        raise InputError("questions and scoring_commands must be lists")
    root = _repo_root()
    evidence = _resolve_executor_evidence(task, args.executor_evidence)
    binding = _binding(args.host, "auditor")
    run_dir = state.create_run(
        _flow_root(), workflow_id=task["workflow_id"], host=args.host, role="auditor",
        unit_id=task.get("unit_id", "review"),
        repo=task.get("repo") or str(root), worktree=task.get("worktree") or str(root),
        branch=task.get("branch", "main"), base_commit=task.get("base_commit", ""),
        base_branch=task.get("base", ""),
        requested={"profile": None, "model": binding["model"], "reasoning": binding["reasoning"]},
    )
    header = {"target": task["target"], "base": task["base"], "questions": task["questions"],
              "scoring_commands": task["scoring_commands"],
              "cwd": task.get("cwd") or str(root)}
    delegation = auditor.prepare_delegation(binding, header)
    attempt_task = {"header": header, "delegation": delegation}
    if evidence:  # 与 emit 守卫对齐:未提供引用时盘上 task.json 保持旧版形态(U3 评审 S3)
        attempt_task["executor_evidence"] = evidence
    state.start_attempt(run_dir, attempt_task)
    _print_run_id(run_dir.name)
    payload = {"run_id": run_dir.name, "status": "awaiting-native-dispatch",
               "delegation_path": str(run_dir / "attempts" / "1" / "task.json"),
               "model": binding["model"], "reasoning": binding["reasoning"]}
    if evidence:  # 非 Executor 评审不提供引用时保持原输出形态,不新增恒空键
        payload["executor_evidence"] = evidence
    emit(payload)
    return EXIT_OK


def cmd_record(args) -> int:
    run_dir = _run_dir(args.run_id)
    record = state.read_run(run_dir)
    if record["manifest"]["role"] != "auditor":
        raise InputError(f"run {args.run_id} is not an auditor run")
    if record["status"]["state"] != "running":
        # 重放会覆写回报原文,使其与裁决依据脱节;收口前显式拒绝(U3 评审 S5)
        raise InputError(f"run {args.run_id} is already closed "
                         f"(state {record['status']['state']!r}); refusing to replay")
    attempt_dir = run_dir / "attempts" / str(record["status"]["attempt"])
    header = json.loads((attempt_dir / "task.json").read_text(encoding="utf-8-sig"))["header"]
    try:
        report = Path(args.result).read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise InputError(f"cannot read result file: {exc}") from exc
    binding = _binding(record["manifest"]["host"], "auditor")
    # 回报原文转存尝试目录(唯一一份原文);计量写盘不随 emit 回传,避免统计再次进上下文
    report_path = attempt_dir / "report.md"
    state.atomic_write(report_path, report)
    verdict = auditor.record_result(binding, header, report, args.evidence)
    accepted = verdict["verdict"] in ("passed", "findings")
    state.finish_attempt(run_dir, state="finished" if accepted else "failed",
                         process_exit=0, deliverable="valid" if accepted else "invalid",
                         result_data=verdict)
    metrics_path = attempt_dir / "metrics.json"
    state.atomic_write(metrics_path, json.dumps({
        "report_chars": len(report), "report_path": str(report_path),
        "note": "原生报告单独计量,record 打印的短结果不等同主会话收到的全部内容",
    }, ensure_ascii=False))
    emit({**verdict, "metrics_path": str(metrics_path)})
    return EXIT_OK if accepted else EXIT_FAILED


def cmd_status(args) -> int:
    run_dir = _run_dir(args.run_id)
    record = state.read_run(run_dir)
    record["needs_verification"] = state.needs_verification(run_dir)
    emit(record)
    return EXIT_OK


def cmd_resume(args) -> int:
    task = load_task(args.task)
    _require(task, ("unit_id", "worktree", "branch"))
    run_dir = _run_dir(args.run_id)
    result = codex.repair(task, run_dir)
    emit(_brief_payload(result, "executor") if args.brief else result)
    return EXIT_OK if result.get("ok") else EXIT_FAILED


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="agent.py", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser("doctor", help="local readiness report for one host")
    doctor.add_argument("--host", required=True, choices=contracts.HOSTS)

    run = sub.add_parser("run", help="dispatch the planner or an executor unit")
    run.add_argument("role", choices=("planner", "executor"))
    run.add_argument("--host", required=True, choices=contracts.HOSTS)
    run.add_argument("--task", required=True)
    run.add_argument("--brief", action="store_true",
                     help="return only the fields the host session needs; errors stay intact")

    prepare = sub.add_parser("prepare", help="prepare one native auditor delegation")
    prepare.add_argument("role", choices=("auditor",))
    prepare.add_argument("--host", required=True, choices=contracts.HOSTS)
    prepare.add_argument("--task", required=True)
    prepare.add_argument("--executor-evidence", dest="executor_evidence", default=None,
                         metavar="RUN_ID:ATTEMPT",
                         help="optional executor run/attempt reference to verify against")

    record = sub.add_parser("record", help="record one native auditor report")
    record.add_argument("role", choices=("auditor",))
    record.add_argument("--run-id", required=True, dest="run_id")
    record.add_argument("--result", required=True)
    record.add_argument("--evidence", choices=EVIDENCE_LEVELS, default="none")

    status = sub.add_parser("status", help="read one run record; never restarts processes")
    status.add_argument("--run-id", required=True, dest="run_id")

    resume = sub.add_parser("resume", help="resume the original executor for one repair")
    resume.add_argument("--run-id", required=True, dest="run_id")
    resume.add_argument("--task", required=True)
    resume.add_argument("--brief", action="store_true",
                        help="return only the fields the host session needs; errors stay intact")
    return parser


def main(argv: list[str]) -> int:
    args = build_parser().parse_args(argv)
    handlers = {"doctor": cmd_doctor, "run": cmd_run, "prepare": cmd_prepare,
                "record": cmd_record, "status": cmd_status, "resume": cmd_resume}
    try:
        return handlers[args.command](args)
    except (InputError, contracts.BindingError, contracts.ContractError,
            claude.PlannerError, codex.ExecutorError, auditor.AuditorError,
            runner.RunError) as exc:
        print(f"dispatch refused: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except (state.StateError, json.JSONDecodeError, OSError) as exc:
        print(f"operation failed: {exc}", file=sys.stderr)
        return EXIT_FAILED


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

"""Claude Code CLI dispatcher for the external Planner role.

build_command assembles the non-interactive ``claude -p`` argv, build_delegation
wraps the frozen planner contract and delegation header, parse_result reads the
``--output-format json`` stdout object, validate_unit_map checks the returned
candidate unit map, and run_planner orchestrates one state-recorded attempt.
Nothing here writes .flow/unit-map.md: the host reviews the candidate and
persists the map itself.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from runtime import contracts, runner, state

RECURSION_MARKER = "RULERTU_AGENT_ACTIVE"
BINDINGS = Path(__file__).resolve().parents[2] / "references" / "bindings.toml"
_PLANNER_TOOLS = "Read,Glob,Grep"

_UNIT_FIELDS = ("目标", "文件边界", "依赖", "验收与判分命令", "风险档")
# 标题与字段行同时兼容半角/全角冒号(委派头模板用全角冒号,U4 已踩过转写退化的坑)
_HEADING_RE = re.compile(r"^##\s*(U\d+)\s*[:：]\s*(\S.*)$")
_FIELD_RE = re.compile(r"^(?:-\s*)?(目标|文件边界|依赖|验收与判分命令|风险档)\s*[:：]\s*(.*)$")
_LIST_SEPARATOR_RE = re.compile(r"[,，、]")

# 委派头为冻结文案,逐字对应规格;字段模板用全角冒号,与单元图校验的双冒号兼容对应
_HEADER_LINES = (
    "## 委派头",
    "- 任务:把下方定稿方案拆成单元图。",
    "- 产出模式:返回正文(把完整单元图正文作为回报主体,不写文件)。",
    "- 单元图格式(硬要求,每个单元一节,字段行顶格):",
    "## <单元编号>: <标题>",
    "- 目标:<一句话>",
    "- 文件边界:<逗号或顿号分隔的路径清单>",
    "- 依赖:<逗号或顿号分隔的单元编号,无依赖写 无>",
    "- 验收与判分命令:<每条验收附一条命令,以退出码为结论>",
    "- 风险档:<普通|高危>,高危附触发判据",
)


class PlannerError(ValueError):
    """Refused dispatch or unusable planner output."""


def build_command(prefix: list[str], *, model: str) -> list[str]:
    """Assemble the non-interactive planner argv: read-only tools, JSON stdout."""
    return [*prefix, "-p", "--model", model, "--tools", _PLANNER_TOOLS, "--output-format", "json"]


def _indented(text: str) -> list[str]:
    return [f"  {line}" if line else "" for line in text.splitlines()]


def build_delegation(contract: str, plan_text: str, decisions: str) -> str:
    """Assemble the planner delegation: full contract, separator, frozen header."""
    lines = [
        contract.rstrip("\n"),
        "",
        "---",
        "",
        *_HEADER_LINES,
        "- 已裁决取舍:",
        *_indented(decisions),
        "- 定稿方案:",
        *_indented(plan_text),
    ]
    return "\n".join(lines) + "\n"


def _result_entry(data) -> dict | None:
    """定位结果条目:真实 CLI 输出为消息流数组时取最后一个 result 元素(ZCode 实测发现 3)。"""
    if isinstance(data, list):
        entries = [item for item in data if isinstance(item, dict) and item.get("type") == "result"]
        return entries[-1] if entries else None
    if isinstance(data, dict) and data.get("type") == "result":
        return data
    return None


def _observed_model(entry: dict) -> str | None:
    """从结果条目提取实际模型:modelUsage 键(多模型取成本最大者)优先,回退顶层 model。"""
    usage = entry.get("modelUsage")
    if isinstance(usage, dict) and usage:
        return max(usage, key=lambda key: usage[key].get("costUSD", 0) if isinstance(usage[key], dict) else 0)
    model = entry.get("model")
    return model if isinstance(model, str) and model.strip() else None


def _model_matches(observed: str, expected: str) -> bool:
    """模型归一比较:provider 前缀、[1M] 上下文后缀与大小写不影响判定(ZCode 实测发现 3)。"""
    tail = observed.strip().rsplit("/", 1)[-1].strip().lower()
    tail = re.sub(r"\[.*\]$", "", tail).strip()
    return tail == expected.strip().lower()


def parse_result(raw_text: str) -> dict:
    """Extract {"result", "session_id", "model_observed", "raw"} from one ``--output-format json`` stdout.

    Accepts both the single result object and the real CLI message-stream array.
    """
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise PlannerError(f"planner stdout is not valid JSON: {exc}") from exc
    entry = _result_entry(data)
    if entry is None and isinstance(data, dict):
        entry = data if isinstance(data.get("result"), str) else None  # 旧单对象格式兼容
    if entry is None:
        kind = type(data).__name__
        raise PlannerError(f"planner stdout has no result entry: {kind}")
    if not isinstance(entry.get("result"), str):
        raise PlannerError("planner result entry has no string field: result")
    session_id = entry.get("session_id")
    if not isinstance(session_id, str):
        session_id = None
    return {"result": entry["result"], "session_id": session_id,
            "model_observed": _observed_model(entry), "raw": data}


def _split_list(value: str) -> list[str]:
    return [item.strip() for item in _LIST_SEPARATOR_RE.split(value) if item.strip()]


def _find_cycle(units: list[dict]) -> str | None:
    """Return one unit id sitting on a dependency cycle (iterative DFS), or None."""
    ids = {unit["id"] for unit in units}
    graph = {unit["id"]: [dep for dep in unit["deps"] if dep in ids] for unit in units}
    white, gray, black = 0, 1, 2
    color = dict.fromkeys(ids, white)
    for root in graph:
        if color[root]:
            continue
        color[root] = gray
        stack = [(root, iter(graph[root]))]
        while stack:
            node, edges = stack[-1]
            for dep in edges:
                if color[dep] == gray:
                    return dep
                if color[dep] == white:
                    color[dep] = gray
                    stack.append((dep, iter(graph[dep])))
                    break
            else:
                color[node] = black
                stack.pop()
    return None


def validate_unit_map(text: str) -> dict:
    """Validate a candidate unit map; every problem lands in errors, nothing raises.

    Checks in order: at least one unit section, five field lines present and
    non-empty, risk level in {普通, 高危}, no duplicate ids, no unknown
    dependency, no dependency cycle (DFS), no file claimed by two units.
    """
    errors: list[str] = []
    entries: list[dict] = []
    current: dict | None = None
    for line in text.splitlines():
        heading = _HEADING_RE.match(line)
        if heading:
            if current is not None:
                entries.append(current)
            current = {"id": heading.group(1), "title": heading.group(2).strip(),
                       "values": dict.fromkeys(_UNIT_FIELDS, None)}
            continue
        if current is not None:
            field = _FIELD_RE.match(line)
            if field:
                current["values"][field.group(1)] = field.group(2).strip()
    if current is not None:
        entries.append(current)

    if not entries:
        errors.append("no unit section found: need at least one '## U<n>: <title>' heading")
        return {"valid": False, "errors": errors, "units": []}

    units = []
    for entry in entries:
        uid, values = entry["id"], entry["values"]
        # 1/2. 五项字段行齐全且非空
        for label in _UNIT_FIELDS:
            value = values[label]
            if value is None:
                errors.append(f"unit {uid}: missing field {label}")
            elif not value:
                errors.append(f"unit {uid}: empty field {label}")
        # 3. 风险档 ∈ {普通, 高危};高危可附触发判据文字
        risk = values["风险档"] or ""
        if risk and risk != "普通" and not risk.startswith("高危"):
            errors.append(f"unit {uid}: invalid risk level: {risk!r}")
        units.append({
            "id": uid,
            "title": entry["title"],
            "goal": values["目标"] or "",
            "files": _split_list(values["文件边界"] or ""),
            "deps": [] if values["依赖"] == "无" else _split_list(values["依赖"] or ""),
            "acceptance": values["验收与判分命令"] or "",
            "risk": risk,
        })

    # 4. 重复编号
    seen: set[str] = set()
    for uid in (unit["id"] for unit in units):
        if uid in seen:
            errors.append(f"duplicate unit id: {uid}")
        seen.add(uid)

    # 5. 依赖引用未知编号
    for unit in units:
        for dep in unit["deps"]:
            if dep not in seen:
                errors.append(f"unit {unit['id']}: dependency on unknown unit: {dep}")

    # 6. 依赖成环(DFS)
    cycle = _find_cycle(units)
    if cycle is not None:
        errors.append(f"dependency cycle detected involving unit {cycle}")

    # 7. 文件冲突:一个文件只归属一个单元
    owner: dict[str, str] = {}
    for unit in units:
        for path in unit["files"]:
            if path not in owner:
                owner[path] = unit["id"]
            elif owner[path] != unit["id"]:
                errors.append(f"file claimed by multiple units: {path} ({owner[path]} and {unit['id']})")

    return {"valid": not errors, "errors": errors, "units": units}


def run_planner(task: dict, *, flow_root: Path, timeout: float | None = None,
                heartbeat: float | None = None, cli_path: str | None = None,
                on_run_id=None) -> dict:
    """Dispatch one planner attempt end to end; never writes .flow/unit-map.md.

    Success returns {"ok", "run_id", "session_id", "units", "unit_map",
    "unit_count", "candidate_path", "model_observed", "model_match", "valid",
    "errors"} and persists the full candidate body to the attempt directory;
    any failure (non-zero exit, unusable stdout, invalid map) closes the
    attempt as failed/invalid and returns {"ok", "run_id", "errors", "valid",
    "model_observed", "model_match"} so no candidate body can ever shadow the
    previous unit map. model_match=None means the CLI output carried no
    readable model info (never claim binding compliance from it).
    """
    if os.environ.get(RECURSION_MARKER):
        raise PlannerError("nested dispatch refused")
    # seconds 求值前置到绑定解析与任何记录写入之前:非法 env 值直接抛 RunError,不留 running 残留
    timeout = timeout or runner.seconds("RULERTU_PLANNER_TIMEOUT", 1800)
    heartbeat = heartbeat or runner.seconds("RULERTU_PLANNER_HEARTBEAT", 60)
    bindings = contracts.load_bindings(BINDINGS)
    binding = contracts.binding_for(bindings, task["host"], "planner")
    prefix = runner.resolve_cli(binding["cli"], explicit=cli_path)
    contract = contracts.load_contract("planner")
    delegation = build_delegation(contract, task["plan_text"], task["decisions"])

    run_dir = state.create_run(
        flow_root,
        workflow_id=task["workflow_id"],
        host=task["host"],
        role="planner",
        unit_id="unit-map",
        repo=task["repo"],
        worktree=task.get("worktree", task["repo"]),
        branch=task.get("branch", "main"),
        base_commit=task.get("base_commit", "HEAD"),
        base_branch=task.get("branch", "main"),
        requested={"profile": binding["profile"], "model": binding["model"],
                   "reasoning": binding["reasoning"]},
    )
    if on_run_id:
        on_run_id(run_dir.name)  # 启动前立即向主控暴露 run ID,便于并行跟踪
    attempt = state.start_attempt(run_dir, {"delegation": delegation})
    code = runner.run_events(
        build_command(prefix, model=binding["model"]),
        cwd=task["repo"],
        stdin_text=delegation,
        events_path=attempt / "events.jsonl",
        stderr_path=attempt / "stderr.log",
        timeout=timeout,
        heartbeat=heartbeat,
        label="Claude Planner",
        env={**os.environ, RECURSION_MARKER: "1"},
    )

    events_text = (attempt / "events.jsonl").read_text(encoding="utf-8", errors="replace")
    errors: list[str] = []
    units: list[dict] = []
    session_id = None
    result_text = None
    model_observed = None
    try:
        parsed = parse_result(events_text)
        session_id = parsed["session_id"]
        result_text = parsed["result"]
        model_observed = parsed["model_observed"]
        report = validate_unit_map(result_text)
        errors = list(report["errors"])
        units = list(report["units"])
    except PlannerError as exc:
        errors = [str(exc)]
    if code != 0:
        errors.append(f"planner process exited with code {code}")
    valid = code == 0 and not errors and result_text is not None
    # 模型回读核对(ZCode 实测发现 3):observed 为 None 时未观测不宣称;不符时如实标记
    # model_match=False 但不阻断——单元图质量由五项/无环/边界机械校验,模型落实问题报告主会话处置
    model_match = (None if model_observed is None
                   else _model_matches(model_observed, binding["model"]))

    if not valid:
        state.finish_attempt(run_dir, state="failed", process_exit=code,
                             deliverable="invalid", result_data={"errors": errors,
                                                                 "model_observed": model_observed})
        return {"ok": False, "run_id": run_dir.name, "errors": errors, "valid": False,
                "model_observed": model_observed, "model_match": model_match}

    # brief-reports U2:候选图完整正文原子落盘本次尝试目录,宿主按需读取全文;
    # 失败路径不写文件、不返回候选路径,旧尝试的候选不受影响,unit-map.md 仍由宿主写入
    candidate = attempt / "unit-map-candidate.md"
    state.atomic_write(candidate, result_text)
    state.finish_attempt(run_dir, state="finished", process_exit=code, deliverable="valid",
                         result_data={"session_id": session_id, "units": units,
                                      "candidate_path": str(candidate),
                                      "model_observed": model_observed, "errors": []})
    return {"ok": True, "run_id": run_dir.name, "session_id": session_id, "units": units,
            "unit_map": result_text, "unit_count": len(units),
            "candidate_path": str(candidate), "valid": True, "errors": [],
            "model_observed": model_observed, "model_match": model_match}

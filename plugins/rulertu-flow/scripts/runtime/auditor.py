"""Delegation assembly and report verification for the native Auditor role.

The host session actually dispatches the native Auditor as an independent
subagent; this module only prepares the delegation text and verifies the
returned report. Pure functions: no process launches, no file writes.
brief-reports U1:判分命令在委派中带稳定序号 C1…,回报按序号逐项对应退出码
(旧报告按命令原文无歧义匹配兼容);缺失、重复冲突、替换、无法匹配均不通过。
故障追溯独立成结论(未触发/已查明/未查明),不改变 verdict、不计入必修。
"""
from __future__ import annotations

import re

from runtime import contracts

EVIDENCE_LEVELS = ("none", "text-only", "interface-evidence")

# 固定分节(标题允许 "## 名称" 或 "## 名称:值",如 "## 结论:通过")
_REQUIRED_SECTIONS = ("评审对象", "对比基点", "判分复跑", "必修", "建议", "未核实范围", "结论")

_REASON_NO_EVIDENCE = "缺少独立调用证据"
_REASON_TEXT_ONLY = "只有请求文本,无法验证配置已传入"
_REASON_MISMATCH = "报告与委派不符"
_REASON_EXIT_CONFLICT = "判分未通过却宣称通过"
_REASON_INCOMPLETE = "评审者自报未完成"
_REASON_MODEL_CONFLICT = "实际配置与指定冲突"

_EXIT_CODE = re.compile(r"退出码\D*?(\d+)")
_CLAIMED_MODEL = re.compile(r"模型[:：\s]*([^\s]+)")
_HEAD_COLONS = (":", chr(0xFF1A))  # 半角冒号与全角冒号(U+FF1A),显式构造防止转写退化
_MANDATORY_PLACEHOLDERS = ("无", "None")  # 防御中文习惯占位写法
_CHECK_ID = re.compile(r"\bC(\d+)\b")
# 序号只认前缀形态(C1:/C1 、C1 …),判分命令自身含 C<数字> 令牌(pytest -k C2)不误提
_CHECK_PREFIX = re.compile(r"^\s*-?\s*C(\d+)\s*[:：、,，]?\s*")
_FINDING_ID = re.compile(r"\bF(\d+)\b")
_TRACE_DETAIL = re.compile(r"[(（](?:证据|缺口)[:：]([^)）]+)[)）]")
_TRACE_RESOLVED = "已查明"
_TRACE_UNRESOLVED = "未查明"

TRACE_NOT_TRIGGERED = {"status": "not-triggered", "evidence": [], "gaps": []}


class AuditorError(ValueError):
    """Incomplete delegation header or unknown dispatch evidence level."""


def _validate_header(header: dict) -> None:
    if not isinstance(header, dict):
        raise AuditorError("header must be a dict")
    for field in ("target", "base", "cwd"):
        value = header.get(field)
        if not isinstance(value, str) or not value.strip():
            raise AuditorError(f"header field required and non-empty: {field}")
    for field in ("questions", "scoring_commands"):
        value = header.get(field)
        if not isinstance(value, list) or not value:
            raise AuditorError(f"header field required as non-empty list: {field}")
        if any(not isinstance(item, str) or not item.strip() for item in value):
            raise AuditorError(f"header field items must be non-empty strings: {field}")


def prepare_delegation(binding: dict, header: dict) -> str:
    """Assemble the full delegation text: auditor contract plus the delegation header."""
    _validate_header(header)
    contract = contracts.load_contract("auditor")
    questions = "\n".join(f"{index}. {item}" for index, item in enumerate(header["questions"], 1))
    # 判分命令带稳定序号:回报按序号逐项对应,漏项/替换无法靠条目数或顺序抵消
    commands = "\n".join(
        f"  - C{index}: {item}" for index, item in enumerate(header["scoring_commands"], 1))
    reasoning = binding.get("reasoning") or "未指定"
    lines = [
        contract.rstrip("\n"),
        "",
        "---",
        "",
        "## 委派头(独立会话按此执行)",
        "",
        f"- 评审对象:{header['target']}",
        f"- 对比基点:{header['base']}",
        "- 问题清单:",
        questions,
        f"- 判分命令(在 {header['cwd']} 运行,以退出码为结论;序号 C1、C2… 与本清单一一对应):",
        commands,
        f"- 派发配置:模型 {binding['model']} / 推理档 {reasoning}",
        "- 回报格式(硬要求,缺段视为未完成):分节标题行顶格不缩进,回报必须包含以下分节:",
        "## 评审对象",
        "## 对比基点",
        "## 判分复跑",
        "## 必修",
        "## 建议",
        "## 未核实范围",
        "## 结论:通过 或 结论:未完成",
        "- 判分复跑段中每条判分命令必须带序号(C1、C2…)并在其后写明 `退出码 <数字>`;",
        "- 评审对象与对比基点分节必须逐字包含委派头给出的原文(不转写、不加粗、不插叙),供机器核对;",
        "- 有过程故障需说明原因时,增加分节 `## 故障追溯`,按必修编号逐条写"
        " `F1:已查明(证据:<位置>)` 或 `F1:未查明(缺口:<缺什么>)`;",
        "- 无必修项时必修段留空,不要写『无』;",
        "- 回报必须包含一行 `派发配置:模型 <实际模型>`。",
    ]
    return "\n".join(lines) + "\n"


def _split_sections(report_text: str) -> list[tuple[str, str]]:
    """Parse the report into (title, body) pairs at '## ' heading lines."""
    sections: list[tuple[str, str]] = []
    title: str | None = None
    body: list[str] = []
    for line in report_text.splitlines():
        if line.startswith("## "):
            if title is not None:
                sections.append((title, "\n".join(body)))
            title, body = line[3:].strip(), []
        elif title is not None:
            body.append(line)
    if title is not None:
        sections.append((title, "\n".join(body)))
    return sections


def _title_is(title: str, name: str) -> bool:
    return title == name or any(title.startswith(f"{name}{colon}") for colon in _HEAD_COLONS)


def _find_section(sections: list[tuple[str, str]], name: str) -> str | None:
    for title, body in sections:
        if _title_is(title, name):
            return body
    return None


def _section_title(sections: list[tuple[str, str]], name: str) -> str | None:
    for title, _body in sections:
        if _title_is(title, name):
            return title
    return None


def _concluded(title: str | None) -> str | None:
    """Read the conclusion from the heading line itself; None when unrecognizable."""
    if title is None:
        return None
    if "未完成" in title:
        return "未完成"
    if "通过" in title:
        return "通过"
    return None


def _mandatory_findings(sections: list[tuple[str, str]]) -> int:
    body = _find_section(sections, "必修")
    if body is None:
        return 0
    lines = [line.strip() for line in body.splitlines()]
    return sum(1 for line in lines if line and line not in _MANDATORY_PLACEHOLDERS)


def _finding_ids(sections: list[tuple[str, str]]) -> list[str]:
    """必修段的 F 编号清单(占位行除外),供追溯按编号关联。"""
    body = _find_section(sections, "必修") or ""
    ids: list[str] = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped or stripped in _MANDATORY_PLACEHOLDERS:
            continue
        match = _FINDING_ID.search(line)
        if match and f"F{match.group(1)}" not in ids:
            ids.append(f"F{match.group(1)}")
    return ids


def _claimed_model(report_text: str) -> str | None:
    for line in report_text.splitlines():
        if "派发配置" in line:
            match = _CLAIMED_MODEL.search(line)
            if match:
                return match.group(1)
    return None


def _model_matches(observed: str, expected: str) -> bool:
    """模型声明与指定归一比较:取最后一段、忽略大小写。

    兼容完整 provider id(account:…/GLM-5.4)与大小写转写(GLM-5.4 vs glm-5.4);
    不同模型仍判冲突(ZCode 实测发现 2 的配套核对)。
    """
    tail = observed.strip().rsplit("/", 1)[-1].strip().lower()
    return tail == expected.strip().lower()


def _blocked(reasons: list[str], *, model_status: str = "unknown",
             model_observed: str | None = None, mandatory: int = 0,
             checks: dict | None = None, trace: dict | None = None,
             findings: list[str] | None = None) -> dict:
    return {"verdict": "blocked", "reasons": reasons,
            "model_status": model_status, "model_observed": model_observed,
            "mandatory_findings": mandatory,
            "findings": findings if findings is not None else [],
            "checks": checks or {},
            "trace": trace if trace is not None else dict(TRACE_NOT_TRIGGERED)}


def _normalized_command(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip())


def _command_matches(entry_text: str, delegated: str) -> bool:
    """命令原文一致,或回报行是委派命令的转写(含委派命令全文)。"""
    entry = _normalized_command(entry_text)
    target = _normalized_command(delegated)
    return entry == target or target in entry


def _parse_rerun(body: str) -> list[dict]:
    """判分复跑段逐条解析:每条 = 命令文本 + 其后的退出码;序号可在任一行。

    支持「命令行 + 下一行退出码」与「命令 → 退出码 N」同行两种形态,后者覆盖旧报告。
    """
    entries: list[dict] = []
    command: str | None = None
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _EXIT_CODE.search(line)
        if match:
            head = line[:match.start()].rstrip(" \t->—→:：").strip()
            if head and _CHECK_PREFIX.sub("", head).strip():
                command = head  # 同行形态且确有命令原文;裸序号行不覆盖前面的命令行
            id_match = _CHECK_PREFIX.match(line) or (command and _CHECK_PREFIX.match(command))
            entries.append({"id": f"C{id_match.group(1)}" if id_match else None,
                            "command": command, "code": int(match.group(1))})
            command = None
        else:
            command = line
    return entries


def _bind_entries(entries: list[dict], scoring_commands: list[str]) -> tuple[dict, list[str], list[str]]:
    """按序号(或旧式命令原文)把每条回报绑定到委派判分命令。

    返回 (checks 映射, 缺失清单, 错误清单)。同序号重复且退出码相同取其一;
    相互冲突计为错误;重复不能抵消缺失,两者任一存在即不通过。
    """
    spec = {f"C{index}": item for index, item in enumerate(scoring_commands, 1)}
    bound: dict[str, list[int]] = {}
    failed_keys: set[str] = set()  # 已因绑定错误单独报过根因的序号,不再重复计缺项
    errors: list[str] = []
    for entry in entries:
        key = entry["id"]
        if key is not None:
            if key not in spec:
                errors.append(f"回报序号 {key} 不在委派判分清单中")
                continue
            failed_keys.add(key)
            reported = _normalized_command(_CHECK_PREFIX.sub("", entry["command"] or ""))
            if not reported:
                # 裸序号条目(无命令原文)无法核对替换,不得短路放行(U1 评审 F1)
                errors.append(f"{key} 回报缺少命令原文,无法核对是否与委派一致")
                continue
            if not _command_matches(reported, spec[key]):
                errors.append(f"{key} 回报的命令与委派不符,疑似替换")
                continue
        else:
            text = entry["command"]
            if not text:
                errors.append("判分复跑存在只有退出码、无法对应判分命令的行")
                continue
            candidates = [name for name, item in spec.items()
                          if _command_matches(_CHECK_PREFIX.sub("", text), item)]
            if len(candidates) != 1:
                if candidates:
                    errors.append("回报命令可对应多条委派判分命令,无法无歧义匹配:"
                                  + "、".join(candidates))
                else:
                    errors.append("回报命令无法对应任何委派判分命令")
                continue
            key = candidates[0]
        bound.setdefault(key, []).append(entry["code"])
    missing = [name for name in spec if name not in bound and name not in failed_keys]
    for name, codes in bound.items():
        if len(set(codes)) > 1:
            errors.append(f"{name} 重复回报且退出码相互冲突:{codes}")
    checks = {name: bound[name][0] for name in spec if name in bound}
    return checks, missing, errors


def _parse_trace(sections: list[tuple[str, str]], finding_ids: list[str],
                 mandatory: int) -> dict:
    """独立的故障追溯结论:未触发/已查明/未查明,附证据位置或缺口。

    追溯说明只影响本结论,不改变验收 verdict,也不计入必修条数。
    """
    body = _find_section(sections, "故障追溯")
    evidence: list[str] = []
    gaps: list[str] = []
    covered: set[str] = set()
    if body is not None:
        for raw in body.splitlines():
            line = raw.strip()
            if not line:
                continue
            match = _FINDING_ID.search(line)
            fid = f"F{match.group(1)}" if match else None
            detail = _TRACE_DETAIL.search(line)
            detail_text = detail.group(1).strip() if detail else None
            if _TRACE_UNRESOLVED in line:
                if fid:
                    covered.add(fid)
                gaps.append(detail_text or f"{fid or '追溯条目'} 未查明")
            elif _TRACE_RESOLVED in line:
                # 「已查明」必须编号对应真实必修项才充当证据,防止不相关编号冒充已覆盖(U1 评审 F2)
                if fid and fid in finding_ids:
                    covered.add(fid)
                    evidence.append(detail_text or line)
                elif fid:
                    gaps.append(f"追溯编号 {fid} 不对应任何必修项")
                else:
                    gaps.append(f"追溯条目缺少 F 编号:{line[:40]}")
            else:
                gaps.append(f"追溯条目无法辨识:{line[:40]}")
        if not evidence and not gaps:
            gaps.append("故障追溯段没有可解析条目")
    if body is None and not finding_ids and mandatory == 0:
        return {"status": "not-triggered", "evidence": [], "gaps": []}
    if mandatory > 0 and not finding_ids:
        # 编号缺口与追溯段存在与否无关,否则同一情形随追溯段在场翻转结论(U1 评审 F2)
        gaps.append("必修项未按 F 编号列出,追溯无法关联")
    gaps.extend(f"{fid} 缺追溯说明" for fid in finding_ids if fid not in covered)
    status = "resolved" if evidence and not gaps else "unresolved"
    return {"status": status, "evidence": evidence, "gaps": gaps}


def record_result(binding: dict, header: dict, report_text: str, dispatch_evidence: str) -> dict:
    """Verify an auditor report against the delegation; never trusts local config alone."""
    if dispatch_evidence not in EVIDENCE_LEVELS:
        raise AuditorError(f"unknown dispatch_evidence: {dispatch_evidence!r}")
    if dispatch_evidence == "none":
        return _blocked([_REASON_NO_EVIDENCE])
    if dispatch_evidence == "text-only":
        return _blocked([_REASON_TEXT_ONLY])

    sections = _split_sections(report_text)
    missing = [name for name in _REQUIRED_SECTIONS if _find_section(sections, name) is None]
    if missing:
        return _blocked([f"报告缺少固定分节:{'、'.join(missing)}"])

    target_body = _find_section(sections, "评审对象") or ""
    base_body = _find_section(sections, "对比基点") or ""
    if header["target"] not in target_body or header["base"] not in base_body:
        return _blocked([_REASON_MISMATCH])

    rerun_body = _find_section(sections, "判分复跑") or ""
    entries = _parse_rerun(rerun_body)
    checks, missing_checks, bind_errors = _bind_entries(entries, header["scoring_commands"])
    if missing_checks:
        bind_errors.append("判分复跑缺少退出码:" + "、".join(missing_checks))
    if bind_errors:
        return _blocked(["判分复跑与委派逐项不符:" + ";".join(bind_errors)], checks=checks)

    conclusion = _concluded(_section_title(sections, "结论"))
    if conclusion == "通过" and any(code != 0 for code in checks.values()):
        return _blocked([_REASON_EXIT_CONFLICT], checks=checks)
    if conclusion is None:
        return _blocked(["结论行无法辨识(需写 结论:通过 或 结论:未完成)"], checks=checks)
    if conclusion == "未完成":
        finding_ids = _finding_ids(sections)
        mandatory = _mandatory_findings(sections)
        result = _blocked([_REASON_INCOMPLETE], mandatory=mandatory, checks=checks)
        result["findings"] = finding_ids
        result["trace"] = _parse_trace(sections, finding_ids, mandatory)
        return result

    model_observed = _claimed_model(report_text)
    if model_observed is None:
        return _blocked(["派发配置声明缺失,实际模型不可确认"], checks=checks)
    if not _model_matches(model_observed, binding["model"]):
        return _blocked([_REASON_MODEL_CONFLICT],
                        model_status="conflict", model_observed=model_observed, checks=checks)

    mandatory = _mandatory_findings(sections)
    finding_ids = _finding_ids(sections)
    verdict = "findings" if mandatory > 0 else "passed"
    return {"verdict": verdict, "reasons": [], "model_status": "confirmed",
            "model_observed": model_observed, "mandatory_findings": mandatory,
            "findings": finding_ids, "checks": checks,
            "trace": _parse_trace(sections, finding_ids, mandatory)}

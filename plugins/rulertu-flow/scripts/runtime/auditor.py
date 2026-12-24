"""Delegation assembly and report verification for the native Auditor role.

The host session actually dispatches the native Auditor as an independent
subagent; this module only prepares the delegation text and verifies the
returned report. Pure functions: no process launches, no file writes.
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
_CLAIMED_MODEL = re.compile(r"模型[:：\s]*([^\s/]+)")
_HEAD_COLONS = (":", chr(0xFF1A))  # 半角冒号与全角冒号(U+FF1A),显式构造防止转写退化
_MANDATORY_PLACEHOLDERS = ("无", "None")  # 防御中文习惯占位写法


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
    commands = "\n".join(f"- {item}" for item in header["scoring_commands"])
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
        f"- 判分命令(在 {header['cwd']} 运行,以退出码为结论):",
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
        "- 判分复跑段中每条判分命令后必须写明 `退出码 <数字>`;",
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


def _claimed_model(report_text: str) -> str | None:
    for line in report_text.splitlines():
        if "派发配置" in line:
            match = _CLAIMED_MODEL.search(line)
            if match:
                return match.group(1)
    return None


def _blocked(reasons: list[str], *, model_status: str = "unknown",
             model_observed: str | None = None, mandatory: int = 0) -> dict:
    return {"verdict": "blocked", "reasons": reasons,
            "model_status": model_status, "model_observed": model_observed,
            "mandatory_findings": mandatory}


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
    # 多条判分命令时每条都写退出码;任一非零即判分未通过
    exit_codes = [int(match.group(1)) for match in _EXIT_CODE.finditer(rerun_body)]
    if not exit_codes:
        return _blocked(["判分复跑缺少退出码数字"])
    conclusion = _concluded(_section_title(sections, "结论"))
    if conclusion == "通过" and any(code != 0 for code in exit_codes):
        return _blocked([_REASON_EXIT_CONFLICT])
    if conclusion is None:
        return _blocked(["结论行无法辨识(需写 结论:通过 或 结论:未完成)"])
    if conclusion == "未完成":
        return _blocked([_REASON_INCOMPLETE], mandatory=_mandatory_findings(sections))

    model_observed = _claimed_model(report_text)
    if model_observed is None:
        return _blocked(["派发配置声明缺失,实际模型不可确认"])
    if model_observed != binding["model"]:
        return _blocked([_REASON_MODEL_CONFLICT],
                        model_status="conflict", model_observed=model_observed)

    mandatory = _mandatory_findings(sections)
    verdict = "findings" if mandatory > 0 else "passed"
    return {"verdict": verdict, "reasons": [], "model_status": "confirmed",
            "model_observed": model_observed, "mandatory_findings": mandatory}

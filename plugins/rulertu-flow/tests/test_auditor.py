"""U4: native Auditor delegation assembly and report verification.

The host actually dispatches the native Auditor; auditor.py only assembles the
delegation text and verifies the returned report as pure functions.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import auditor, contracts  # noqa: E402

BINDING = {"role": "auditor", "kind": "native", "cli": None, "profile": None,
           "model": "glm-5.4", "reasoning": "max"}

HEADER = {
    "target": "plugins/rulertu-flow/scripts/runtime/auditor.py",
    "base": "origin/main",
    "questions": ["必修项是否逐条对应单元目标?", "是否存在范围外改动?"],
    "cwd": "C:/work/rulertu-flow",
    "scoring_commands": ["python -m unittest discover -s plugins/rulertu-flow/tests -v"],
}

# 全角冒号显式构造,防止源码转写退化成半角(0x3A)造成假阴性
FULLWIDTH_COLON = chr(0xFF1A)


def make_report(*, target=None, base=None, exit_code="0", conclusion="通过",
                mandatory="", model_line="- 派发配置:模型 glm-5.4 / 推理档 max",
                drop=None, rerun=None) -> str:
    """Build a realistic Chinese sectioned auditor report; overrides mutate one copy."""
    target = HEADER["target"] if target is None else target
    base = HEADER["base"] if base is None else base
    if rerun is None:
        rerun = ("python -m unittest discover -s plugins/rulertu-flow/tests -v\n"
                 f"退出码 {exit_code}\n{model_line}").strip()
    bodies = {
        "评审对象": target,
        "对比基点": base,
        "判分复跑": rerun,
        "必修": mandatory,
        "建议": "补充边界用例覆盖回报解析。",
        "未核实范围": "宿主端实际派发行为未在本会话验证。",
    }
    lines: list[str] = []
    for name in ("评审对象", "对比基点", "判分复跑", "必修", "建议", "未核实范围"):
        if drop == name:
            continue
        lines.append(f"## {name}")
        if bodies[name]:
            lines.append(bodies[name])
        lines.append("")
    if drop != "结论":
        lines.append(f"## 结论:{conclusion}")
        lines.append("")
    return "\n".join(lines)


class PrepareDelegationTests(unittest.TestCase):
    def test_full_header_renders_contract_and_all_fields(self):
        text = auditor.prepare_delegation(BINDING, HEADER)
        self.assertIn(contracts.load_contract("auditor").rstrip(), text)
        self.assertIn("## 委派头(独立会话按此执行)", text)
        self.assertIn(f"- 评审对象:{HEADER['target']}", text)
        self.assertIn(f"- 对比基点:{HEADER['base']}", text)
        self.assertIn("- 问题清单:", text)
        self.assertIn(f"1. {HEADER['questions'][0]}", text)
        self.assertIn(f"2. {HEADER['questions'][1]}", text)
        self.assertIn(f"- 判分命令(在 {HEADER['cwd']} 运行,以退出码为结论):", text)
        self.assertIn(f"- {HEADER['scoring_commands'][0]}", text)

    def test_dispatch_config_renders_model_and_reasoning(self):
        text = auditor.prepare_delegation(BINDING, HEADER)
        self.assertIn("- 派发配置:模型 glm-5.4 / 推理档 max", text)

    def test_missing_reasoning_renders_placeholder(self):
        binding = {**BINDING, "reasoning": None}
        text = auditor.prepare_delegation(binding, HEADER)
        self.assertIn("- 派发配置:模型 glm-5.4 / 推理档 未指定", text)

    def test_return_format_sections_are_required_in_delegation(self):
        text = auditor.prepare_delegation(BINDING, HEADER)
        for section in ("评审对象", "对比基点", "判分复跑", "必修", "建议", "未核实范围"):
            self.assertIn(f"\n## {section}\n", text)
        self.assertIn("\n## 结论:通过 或 结论:未完成\n", text)
        self.assertIn("分节标题行顶格不缩进", text)
        self.assertIn("每条判分命令后必须写明", text)
        self.assertIn("退出码 <数字>", text)
        self.assertIn("无必修项时必修段留空,不要写『无』", text)
        self.assertIn("派发配置:模型 <实际模型>", text)

    def test_incomplete_header_is_refused(self):
        cases = {
            "missing target": {k: v for k, v in HEADER.items() if k != "target"},
            "blank target": {**HEADER, "target": "  "},
            "missing base": {k: v for k, v in HEADER.items() if k != "base"},
            "blank base": {**HEADER, "base": ""},
            "missing cwd": {k: v for k, v in HEADER.items() if k != "cwd"},
            "blank cwd": {**HEADER, "cwd": " "},
            "missing scoring_commands": {k: v for k, v in HEADER.items() if k != "scoring_commands"},
            "empty scoring_commands": {**HEADER, "scoring_commands": []},
            "non-list scoring_commands": {**HEADER, "scoring_commands": "python -m unittest"},
            "blank scoring item": {**HEADER, "scoring_commands": ["python -m unittest", " "]},
            "missing questions": {k: v for k, v in HEADER.items() if k != "questions"},
            "empty questions": {**HEADER, "questions": []},
            "non-list questions": {**HEADER, "questions": "single"},
            "blank question item": {**HEADER, "questions": ["ok", "  "]},
        }
        for label, header in cases.items():
            with self.subTest(label=label):
                with self.assertRaises(auditor.AuditorError):
                    auditor.prepare_delegation(BINDING, header)


class RecordResultTests(unittest.TestCase):
    def test_passing_report_with_interface_evidence_passes(self):
        result = auditor.record_result(BINDING, HEADER, make_report(), "interface-evidence")
        self.assertEqual(result, {"verdict": "passed", "reasons": [],
                                  "model_status": "confirmed", "model_observed": "glm-5.4",
                                  "mandatory_findings": 0})

    def test_no_dispatch_evidence_is_blocked(self):
        result = auditor.record_result(BINDING, HEADER, make_report(), "none")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("缺少独立调用证据", result["reasons"][0])
        self.assertEqual(result["model_status"], "unknown")
        self.assertIsNone(result["model_observed"])
        self.assertEqual(result["mandatory_findings"], 0)

    def test_text_only_evidence_is_blocked(self):
        result = auditor.record_result(BINDING, HEADER, make_report(), "text-only")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("只有请求文本", result["reasons"][0])
        self.assertEqual(result["model_status"], "unknown")

    def test_missing_required_section_is_blocked(self):
        for dropped in ("评审对象", "对比基点", "判分复跑", "必修", "建议", "未核实范围", "结论"):
            with self.subTest(dropped=dropped):
                result = auditor.record_result(
                    BINDING, HEADER, make_report(drop=dropped), "interface-evidence")
                self.assertEqual(result["verdict"], "blocked")
                self.assertIn(dropped, result["reasons"][0])

    def test_mismatched_target_or_base_is_blocked(self):
        for label, kwargs in (("target", dict(target="other/unrelated.py")),
                              ("base", dict(base="origin/other"))):
            with self.subTest(label=label):
                result = auditor.record_result(
                    BINDING, HEADER, make_report(**kwargs), "interface-evidence")
                self.assertEqual(result["verdict"], "blocked")
                self.assertIn("报告与委派不符", result["reasons"][0])

    def test_nonzero_exit_with_passing_conclusion_is_blocked(self):
        result = auditor.record_result(
            BINDING, HEADER, make_report(exit_code="2"), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("判分未通过却宣称通过", result["reasons"][0])

    def test_nonzero_exit_in_later_command_of_several_is_blocked(self):
        rerun = ("python -m unittest discover -s plugins/rulertu-flow/tests -p test_a.py -v\n退出码 0\n"
                 "python -m unittest discover -s plugins/rulertu-flow/tests -p test_b.py -v\n退出码 3\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("判分未通过却宣称通过", result["reasons"][0])

    def test_missing_exit_code_digit_is_blocked(self):
        report = make_report().replace("退出码 0\n", "")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("退出码", result["reasons"][0])

    def test_self_reported_incomplete_is_blocked(self):
        result = auditor.record_result(
            BINDING, HEADER, make_report(conclusion="未完成"), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("未完成", result["reasons"][0])
        # 核对按序执行:结论=未完成 在模型核对(第 7 步)之前返回,模型未核对
        self.assertEqual(result["model_status"], "unknown")

    def test_mandatory_findings_with_incomplete_is_still_blocked(self):
        result = auditor.record_result(
            BINDING, HEADER, make_report(conclusion="未完成", mandatory="- 修复错误处理\n- 补空值用例"),
            "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("未完成", result["reasons"][0])
        self.assertEqual(result["mandatory_findings"], 2)

    def test_missing_model_claim_is_unknown_and_blocked(self):
        result = auditor.record_result(
            BINDING, HEADER, make_report(model_line=""), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(result["model_status"], "unknown")
        self.assertIsNone(result["model_observed"])

    def test_conflicting_model_claim_is_conflict_and_blocked(self):
        report = make_report(model_line="- 派发配置:模型 opus / 推理档 max")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(result["model_status"], "conflict")
        self.assertEqual(result["model_observed"], "opus")
        self.assertIn("实际配置与指定冲突", result["reasons"][0])

    def test_mandatory_findings_yield_findings_verdict(self):
        report = make_report(mandatory="- 修复错误处理\n- 补充空值用例")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result, {"verdict": "findings", "reasons": [],
                                  "model_status": "confirmed", "model_observed": "glm-5.4",
                                  "mandatory_findings": 2})

    def test_placeholder_only_mandatory_section_counts_as_empty(self):
        for placeholder in ("无", "None"):
            with self.subTest(placeholder=placeholder):
                result = auditor.record_result(
                    BINDING, HEADER, make_report(mandatory=placeholder), "interface-evidence")
                self.assertEqual(result["verdict"], "passed")
                self.assertEqual(result["mandatory_findings"], 0)

    def test_fullwidth_colon_headings_are_parsed(self):
        report = make_report().replace("## 结论:通过", f"## 结论{FULLWIDTH_COLON}通过")
        report = report.replace("## 评审对象", f"## 评审对象{FULLWIDTH_COLON}{HEADER['target']}", 1)
        self.assertIn(f"结论{FULLWIDTH_COLON}通过", report)
        self.assertIn(f"评审对象{FULLWIDTH_COLON}", report)
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["model_status"], "confirmed")

    def test_unknown_evidence_level_is_refused(self):
        for level in ("", "verbal", "Interface-Evidence", None):
            with self.subTest(level=level):
                with self.assertRaises(auditor.AuditorError):
                    auditor.record_result(BINDING, HEADER, make_report(), level)


if __name__ == "__main__":
    unittest.main()

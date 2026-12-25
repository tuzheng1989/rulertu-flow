"""U4: native Auditor delegation assembly and report verification.

The host actually dispatches the native Auditor; auditor.py only assembles the
delegation text and verifies the returned report as pure functions.
brief-reports U1 adds per-command check verification (stable C numbers) and an
independent traceability conclusion that never changes the verdict.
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

CMD_A = "python -m unittest discover -s plugins/rulertu-flow/tests -p test_a.py -v"
CMD_B = "python -m unittest discover -s plugins/rulertu-flow/tests -p test_b.py -v"
HEADER_TWO = {**HEADER, "scoring_commands": [CMD_A, CMD_B]}

# 全角冒号显式构造,防止源码转写退化成半角(0x3A)造成假阴性
FULLWIDTH_COLON = chr(0xFF1A)

NOT_TRIGGERED = {"status": "not-triggered", "evidence": [], "gaps": []}


def two_command_rerun(*specs) -> str:
    """Render a 判分复跑 body for HEADER_TWO; each spec is (C编号|None, 退出码)."""
    commands = (CMD_A, CMD_B)
    lines: list[str] = []
    for index, (check, code) in enumerate(specs):
        if check is None:  # 旧式无序号:按出现顺序对应
            lines.append(commands[index])
        else:
            lines.append(f"C{check}: {commands[check - 1]}")
        lines.append(f"退出码 {code}")
    lines.append("- 派发配置:模型 glm-5.4 / 推理档 max")
    return "\n".join(lines)


def make_report(*, target=None, base=None, exit_code="0", conclusion="通过",
                mandatory="", model_line="- 派发配置:模型 glm-5.4 / 推理档 max",
                drop=None, rerun=None, trace=None) -> str:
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
    if trace is not None:
        lines.append("## 故障追溯")
        if trace:
            lines.append(trace)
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
        self.assertIn(f"- 判分命令(在 {HEADER['cwd']} 运行,以退出码为结论;"
                      "序号 C1、C2… 与本清单一一对应):", text)
        self.assertIn(f"  - C1: {HEADER['scoring_commands'][0]}", text)

    def test_multiple_scoring_commands_get_stable_numbers(self):
        text = auditor.prepare_delegation(BINDING, HEADER_TWO)
        self.assertIn(f"  - C1: {CMD_A}", text)
        self.assertIn(f"  - C2: {CMD_B}", text)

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
        self.assertIn("每条判分命令必须带序号", text)
        self.assertIn("退出码 <数字>", text)
        self.assertIn("无必修项时必修段留空,不要写『无』", text)
        self.assertIn("派发配置:模型 <实际模型>", text)
        self.assertIn("评审对象与对比基点分节必须逐字包含委派头给出的原文", text)
        self.assertIn("F1:已查明(证据:<位置>)", text)
        self.assertIn("F1:未查明(缺口:<缺什么>)", text)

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
                                  "mandatory_findings": 0, "findings": [],
                                  "checks": {"C1": 0}, "trace": NOT_TRIGGERED})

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

    def test_verbatim_target_with_paraphrased_addendum_passes(self):
        """评审对象分节逐字含委派原文+后续转写补充 → 通过(ZCode 实测发现 1 的约定钉子)。"""
        report = make_report(target=f"{HEADER['target']}\n\n"
                             "该文件新增判分复跑按序号逐项核验与故障追溯结论。")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "passed")

    def test_nonzero_exit_with_passing_conclusion_is_blocked(self):
        result = auditor.record_result(
            BINDING, HEADER, make_report(exit_code="2"), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("判分未通过却宣称通过", result["reasons"][0])

    def test_nonzero_exit_in_later_command_of_several_is_blocked(self):
        rerun = ("C1: python -m unittest discover -s plugins/rulertu-flow/tests -p test_a.py -v\n退出码 0\n"
                 "C2: python -m unittest discover -s plugins/rulertu-flow/tests -p test_b.py -v\n退出码 3\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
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
        # 核对按序执行:结论=未完成 在模型核对之前返回,模型未核对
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

    def test_model_claim_matches_after_provider_prefix_and_case_normalization(self):
        """完整 provider id 与大写短名的模型声明归一后匹配(ZCode 实测发现 2 的配套钉子)。"""
        for claim in ("模型 account:bigmodel-individual-coding-plan/GLM-5.4",
                      "模型 GLM-5.4"):
            with self.subTest(claim=claim):
                report = make_report(model_line=f"- 派发配置:{claim} / 推理档 max")
                result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
                self.assertEqual(result["verdict"], "passed", claim)
                self.assertEqual(result["model_status"], "confirmed")
        # 不同模型(即使大小写变体)仍冲突
        report = make_report(model_line="- 派发配置:模型 GLM-5.3-Flash / 推理档 max")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["model_status"], "conflict")

    def test_mandatory_findings_yield_findings_verdict(self):
        report = make_report(mandatory="- 修复错误处理\n- 补充空值用例")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "findings")
        self.assertEqual(result["mandatory_findings"], 2)
        self.assertEqual(result["model_status"], "confirmed")
        self.assertEqual(result["checks"], {"C1": 0})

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


class CheckItemTests(unittest.TestCase):
    """brief-reports U1:判分复跑按序号与委派逐项对应;漏项、重复、替换、乱序、旧报告。"""

    def test_two_commands_reported_in_order_pass(self):
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=two_command_rerun((1, 0), (2, 0))),
            "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["checks"], {"C1": 0, "C2": 0})

    def test_legacy_report_without_ids_still_matches_by_command_text(self):
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=two_command_rerun((None, 0), (None, 0))),
            "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["checks"], {"C1": 0, "C2": 0})

    def test_missing_second_command_is_blocked(self):
        """验收示例 3:委派两项必要检查,只报告一项成功 → 未完成,按缺项单独记录。"""
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=two_command_rerun((1, 0))),
            "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C2", result["reasons"][0])

    def test_duplicate_entries_cannot_offset_missing_item(self):
        rerun = (f"C1: {CMD_A}\n退出码 0\nC1: {CMD_A}\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C2", result["reasons"][0])

    def test_duplicate_conflicting_exit_codes_are_blocked(self):
        rerun = (f"C1: {CMD_A}\n退出码 0\nC1: {CMD_A}\n退出码 1\nC2: {CMD_B}\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C1", result["reasons"][0])

    def test_swapped_command_under_a_number_is_blocked(self):
        rerun = (f"C1: {CMD_B}\n退出码 0\nC2: {CMD_B}\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C1", result["reasons"][0])

    def test_out_of_order_but_complete_report_passes(self):
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=two_command_rerun((2, 0), (1, 0))),
            "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["checks"], {"C1": 0, "C2": 0})

    def test_unknown_check_number_is_blocked(self):
        rerun = (f"C9: {CMD_A}\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C9", result["reasons"][0])

    def test_inline_legacy_report_is_still_matched(self):
        """旧报告「命令 → 退出码」同行形态按原文无歧义匹配。"""
        rerun = ("python -m unittest discover -s plugins/rulertu-flow/tests -v → 退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(BINDING, HEADER, make_report(rerun=rerun),
                                       "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["checks"], {"C1": 0})

    def test_bare_check_number_without_command_text_is_blocked(self):
        """裸序号条目(无命令原文)不得通过——替换意图不能靠省略命令原文绕过。"""
        rerun = ("C1 退出码 0\nC2 退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("命令原文", result["reasons"][0])

    def test_unrelated_command_line_with_bare_number_is_blocked(self):
        """无关命令行 + 裸序号退出码:前置命令行不得被覆写丢弃。

        「疑似替换」断言独立钉住 parse 半边:仅回退覆写丢弃时,替换路径被
        「缺少命令原文」拦截仍 blocked,但不出现疑似替换文案,用例照红。
        """
        rerun = ("echo 无关命令\nC1 退出码 0\nC2 退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("C1", result["reasons"][0])
        self.assertIn("疑似替换", result["reasons"][0])

    def test_command_with_c_token_is_matched_by_text_not_number(self):
        """判分命令自身含 C<数字> 令牌(pytest -k C2)时不误提序号,按原文匹配。"""
        header = {**HEADER_TWO, "scoring_commands": ["pytest -k C2", CMD_B]}
        rerun = ("pytest -k C2\n退出码 0\nC2: " + CMD_B + "\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(BINDING, header, make_report(rerun=rerun),
                                       "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["checks"], {"C1": 0, "C2": 0})

    def test_ambiguous_legacy_command_is_blocked(self):
        header = {**HEADER_TWO, "scoring_commands": [CMD_A, CMD_A]}
        rerun = (f"{CMD_A}\n退出码 0\n{CMD_A}\n退出码 1\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(BINDING, header, make_report(rerun=rerun),
                                       "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("无法无歧义", result["reasons"][0])

    def test_command_unrelated_to_delegation_is_blocked(self):
        rerun = ("python -m unittest discover -s somewhere/else -v\n退出码 0\n"
                 "- 派发配置:模型 glm-5.4 / 推理档 max")
        result = auditor.record_result(
            BINDING, HEADER_TWO, make_report(rerun=rerun), "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertIn("无法对应", result["reasons"][0])


class TraceTests(unittest.TestCase):
    """brief-reports U1:故障追溯独立于验收结论;未查明不改变 verdict,不计入必修。"""

    def test_clean_pass_has_no_trace(self):
        result = auditor.record_result(BINDING, HEADER, make_report(), "interface-evidence")
        self.assertEqual(result["trace"], NOT_TRIGGERED)
        self.assertEqual(result["findings"], [])

    def test_unresolved_gap_on_passing_report_keeps_verdict(self):
        """验收示例 1:复验全过但首轮日志缺失 → 验收通过,缺口单列。"""
        report = make_report(trace="F1:未查明(缺口:首轮执行日志缺失)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "passed")
        self.assertEqual(result["trace"]["status"], "unresolved")
        self.assertIn("首轮执行日志缺失", result["trace"]["gaps"][0])

    def test_resolved_mandatory_keeps_blocked_verdict(self):
        """验收示例 2:漏检原因已查明且漏洞仍复现 → 需返修,追溯已查明。"""
        report = make_report(conclusion="未完成", mandatory="- F1: 越权漏洞仍能复现",
                             trace="F1:已查明(证据:attempts/1/events.jsonl:120)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "blocked")
        self.assertEqual(result["mandatory_findings"], 1)
        self.assertEqual(result["findings"], ["F1"])
        self.assertEqual(result["trace"]["status"], "resolved")
        self.assertEqual(result["trace"]["evidence"], ["attempts/1/events.jsonl:120"])

    def test_findings_verdict_with_resolved_trace(self):
        report = make_report(mandatory="- F1: 补边界用例",
                             trace="F1:已查明(证据:首轮 report.md 第 3 节)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "findings")
        self.assertEqual(result["trace"]["status"], "resolved")

    def test_uncovered_finding_is_recorded_as_gap(self):
        report = make_report(mandatory="- F1: 补边界用例\n- F2: 修复竞态",
                             trace="F1:已查明(证据:首轮 report.md)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["trace"]["status"], "unresolved")
        self.assertTrue(any("F2" in gap for gap in result["trace"]["gaps"]))
        self.assertEqual(result["mandatory_findings"], 2)

    def test_trace_notes_do_not_count_as_mandatory(self):
        report = make_report(trace="F1:未查明(缺口:日志缺失)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["mandatory_findings"], 0)
        self.assertEqual(result["verdict"], "passed")

    def test_unnumbered_mandatory_without_trace_is_unresolved(self):
        report = make_report(mandatory="- 修复错误处理")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["verdict"], "findings")
        self.assertEqual(result["trace"]["status"], "unresolved")
        self.assertTrue(result["trace"]["gaps"])

    def test_unnumbered_mandatory_with_trace_section_is_unresolved(self):
        """必修无编号且追溯段在场:编号缺口检查不依赖追溯段存在与否(U1 评审 F2)。"""
        report = make_report(mandatory="- 修复错误处理",
                             trace="F1:已查明(证据:attempts/1/events.jsonl:9)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["trace"]["status"], "unresolved")
        self.assertTrue(any("F 编号" in gap for gap in result["trace"]["gaps"]))

    def test_trace_id_not_matching_any_finding_is_not_evidence(self):
        """追溯「已查明」行编号不对应任何必修项时不得充当证据(U1 评审 F2 探针 T7)。"""
        report = make_report(trace="F9:已查明(证据:attempts/1/events.jsonl:9)")
        result = auditor.record_result(BINDING, HEADER, report, "interface-evidence")
        self.assertEqual(result["trace"]["status"], "unresolved")
        self.assertTrue(any("F9" in gap for gap in result["trace"]["gaps"]))


if __name__ == "__main__":
    unittest.main()

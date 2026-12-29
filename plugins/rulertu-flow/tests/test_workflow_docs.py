"""brief-reports U4:工作流文档与实现的关键契约词一致(回归钉子)。

文档提及的开关必须与 agent.py 实际暴露的开关对齐,防止文档先行漂移。
"""
from __future__ import annotations

from pathlib import Path
import sys
import unittest

PLUGIN = Path(__file__).parents[1]
sys.path.insert(0, str(PLUGIN / "scripts"))

import agent  # noqa: E402
from runtime import codex  # noqa: E402

SKILL = (PLUGIN / "skills/implement-plan/SKILL.md").read_text(encoding="utf-8")
AUDITOR_REF = (PLUGIN / "skills/implement-plan/references/native-auditor.md").read_text(
    encoding="utf-8")


def _switches(parser) -> set[str]:
    """Collect option strings from a parser and its subparsers (introspection only)."""
    switches: set[str] = set()
    for action in parser._actions:
        if action.dest == "command" and getattr(action, "choices", None):
            for sub in action.choices.values():
                switches |= _switches(sub)
        else:
            switches.update(action.option_strings)
    return switches


class WorkflowDocTests(unittest.TestCase):
    def test_skill_mentions_brief_switches_and_artifacts(self):
        """SKILL.md 声明精简开关、证据引用与落盘产物名。"""
        for needle in ("--brief", "--executor-evidence", "unit-map-candidate.md"):
            self.assertIn(needle, SKILL)

    def test_skill_declares_soft_budgets_and_metering(self):
        """SKILL.md 声明三角色软预算与计量口径。"""
        for needle in ("软预算", "超额", "metrics.json"):
            self.assertIn(needle, SKILL)

    def test_native_auditor_doc_mentions_numbered_checks_and_trace(self):
        """native-auditor.md 声明序号判分、故障追溯与转存计量。"""
        for needle in ("C1、C2", "故障追溯", "report.md", "metrics.json"):
            self.assertIn(needle, AUDITOR_REF)

    def test_agent_cli_exposes_documented_switches(self):
        """文档提及的开关在 agent.py 的 argparse 中真实存在。"""
        switches = _switches(agent.build_parser())
        for needle in ("--brief", "--executor-evidence"):
            self.assertIn(needle, switches)

    def test_skill_quotes_executor_notes_and_field_contract(self):
        """SKILL.md 逐字引用执行说明与返修说明(文案单一来源),并声明两字段契约。"""
        self.assertIn(codex.FIRST_RUN_NOTES, SKILL)
        self.assertIn(codex.REPAIR_NOTES, SKILL)
        for needle in ("implementation_hints", "repair_context", "build_delegation()"):
            self.assertIn(needle, SKILL)


if __name__ == "__main__":
    unittest.main()

"""Regression checks with disposable repository layouts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_repo import check_knowledge  # noqa: E402


class KnowledgeGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.skill = self.root / "plugins/rulertu-flow/skills/reconcile/SKILL.md"
        self.skill.parent.mkdir(parents=True)
        self.skill.write_text("审查使用说明", encoding="utf-8")
        self.readme = self.root / "README.md"
        self.valid = "## rulertu-flow：工作流\n\n1 个技能\n\n- `reconcile`：核对\n"
        self.readme.write_text(self.valid, encoding="utf-8")

    def check(self):
        return check_knowledge(self.root, {"rulertu-flow"})

    def test_history_allowed_and_active_retired_call_rejected(self):
        (self.root / "CHANGELOG.md").write_text("plan-iterate", encoding="utf-8")
        self.skill.write_text("历史数据位于 .plan-iterate/\n已退役 codex-consult", encoding="utf-8")
        self.assertEqual(self.check(), [])
        self.skill.write_text("开始时调用 `rulertu-flow:plan-iterate`", encoding="utf-8")
        self.assertTrue(any("retired" in error for error in self.check()))

    def test_bad_count_missing_entry_and_broken_link(self):
        self.readme.write_text(self.valid.replace("1 个", "2 个").replace("reconcile", "wrong"), encoding="utf-8")
        self.skill.write_text("[资料](references/missing.md#details)", encoding="utf-8")
        errors = self.check()
        for message in ("README count", "skill missing", "broken documentation link"):
            self.assertTrue(any(message in error for error in errors), errors)

    def test_skill_eval_sets_are_parseable_and_distinct(self):
        for skill in ("work-skills/skills/brainstorm", "rulertu-flow/skills/reconcile"):
            directory = ROOT / "plugins" / skill / "evals"
            cases = json.loads((directory / "evals.json").read_text(encoding="utf-8"))["evals"]
            self.assertTrue(cases)
            self.assertEqual(len({row["id"] for row in cases}), len(cases))
            for case in cases:
                self.assertTrue(case["prompt"] and (case.get("expectations") or case.get("expected_output")))
        triggers = json.loads((ROOT / "plugins/rulertu-flow/skills/reconcile/evals/trigger-eval.json")
                              .read_text(encoding="utf-8"))
        self.assertEqual({row["should_trigger"] for row in triggers}, {True, False})
        self.assertEqual(len({row["query"] for row in triggers}), len(triggers))

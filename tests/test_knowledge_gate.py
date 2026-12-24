"""Regression checks with disposable repository layouts."""
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from validate_repo import check_frontmatter, check_knowledge  # noqa: E402


class FrontmatterGateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.plugins = Path(temp.name) / "plugins"
        # 子技能藏在 skills 下三层，门禁必须扫到这一层
        self.skill = self.plugins / "work-skills/skills/data-analysis/capability/excel-result-export/formatted-export/SKILL.md"
        self.skill.parent.mkdir(parents=True)

    def check(self, front):
        self.skill.write_text(f"---\n{front}\n---\n# body\n", encoding="utf-8")
        return check_frontmatter(self.plugins)

    def test_scalar_and_sequence_metadata_rejected_three_levels_down(self):
        cases = (
            "name: formatted-export-with-parquet\ndescription: \"probe\"\n"
            r'metadata: "{\"nanobot\": {\"requires\": {\"pip\": [\"pandas\", \"pyarrow\", \"openpyxl\"]}}}"',
            "name: x\ndescription: probe\nmetadata: [a, b]",
            "name: x\ndescription: probe\nmetadata: |\n  {\"a\": 1}",
        )
        for front in cases:
            self.assertTrue(any("metadata must be a mapping" in error for error in self.check(front)), front)

    def test_mapping_or_absent_metadata_accepted(self):
        cases = (
            "name: x\ndescription: probe",
            "name: x\ndescription: probe\nmetadata:\n  nanobot:\n    requires:\n      pip: [pandas, pyarrow, openpyxl]",
            "name: x\ndescription: probe\nmetadata: {nanobot: {requires: {pip: [pandas]}}}",
        )
        for front in cases:
            self.assertEqual(self.check(front), [], front)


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

"""U1: three hosts by three roles resolve to complete bindings; missing fields refuse."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import contracts  # noqa: E402

PLUGIN = Path(__file__).resolve().parents[1]
BINDINGS = PLUGIN / "references" / "bindings.toml"


class BindingTableTests(unittest.TestCase):
    def setUp(self):
        self.bindings = contracts.load_bindings(BINDINGS)

    def test_all_nine_host_role_pairs_resolve_with_expected_values(self):
        expected = {
            ("zcode", "planner"): dict(kind="external", cli="claude", profile=None, model="opus", reasoning=None),
            ("claude-code", "planner"): dict(kind="external", cli="claude", profile=None, model="opus", reasoning=None),
            ("codex", "planner"): dict(kind="external", cli="claude", profile=None, model="opus", reasoning=None),
            ("zcode", "executor"): dict(kind="external", cli="codex", profile="glm", model="glm-5.3-flash", reasoning="max"),
            ("claude-code", "executor"): dict(kind="external", cli="codex", profile="glm", model="glm-5.3-flash", reasoning="max"),
            ("codex", "executor"): dict(kind="external", cli="codex", profile="glm", model="glm-5.3-flash", reasoning="max"),
            ("zcode", "auditor"): dict(kind="native", cli=None, profile=None, model="glm-5.4", reasoning="max"),
            ("claude-code", "auditor"): dict(kind="native", cli=None, profile=None, model="opus", reasoning=None),
            ("codex", "auditor"): dict(kind="native", cli=None, profile=None, model="gpt-6.3-astra", reasoning="high"),
        }
        for (host, role), values in expected.items():
            with self.subTest(host=host, role=role):
                self.assertEqual(contracts.binding_for(self.bindings, host, role), {"role": role, **values})

    def test_unknown_host_or_role_is_refused(self):
        for host, role in (("cursor", "planner"), ("", "executor"), ("zcode", "reviewer"), ("zcode", "")):
            with self.subTest(host=host, role=role):
                with self.assertRaises(contracts.BindingError):
                    contracts.binding_for(self.bindings, host, role)


class BrokenTableTests(unittest.TestCase):
    FULL = '\n'.join([
        '[planner]',
        'kind = "external"',
        'cli = "claude"',
        '[planner.model]',
        'name = "opus"',
        '',
        '[executor]',
        'kind = "external"',
        'cli = "codex"',
        '[executor.model]',
        'profile = "glm"',
        'name = "glm-5.3-flash"',
        'reasoning = "max"',
        '',
        '[auditor]',
        'kind = "native"',
        '[auditor.host.zcode]',
        'name = "glm-5.4"',
        'reasoning = "max"',
        '[auditor.host.claude-code]',
        'name = "opus"',
        '[auditor.host.codex]',
        'name = "gpt-6.3-astra"',
        'reasoning = "high"',
    ])

    def assert_refused(self, text: str | None):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "bindings.toml"
            if text is not None:
                path.write_text(text, encoding="utf-8")
            with self.assertRaises(contracts.BindingError):
                contracts.load_bindings(path)

    def test_missing_file_and_broken_toml_are_refused(self):
        self.assert_refused(None)
        self.assert_refused('[planner\nkind = "external"')

    def test_each_missing_field_is_refused(self):
        cases = {
            "missing role section": self.FULL.replace(
                '[planner]\nkind = "external"\ncli = "claude"\n[planner.model]\nname = "opus"\n\n', ""),
            "external without cli": self.FULL.replace('cli = "claude"\n', ""),
            "external without model name": self.FULL.replace('[planner.model]\nname = "opus"', '[planner.model]'),
            "executor without profile": self.FULL.replace('profile = "glm"\n', ""),
            "executor without reasoning": self.FULL.replace('reasoning = "max"\n', "", 1),
            "native without host table": self.FULL.replace(
                '[auditor.host.zcode]\nname = "glm-5.4"\nreasoning = "max"\n'
                '[auditor.host.claude-code]\nname = "opus"\n'
                '[auditor.host.codex]\nname = "gpt-6.3-astra"\nreasoning = "high"', ""),
            "native missing host section": self.FULL.replace(
                '[auditor.host.codex]\nname = "gpt-6.3-astra"\nreasoning = "high"', ""),
            "native host without model name": self.FULL.replace(
                '[auditor.host.claude-code]\nname = "opus"', '[auditor.host.claude-code]'),
            "unknown kind": self.FULL.replace('cli = "claude"', 'kind = "hybrid"\ncli = "claude"'),
            "blank model name": self.FULL.replace('name = "opus"', 'name = "  "'),
        }
        for label, text in cases.items():
            with self.subTest(label=label):
                self.assert_refused(text)


class ContractTests(unittest.TestCase):
    def test_source_layout_loads_all_three_roles(self):
        for role in ("planner", "executor", "auditor"):
            with self.subTest(role=role):
                text = contracts.load_contract(role)
                self.assertTrue(text.strip())

    def test_unknown_role_refused(self):
        with self.assertRaises(contracts.ContractError):
            contracts.load_contract("reviewer")

    def test_missing_and_empty_contract_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            subagents = Path(directory) / "subagents"
            for role in ("planner", "executor", "auditor"):
                target = subagents / "references" / "roles" / f"{role}.md"
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("" if role == "planner" else "占位", encoding="utf-8")
            with mock.patch.object(contracts.read_role, "subagents_root", lambda p, v: subagents):
                with self.assertRaises(contracts.ContractError):
                    contracts.load_contract("planner")
                self.assertEqual(contracts.load_contract("executor").strip(), "占位")
                self.assertEqual(contracts.load_contract("auditor").strip(), "占位")


class PlannerContractDualModeTests(unittest.TestCase):
    def test_planner_contract_keeps_legacy_path_and_adds_return_body_mode(self):
        text = (PLUGIN.parent / "subagents" / "references" / "roles" / "planner.md").read_text(encoding="utf-8")
        self.assertIn("完整单元图正文", text)
        self.assertIn("未指定时写仓库根 `.flow/unit-map.md`", text)


if __name__ == "__main__":
    unittest.main()

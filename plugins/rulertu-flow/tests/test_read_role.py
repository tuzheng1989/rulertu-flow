"""Exercise the exact helper shipped in source and marketplace layouts."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PLUGIN = Path(__file__).resolve().parents[1]
HELPER = Path("scripts/read_role.py")


class ReadRoleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.market = Path(tmp.name) / "本地 market"
        self.cache = self.market / "rulertu-flow" / "3.1.0"

    def invoke(self, plugin, *args, success=True):
        result = subprocess.run(
            [sys.executable, str(plugin / HELPER), *args],
            cwd=self.market.parent, capture_output=True, encoding="utf-8",
        )
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(result.stdout, "")
            self.assertTrue(result.stderr)
        return result.stdout

    def install_helper(self):
        script = self.cache / HELPER
        script.parent.mkdir(parents=True)
        shutil.copyfile(PLUGIN / HELPER, script)

    def write_role(self, directory, content):
        file = directory / "references/roles/planner.md"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(content, encoding="utf-8")

    def test_checkout_reads_full_contracts_from_unrelated_cwd(self):
        for role in ("planner", "executor", "auditor"):
            with self.subTest(role=role):
                source = PLUGIN.parent / f"subagents/references/roles/{role}.md"
                self.assertEqual(self.invoke(PLUGIN, role), source.read_text(encoding="utf-8"))

    def test_cache_uses_marketplace_and_independent_numeric_versions(self):
        self.install_helper()
        self.write_role(self.cache.parent / "subagents/9.9.9", "wrong level")
        self.write_role(self.market / "subagents/1.9.0", "older")
        self.write_role(self.market / "subagents/1.10.0", "新版\n完整正文\n")
        self.write_role(self.market / "subagents/latest", "unversioned")
        self.assertEqual(self.invoke(self.cache, "planner"), "新版\n完整正文\n")
        self.assertEqual(self.invoke(self.cache, "planner", "--version", "1.9.0"), "older")
        self.invoke(self.cache, "planner", "--version", "1.8.0", success=False)

    def test_no_contract_blocks_without_using_working_directory_or_older_copy(self):
        self.install_helper()
        self.write_role(self.market.parent / "subagents", "wrong workspace")
        self.invoke(self.cache, "planner", success=False)
        self.write_role(self.market / "subagents/1.0.0", "old")
        self.write_role(self.market / "subagents/1.1.0", " \n")
        self.invoke(self.cache, "planner", success=False)
        self.invoke(self.cache, "auditor", success=False)
        self.invoke(self.cache, "../planner", success=False)
        self.invoke(self.cache, "planner", "--version", "../1.0.0", success=False)

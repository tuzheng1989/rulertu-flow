"""Exercise the shipped inventory CLI without depending on this checkout's changes."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).parents[1] / "skills/reconcile/scripts/inventory.py"


class InventoryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_text(text, encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
                        *args], cwd=self.root, check=True, capture_output=True)

    def run_inventory(self, *args, project=".", expected=0):
        result = subprocess.run([sys.executable, str(SCRIPT), str(self.root / project), *args],
                                capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected:
            self.assertFalse(result.stdout)
            return
        self.assertNotIn("PRIVATE-CONTENT", result.stdout)
        return json.loads(result.stdout)

    def test_non_git_never_traverses_private_or_workspace_copies(self):
        self.write("AGENT.md", "local rule")
        self.write("docs/文档.md", "PRIVATE-CONTENT")
        for name in [".worktrees/x", ".flow", "node_modules", ".codex/memories"]:
            self.write(name + "/README.md", "PRIVATE-CONTENT")
        data = self.run_inventory("--term", "PRIVATE-CONTENT")
        self.assertFalse(data["git"])
        self.assertEqual(data["rules"], ["AGENT.md"])
        self.assertEqual(data["matches"], ["docs/文档.md"])
        self.run_inventory("--base", "HEAD", expected=2)

    def test_scoped_diff_tracks_both_names_and_preserves_history(self):
        self.git("init")
        self.write("app/old.py", "demo")
        self.write("app/docs/use.md", "old.py PRIVATE-CONTENT")
        self.write("app/CHANGELOG.md", "old.py")
        self.write("app/docs/other.md", "unrelated")
        self.write("app/docs/field.md", "legacyField")
        self.write("app/AGENTS.override.md", "scope")
        self.write("other/README.md", "old.py")
        self.git("add", ".")
        self.git("commit", "-m", "base")
        self.git("mv", "app/old.py", "app/new.py")
        self.git("commit", "-m", "rename")
        self.write("app/staged.txt", "local")
        self.git("add", "app/staged.txt")
        self.write("app/new.py", "local")
        self.write("app/新文件.md", "local")
        self.write("app/.env", "PRIVATE-CONTENT")
        self.write("app/.worktrees/copy/README.md", "old.py")
        data = self.run_inventory("--base", "HEAD~1", "--term", "legacyField", project="app")
        self.assertEqual(data["changed"], ["new.py", "old.py", "staged.txt", "新文件.md"])
        self.assertEqual(data["rules"], ["AGENTS.override.md"])
        self.assertEqual(data["history_candidates"], ["CHANGELOG.md"])
        self.assertEqual(data["matches"], ["CHANGELOG.md", "docs/field.md", "docs/use.md"])
        self.assertNotIn("docs/other.md", data["current_candidates"])
        self.assertIn("docs/other.md", self.run_inventory("--all", project="app")["current_candidates"])
        self.run_inventory("--base", "invalid-commit", expected=2)

    def test_unborn_repo_and_clean_repo(self):
        self.git("init")
        self.write("example.md", "first")
        self.git("add", "example.md")
        self.assertEqual(self.run_inventory()["changed"], ["example.md"])
        self.git("commit", "-m", "first")
        self.assertEqual(self.run_inventory()["changed"], [])

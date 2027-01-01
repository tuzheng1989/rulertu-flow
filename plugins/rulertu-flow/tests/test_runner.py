"""Unit U2: generic runner primitives (resolve_cli / run_events / probe_cli) extracted from codex_exec."""
from __future__ import annotations

import contextlib
import io
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import runner  # noqa: E402


class ResolveCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def write(self, relative: str) -> Path:
        path = self.root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("", encoding="utf-8")
        return path

    def which_table(self, **paths):
        return mock.patch.object(runner.shutil, "which", side_effect=lambda name: paths.get(name))

    def test_explicit_path_wins_and_validates_existence(self):
        target = self.write("tools/工具 cli.exe")
        self.assertEqual(runner.resolve_cli("codex", explicit=target), [str(target)])
        with self.assertRaises(runner.RunError):
            runner.resolve_cli("codex", explicit=self.root / "missing.exe")

    def test_posix_resolves_through_which(self):
        with mock.patch.object(runner.shutil, "which", return_value="/usr/bin/codex"):
            self.assertEqual(runner.resolve_cli("codex", platform_name="posix"), ["/usr/bin/codex"])
        with mock.patch.object(runner.shutil, "which", return_value=None):
            with self.assertRaises(runner.RunError) as failure:
                runner.resolve_cli("codex", platform_name="posix")
        self.assertEqual(str(failure.exception), "CLI is not installed: codex")

    def test_windows_native_exe_takes_precedence_over_cmd_wrapper(self):
        exe, wrapper = self.write("bin/codex.exe"), self.write("bin/codex.cmd")
        with self.which_table(**{"codex.exe": str(exe), "codex.com": None, "codex.cmd": str(wrapper)}):
            self.assertEqual(runner.resolve_cli("codex", platform_name="nt"), [str(exe)])

    def test_windows_codex_wrapper_resolves_node_entry(self):
        """RULERTU_CODEX_NODE 未设时 node 取自 which(默认回退)。"""
        wrapper, node = self.write("npm/codex.cmd"), self.write("node/node.exe")
        entry = self.write("npm/node_modules/@openai/codex/bin/codex.js")
        table = {"codex.exe": None, "codex.com": None, "codex.cmd": str(wrapper),
                 "node.exe": str(node), "node": None}
        with mock.patch.dict(os.environ), self.which_table(**table):
            os.environ.pop("RULERTU_CODEX_NODE", None)
            self.assertEqual(runner.resolve_cli("codex", platform_name="nt"), [str(node), str(entry)])

    def test_codex_node_env_override_wins_without_path_lookup(self):
        """RULERTU_CODEX_NODE 指定时直接使用,不取 PATH 上第一个 node(本机 arm64 node 回归钉子)。"""
        wrapper = self.write("npm/codex.cmd")
        entry = self.write("npm/node_modules/@openai/codex/bin/codex.js")
        decoy = self.write("path-node/node.exe")
        override = self.write("node-x64/node.exe")
        table = {"codex.exe": None, "codex.com": None, "codex.cmd": str(wrapper),
                 "node.exe": str(decoy), "node": None}
        with mock.patch.dict(os.environ, {"RULERTU_CODEX_NODE": str(override)}), \
                self.which_table(**table):
            self.assertEqual(runner.resolve_cli("codex", platform_name="nt"),
                             [str(override), str(entry)])

    def test_codex_node_env_override_missing_raises_without_fallback(self):
        """RULERTU_CODEX_NODE 指向不存在的路径时抛 RunError,不回退 PATH。"""
        wrapper = self.write("npm/codex.cmd")
        entry = self.write("npm/node_modules/@openai/codex/bin/codex.js")
        node = self.write("node/node.exe")
        table = {"codex.exe": None, "codex.com": None, "codex.cmd": str(wrapper),
                 "node.exe": str(node), "node": None}
        with mock.patch.dict(os.environ, {"RULERTU_CODEX_NODE": str(self.root / "missing" / "node.exe")}), \
                self.which_table(**table):
            with self.assertRaises(runner.RunError) as failure:
                runner.resolve_cli("codex", platform_name="nt")
        self.assertIn("RULERTU_CODEX_NODE", str(failure.exception))

    def test_windows_claude_wrapper_resolves_native_exe_without_node(self):
        wrapper = self.write("npm/claude.cmd")
        entry = self.write("npm/node_modules/@anthropic-ai/claude-code/bin/claude.exe")
        with self.which_table(**{"claude.exe": None, "claude.com": None, "claude.cmd": str(wrapper)}):
            argv = runner.resolve_cli("claude", platform_name="nt")
        self.assertEqual(argv, [str(entry)])
        self.assertEqual(len(argv), 1)

    def test_windows_claude_wrapper_without_entry_fails(self):
        wrapper = self.write("npm/claude.cmd")
        with self.which_table(**{"claude.exe": None, "claude.com": None, "claude.cmd": str(wrapper)}):
            with self.assertRaises(runner.RunError) as failure:
                runner.resolve_cli("claude", platform_name="nt")
        self.assertEqual(str(failure.exception), "no shell-free Windows executable found for: claude")

    def test_windows_unknown_name_ignores_cmd_wrapper(self):
        wrapper = self.write("npm/other.cmd")
        with self.which_table(**{"other.exe": None, "other.com": None, "other.cmd": str(wrapper)}):
            with self.assertRaises(runner.RunError):
                runner.resolve_cli("other", platform_name="nt")


class RunEventsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def artifacts(self, cwd: Path) -> tuple[Path, Path]:
        return cwd / "answer.events.jsonl", cwd / "answer.stderr.log"

    def launch(self, code: str, *, cwd: Path | None = None, **overrides) -> tuple[int, Path, Path]:
        cwd = cwd or self.root
        events, stderr = self.artifacts(cwd)
        params = dict(stdin_text="", events_path=events, stderr_path=stderr, timeout=30, heartbeat=5, label="Probe")
        params.update(overrides)
        return runner.run_events([sys.executable, "-c", code], cwd=cwd, **params), events, stderr

    def test_stdin_reaches_child_and_streams_land_on_disk(self):
        cwd = self.root / "中文 目录"
        cwd.mkdir()
        code = ("import sys; sys.stdin.reconfigure(encoding='utf-8'); "
                "sys.stdout.reconfigure(encoding='utf-8'); sys.stdout.write(sys.stdin.read())")
        rc, events, stderr = self.launch(code, cwd=cwd, stdin_text="delegation 委派 text\n")
        self.assertEqual(rc, 0)
        self.assertEqual(events.read_text(encoding="utf-8"), "delegation 委派 text\n")
        self.assertEqual(stderr.read_text(encoding="utf-8"), "")

    def test_exit_code_and_stderr_capture(self):
        code = "import sys; sys.stderr.reconfigure(encoding='utf-8'); sys.stderr.write('boom 爆炸\\n'); sys.exit(7)"
        rc, events, stderr = self.launch(code)
        self.assertEqual(rc, 7)
        self.assertEqual(events.read_text(encoding="utf-8"), "")
        self.assertEqual(stderr.read_text(encoding="utf-8"), "boom 爆炸\n")

    def test_env_none_inherits_parent_and_leaves_parent_unchanged(self):
        os.environ["RULERTU_RUNNER_PROBE"] = "from-parent"
        self.addCleanup(os.environ.pop, "RULERTU_RUNNER_PROBE", None)
        snapshot = dict(os.environ)
        code = "import os, sys; sys.stdout.write(os.environ.get('RULERTU_RUNNER_PROBE', 'missing'))"
        rc, events, _ = self.launch(code)
        self.assertEqual(rc, 0)
        self.assertEqual(events.read_text(encoding="utf-8"), "from-parent")
        self.assertEqual(dict(os.environ), snapshot)

    def test_timeout_kills_process_tree_and_reports_failure(self):
        code = "import os, sys, time; sys.stdout.write(f'{os.getpid()}\\n'); sys.stdout.flush(); time.sleep(30)"
        with contextlib.redirect_stderr(io.StringIO()) as noise:
            rc, events, stderr = self.launch(code, timeout=1, heartbeat=0.2)
        self.assertEqual(rc, -1)
        self.assertIn("Waiting for Probe", noise.getvalue())
        stderr_text = stderr.read_text(encoding="utf-8")
        self.assertIn("process failure", stderr_text)
        self.assertIn("timed out", stderr_text)
        pid = int(events.read_text(encoding="utf-8").strip())
        if os.name == "nt":
            listing = subprocess.run(["tasklist.exe", "/FI", f"PID eq {pid}"],
                                     capture_output=True, text=True, check=False)
            self.assertNotIn(str(pid), listing.stdout)
        else:
            with self.assertRaises(OSError):
                os.kill(pid, 0)

    def test_child_exiting_without_reading_stdin_still_succeeds(self):
        rc, events, _ = self.launch("print('done')", stdin_text="ignored payload\n")
        self.assertEqual(rc, 0)
        self.assertEqual(events.read_text(encoding="utf-8"), "done\n")

    def test_oversized_stdin_to_child_that_never_reads_it_does_not_block_past_timeout(self):
        # 委派文本可远超管道缓冲区;子进程不读 stdin 直接睡死时,写入线程不得阻塞
        # 主线程,超时清理必须按时生效(评审建议-1 的回归钉子)。
        oversized = "delegation 委派\n" * 60000  # 约 1 MB,超过 Windows 管道缓冲区
        rc, _, _ = self.launch("import time; time.sleep(30)", stdin_text=oversized, timeout=1, heartbeat=0.2)
        self.assertEqual(rc, -1)


class ProbeCliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_version_parsed_from_stdout(self):
        code = "import sys; sys.stdout.write('runner-fake 1.2.3+build (meta)\\n')"
        prefix = [sys.executable, "-c", code]
        result = runner.probe_cli(prefix)
        self.assertEqual(result, {"argv": [*prefix, "--version"], "version": "1.2.3+build", "error": None})

    def test_version_parsed_from_stderr(self):
        code = "import sys; sys.stderr.write('v2.10-beta\\n')"
        result = runner.probe_cli([sys.executable, "-c", code])
        self.assertEqual(result["version"], "2.10-beta")
        self.assertIsNone(result["error"])

    def test_nonzero_exit_sets_error_even_with_version_like_output(self):
        """退出码非 0 必须报 error,崩溃页脚里的数字串不得当版本(Node 崩溃页脚回归钉子)。"""
        code = ("import sys; sys.stderr.write('Missing optional dependency @openai/codex-win32-arm64\\n'); "
                "sys.stderr.write('Node.js v24.12.0\\n'); sys.exit(1)")
        result = runner.probe_cli([sys.executable, "-c", code])
        self.assertIsNone(result["version"])
        self.assertTrue(result["error"])
        self.assertNotIn("24.12.0", result["error"])

    def test_unparsable_output_sets_error(self):
        code = "import sys; sys.stdout.write('nothing numeric\\n')"
        result = runner.probe_cli([sys.executable, "-c", code])
        self.assertIsNone(result["version"])
        self.assertTrue(result["error"])

    def test_missing_executable_sets_error_without_raising(self):
        result = runner.probe_cli([str(self.root / "no-such-cli.exe")])
        self.assertIsNone(result["version"])
        self.assertTrue(result["error"])

    def test_timeout_sets_error_without_raising(self):
        code = "import time; time.sleep(30)"
        result = runner.probe_cli([sys.executable, "-c", code], timeout=1)
        self.assertIsNone(result["version"])
        self.assertIn("timed out", result["error"])


class SecondsTests(unittest.TestCase):
    def test_env_value_default_and_boundaries(self):
        with mock.patch.dict(os.environ, {"RULERTU_RUNNER_TIMEOUT": "2.5"}):
            self.assertEqual(runner.seconds("RULERTU_RUNNER_TIMEOUT", 9), 2.5)
        self.assertEqual(runner.seconds("RULERTU_RUNNER_TIMEOUT", 9), 9)
        with mock.patch.dict(os.environ, {"RULERTU_RUNNER_TIMEOUT": "86400"}):
            self.assertEqual(runner.seconds("RULERTU_RUNNER_TIMEOUT", 9), 86400)
        for value in ("0", "-1", "86401", "nan", "inf", "bad"):
            with mock.patch.dict(os.environ, {"RULERTU_RUNNER_TIMEOUT": value}), self.assertRaises(runner.RunError):
                runner.seconds("RULERTU_RUNNER_TIMEOUT", 9)


if __name__ == "__main__":
    unittest.main()

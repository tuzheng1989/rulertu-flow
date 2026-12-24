from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

import codex_exec  # noqa: E402


def environment(**values):
    # Replacing the mapping preserves Windows' empty Git config variables.
    return mock.patch.object(codex_exec.os, "environ", {**codex_exec.os.environ, **values})


class CommandTests(unittest.TestCase):
    def test_first_resume_and_thread_event(self):
        repo, output = Path("C:/repo"), Path("C:/out/consult-R1.md")
        first = codex_exec.build_command(["codex"], repo, output, None, "prompt")
        self.assertEqual(first[:7], ["codex", "exec", "-s", "read-only", "-C", str(repo), "--json"])
        resumed = codex_exec.build_command(["codex"], repo, output, "id", "prompt")
        self.assertEqual(resumed[:4], ["codex", "exec", "resume", "id"])
        self.assertEqual(
            codex_exec.extract_thread_id('{"type":"thread.started","thread_id":"tid"}\n'), "tid"
        )

    def test_profile_prefers_new_name_and_falls_back(self):
        with environment(CODEX_PROFILE="glm", CODEX_REVIEW_PROFILE="old"):
            command = codex_exec.build_command(["codex"], Path("r"), Path("o.md"), None, "p")
        self.assertEqual(command[command.index("-p") + 1], "glm")
        with environment(CODEX_PROFILE="", CODEX_REVIEW_PROFILE="old"):
            command = codex_exec.build_command(["codex"], Path("r"), Path("o.md"), None, "p")
        self.assertEqual(command[command.index("-p") + 1], "old")
        with environment(CODEX_PROFILE="", CODEX_REVIEW_PROFILE=""):
            command = codex_exec.build_command(["codex"], Path("r"), Path("o.md"), None, "p")
        self.assertNotIn("-p", command)

    def test_shell_free_cli_resolution(self):
        with mock.patch.object(codex_exec.runner.shutil, "which", return_value="/usr/bin/codex"):
            self.assertEqual(codex_exec.resolve_cli("codex", platform_name="posix"), ["/usr/bin/codex"])
        paths = {
            "codex.exe": None,
            "codex.com": None,
            "codex.cmd": "C:/npm/codex.cmd",
            "node.exe": "C:/node/node.exe",
        }
        with mock.patch.object(codex_exec.runner.shutil, "which", side_effect=lambda name: paths.get(name)), mock.patch.object(
            codex_exec.Path, "is_file", return_value=True
        ):
            self.assertEqual(
                codex_exec.resolve_cli("codex", platform_name="nt"),
                ["C:/node/node.exe", "C:\\npm\\node_modules\\@openai\\codex\\bin\\codex.js"],
            )

    def test_repository_for_resolves_from_cwd_or_anchor(self):
        root = codex_exec.repository_for()
        self.assertEqual(root, Path(__file__).resolve().parents[3])
        self.assertEqual(codex_exec.repository_for(Path(__file__)), root)


class CliTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def invoke(self, mode: str, session: str | None = None):
        output = self.root / "consult-R1.md"

        def fake_process(command, **kwargs):
            target = Path(command[command.index("-o") + 1])
            if mode == "timeout":
                raise codex_exec.subprocess.TimeoutExpired(command, 1)
            proc = mock.MagicMock()
            proc.__enter__.return_value = proc
            proc.wait.return_value = proc.poll.return_value = 0
            if mode == "failure":
                proc.wait.return_value = 7
                return proc
            if mode == "invalid-encoding":
                target.write_bytes(b"\xff")
            elif mode != "missing-answer":
                target.write_text(" \n" if mode == "blank" else "final answer", encoding="utf-8")
            if mode != "missing-session":
                kwargs["stdout"].write('{"type":"thread.started","thread_id":"generic-id"}\n')
                kwargs["stdout"].flush()
            return proc

        args = ["codex_exec.py", str(output), "summarize the repository"] + ([session] if session else [])
        with mock.patch.object(codex_exec, "repository_for", return_value=self.root), mock.patch.object(
            codex_exec, "resolve_cli", return_value=["codex"]
        ), mock.patch.object(codex_exec.runner.subprocess, "Popen", side_effect=fake_process) as runner, contextlib.redirect_stdout(
            io.StringIO()
        ) as stdout:
            result = codex_exec.main(args)
        return output, result, runner, stdout.getvalue()

    def test_success_prints_session_and_writes_artifacts(self):
        output, result, _, stdout = self.invoke("success")
        self.assertEqual(result, 0)
        self.assertIn("SESSION_ID=generic-id", stdout)
        self.assertEqual(output.read_text(encoding="utf-8"), "final answer")
        stem = output.with_suffix("")
        self.assertIn("[events]", Path(f"{stem}.log").read_text(encoding="utf-8"))
        self.assertTrue(Path(f"{stem}.events.jsonl").is_file())
        self.assertTrue(Path(f"{stem}.stderr.log").is_file())

    def test_resume_passes_session_id(self):
        _, result, runner, _ = self.invoke("success", session="prior-id")
        self.assertEqual(result, 0)
        command = runner.call_args[0][0]
        self.assertEqual(command[command.index("resume") + 1], "prior-id")
        self.assertEqual(self.invoke("missing-session", session="prior-id")[3], "SESSION_ID=prior-id\n")

    def test_recursion_and_invalid_timing_are_blocked_before_launch(self):
        for key, value in ((codex_exec.ACTIVE, "1"), ("RULERTU_CODEX_TIMEOUT", "nan"),
                           ("RULERTU_CODEX_HEARTBEAT", "0"), ("RULERTU_CODEX_TIMEOUT", "bad")):
            with self.subTest(key=key), environment(**{key: value}):
                _, code, runner, _ = self.invoke("success")
                self.assertEqual(code, 2)
                runner.assert_not_called()

    def test_real_child_inherits_marker_and_times_out_with_heartbeat(self):
        script = self.root / "fake.py"
        script.write_text("import os, time\nprint(os.environ['RULERTU_CODEX_ACTIVE'], flush=True)\n"
                          "time.sleep(30)\n", encoding="utf-8")
        out = self.root / "answer.md"
        with environment(RULERTU_CODEX_HEARTBEAT="0.1", RULERTU_CODEX_TIMEOUT="1"), \
             mock.patch.object(codex_exec, "repository_for", return_value=self.root), \
             mock.patch.object(codex_exec, "resolve_cli", return_value=[sys.executable, str(script)]), \
             contextlib.redirect_stderr(io.StringIO()) as err, contextlib.redirect_stdout(io.StringIO()) as stdout:
            self.assertEqual(codex_exec.main(["cli", str(out), "demo"]), 3)
        self.assertIn("Waiting for Codex", err.getvalue())
        self.assertEqual(stdout.getvalue(), "")
        self.assertEqual(out.with_suffix(".events.jsonl").read_text().strip(), "1")
        self.assertIn("timed out", out.with_suffix(".log").read_text())
        self.assertFalse(out.exists())
        self.assertFalse(list(self.root.glob(".codex-*")))

    def test_missing_blank_and_stale_answers_are_protocol_failures(self):
        for mode in ("missing-answer", "blank"):
            with self.subTest(mode=mode):
                output, code, _, stdout = self.invoke(mode)
                self.assertEqual(code, 4)
                self.assertFalse(output.exists())
                self.assertNotIn("SESSION_ID=", stdout)
        output.write_text("previous answer", encoding="utf-8")
        for mode in ("missing-answer", "blank", "missing-session", "invalid-encoding"):
            with self.subTest(stale=mode):
                _, code, _, stdout = self.invoke(mode)
                self.assertEqual(code, 4)
                self.assertEqual(output.read_text(encoding="utf-8"), "previous answer")
                self.assertNotIn("SESSION_ID=", stdout)
        self.assertEqual(self.invoke("success")[1], 0)
        self.assertEqual(output.read_text(encoding="utf-8"), "final answer")

    def test_failure_timeout_and_protocol_exit_codes(self):
        for mode, expected in (("failure", 3), ("timeout", 3), ("missing-session", 4)):
            with self.subTest(mode=mode):
                _, result, _, _ = self.invoke(mode)
                self.assertEqual(result, expected)

    def test_input_exit_code(self):
        self.assertEqual(codex_exec.main(["codex_exec.py"]), 2)
        self.assertEqual(codex_exec.main(["codex_exec.py", str(self.root / "o.md"), "   "]), 2)


if __name__ == "__main__":
    unittest.main()

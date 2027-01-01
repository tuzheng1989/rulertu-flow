"""U7: agent.py 统一入口接线——doctor 报告、run/prepare/record/status/resume 编排与退出码。"""
from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

import agent  # noqa: E402
from runtime import state  # noqa: E402

# 与 U5 委派模板一致:标题半角冒号、字段全角冒号;U1/U2 依赖无环、文件不重叠
VALID_UNIT_MAP = """\
## U1: 基础模块
- 目标:交付基础模块
- 文件边界:src/a.py, tests/test_a.py
- 依赖:无
- 验收与判分命令:python -m unittest tests.test_a
- 风险档:普通

## U2: 上层模块
- 目标:使用基础模块
- 文件边界:src/b.py
- 依赖:U1
- 验收与判分命令:python -m unittest tests.test_b
- 风险档:高危(跨模块契约)
"""

# 与 brief-reports U1 回报格式一致:七个分节齐全、判分命令带序号、值在分节正文、
# 派发配置行;zcode auditor 绑定模型为 glm-5.4
PASSED_AUDITOR_REPORT = """\
## 评审对象
src/a.py 的单元差异
## 对比基点
integration/cross-host-agents
## 判分复跑
C1: python -m unittest tests.test_a
退出码 0
## 必修
## 建议
## 未核实范围
## 结论:通过

派发配置:模型 glm-5.4 / 推理档 max
"""


class CliTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.repo = Path(directory.name) / "流 水 仓库"
        self.repo.mkdir()
        patcher = mock.patch.object(agent.runner, "repository_for", return_value=self.repo)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.stdout = io.StringIO()

    def invoke(self, argv, *, patches=()):
        self.stdout = io.StringIO()  # 每次调用独立捕获,避免多次 invoke 输出拼接
        self.stderr = io.StringIO()  # 保留 stderr 供拒绝原因断言(U3 评审 S2)
        with contextlib.redirect_stdout(self.stdout), contextlib.redirect_stderr(self.stderr):
            with mock.patch.multiple(agent, **patches) if patches else contextlib.suppress():
                code = agent.main(argv)
        return code, self.stdout.getvalue()

    def write_task(self, payload: dict) -> str:
        path = self.repo / "任 务.json"
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        return str(path)


class DoctorTests(CliTestCase):
    def setUp(self):
        super().setUp()
        self.stub = self.repo / "fake-cli.py"
        self.stub.write_text("print('fake-cli 9.9.9')", encoding="utf-8")

    def test_doctor_reports_resolved_cli_version_and_profile(self):
        empty_home = self.repo / "空 codex home"
        empty_home.mkdir()
        with mock.patch.object(agent.runner, "resolve_cli", return_value=[sys.executable, str(self.stub)]), \
             mock.patch.dict(os.environ, {"CODEX_HOME": str(empty_home)}):
            code, output = self.invoke(["doctor", "--host", "zcode"])
        self.assertEqual(code, 0)
        report = json.loads(output)
        self.assertEqual(report["host"], "zcode")
        planner = report["roles"]["planner"]
        self.assertEqual((planner["kind"], planner["cli"], planner["model"]), ("external", "claude", "opus"))
        self.assertEqual(planner["resolved"]["version"], "9.9.9")
        self.assertEqual(planner["resolved"]["source"], "npm-wrapper")
        self.assertIsNone(report["contract_version"])  # 源码布局无缓存版本号
        self.assertIn("contract_version", report)
        executor = report["roles"]["executor"]
        self.assertEqual((executor["profile"]["exists"], executor["model"]),
                         (False, "glm-5.3-flash"))
        auditor = report["roles"]["auditor"]
        self.assertEqual((auditor["kind"], auditor["model"], auditor["cli"]),
                         ("native", "glm-5.4", None))
        self.assertTrue(all(entry["contract"]["ok"] for entry in report["roles"].values()))

    def test_doctor_reports_error_when_wrapper_probe_crashes(self):
        """退出码非 0 时 Node 崩溃页脚的版本号不得被当成 CLI 版本(必须报 error)。"""
        crasher = self.repo / "crash-cli.py"
        crasher.write_text(
            "import sys; sys.stderr.write('Error: Missing optional dependency @openai/codex-win32-arm64\\n'); "
            "sys.stderr.write('Node.js v24.12.0\\n'); sys.exit(1)", encoding="utf-8")
        with mock.patch.object(agent.runner, "resolve_cli", return_value=[sys.executable, str(crasher)]):
            code, output = self.invoke(["doctor", "--host", "zcode"])
        self.assertEqual(code, 0)
        report = json.loads(output)
        for role in ("planner", "executor"):
            resolved = report["roles"][role]["resolved"]
            self.assertIsNone(resolved["version"], role)
            self.assertTrue(resolved["error"], role)
        self.assertNotIn("24.12.0", output)

    def test_doctor_refuses_unknown_host_before_any_probe(self):
        with self.assertRaises(SystemExit):
            agent.main(["doctor", "--host", "cursor"])


class RunWiringTests(CliTestCase):
    def test_run_planner_passes_task_and_flow_root_and_maps_exit_code(self):
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode", "repo": "R",
                                     "plan_text": "方案", "decisions": "取舍"})
        with mock.patch.object(agent.claude, "run_planner",
                               return_value={"ok": True, "run_id": "planner-unit-map-x"}) as dispatch:
            code, _ = self.invoke(["run", "planner", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0)
        self.assertEqual(dispatch.call_args.kwargs["flow_root"], self.repo / ".flow")
        self.assertEqual(dispatch.call_args.args[0]["plan_text"], "方案")

    def test_run_failure_maps_to_exit_one_and_host_conflict_refuses(self):
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode", "repo": "R",
                                     "plan_text": "方案", "decisions": "取舍"})
        with mock.patch.object(agent.claude, "run_planner", return_value={"ok": False, "errors": ["x"]}):
            code, _ = self.invoke(["run", "planner", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 1)
        code, _ = self.invoke(["run", "planner", "--host", "claude-code", "--task", task_path])
        self.assertEqual(code, 2)

    def test_run_refuses_missing_required_keys_without_dispatch(self):
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode"})
        with mock.patch.object(agent.codex, "execute") as execute:
            code, _ = self.invoke(["run", "executor", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 2)
        execute.assert_not_called()


class PlannerE2ETests(CliTestCase):
    def test_run_planner_prints_run_id_before_dispatch_and_returns_map(self):
        stub = self.repo / "claude-stub.py"
        stub.write_text(
            "import json, sys\n"
            "text = sys.stdin.buffer.read().decode('utf-8')\n"
            "assert '单元图撰写者' in text and '定稿方案正文' in text, 'delegation missing on stdin'\n"
            f"print(json.dumps({{'result': {VALID_UNIT_MAP!r}, 'session_id': 'sess-p1'}}))\n",
            encoding="utf-8")
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode", "repo": str(self.repo),
                                     "plan_text": "定稿方案正文", "decisions": "取舍甲"})
        with mock.patch.object(agent.claude.runner, "resolve_cli",
                               return_value=[sys.executable, str(stub)]):
            code, output = self.invoke(["run", "planner", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0, output)
        first_line, _, rest = output.partition("\n")
        self.assertRegex(first_line, r"^RUN_ID=planner-unit-map-\S+$")
        result = json.loads(rest)
        self.assertEqual((result["ok"], result["valid"], result["session_id"]), (True, True, "sess-p1"))
        self.assertEqual([unit["id"] for unit in result["units"]], ["U1", "U2"])
        self.assertIn("## U1", result["unit_map"])
        self.assertFalse((self.repo / ".flow" / "unit-map.md").exists())


class AuditorFlowTests(CliTestCase):
    def prepare(self) -> str:
        task_path = self.write_task({
            "workflow_id": "w1", "unit_id": "U1", "target": "src/a.py 的单元差异",
            "base": "integration/cross-host-agents",
            "questions": ["差异是否越界", "判分是否可靠"],
            "scoring_commands": ["python -m unittest tests.test_a"],
        })
        code, output = self.invoke(["prepare", "auditor", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0, output)
        _, _, after = output.partition("RUN_ID=")
        run_id = after.split()[0]
        return run_id

    def test_prepare_writes_delegation_and_status_starts_awaiting(self):
        run_id = self.prepare()
        run_dir = self.repo / ".flow" / "runs" / run_id
        task = json.loads((run_dir / "attempts" / "1" / "task.json").read_text(encoding="utf-8"))
        self.assertIn("# Auditor", task["delegation"])
        self.assertIn("glm-5.4", task["delegation"])
        self.assertEqual(task["header"]["target"], "src/a.py 的单元差异")
        self.assertEqual(self.invoke(["status", "--run-id", run_id])[0], 0)
        status = json.loads(self.invoke(["status", "--run-id", run_id])[1])
        self.assertEqual((status["status"]["state"], status["status"]["attempt"]), ("running", 1))
        self.assertTrue(status["needs_verification"])

    def test_record_passed_report_closes_run_and_returns_verdict(self):
        run_id = self.prepare()
        report = self.repo / "评 审回报.md"
        report.write_text(PASSED_AUDITOR_REPORT, encoding="utf-8")
        code, output = self.invoke(["record", "auditor", "--run-id", run_id,
                                    "--result", str(report), "--evidence", "interface-evidence"])
        self.assertEqual(code, 0, output)
        verdict = json.loads(output)
        self.assertEqual((verdict["verdict"], verdict["model_status"]), ("passed", "confirmed"))
        status = json.loads(self.invoke(["status", "--run-id", run_id])[1])
        self.assertEqual((status["status"]["state"], status["status"]["deliverable"]),
                         ("finished", "valid"))

    def test_record_without_dispatch_evidence_is_blocked_and_marks_failed(self):
        run_id = self.prepare()
        report = self.repo / "回 报.md"
        report.write_text(PASSED_AUDITOR_REPORT, encoding="utf-8")
        code, output = self.invoke(["record", "auditor", "--run-id", run_id, "--result", str(report)])
        self.assertEqual(code, 1)
        self.assertEqual(json.loads(output)["verdict"], "blocked")
        status = json.loads(self.invoke(["status", "--run-id", run_id])[1])
        self.assertEqual((status["status"]["state"], status["status"]["deliverable"]),
                         ("failed", "invalid"))

    def test_record_persists_report_and_metrics(self):
        """brief-reports U3:回报原文转存尝试目录(唯一一份),计量写盘不随 emit 回传。"""
        run_id = self.prepare()
        report = self.repo / "评 审回报.md"
        report.write_text(PASSED_AUDITOR_REPORT, encoding="utf-8")
        code, output = self.invoke(["record", "auditor", "--run-id", run_id,
                                    "--result", str(report), "--evidence", "interface-evidence"])
        self.assertEqual(code, 0, output)
        attempt_dir = self.repo / ".flow" / "runs" / run_id / "attempts" / "1"
        self.assertEqual((attempt_dir / "report.md").read_text(encoding="utf-8"),
                         PASSED_AUDITOR_REPORT)
        metrics = json.loads((attempt_dir / "metrics.json").read_text(encoding="utf-8"))
        self.assertEqual(metrics["report_chars"], len(PASSED_AUDITOR_REPORT))
        self.assertEqual(metrics["report_path"], str(attempt_dir / "report.md"))
        self.assertNotIn("report_chars", output)
        self.assertIn("metrics_path", json.loads(output))

    def test_record_refuses_replay_on_closed_run(self):
        """已终结 run 重放被拒且不覆写回报原文(U3 评审 S5)。"""
        run_id = self.prepare()
        report = self.repo / "评 审回报.md"
        report.write_text(PASSED_AUDITOR_REPORT, encoding="utf-8")
        code, _ = self.invoke(["record", "auditor", "--run-id", run_id,
                               "--result", str(report), "--evidence", "interface-evidence"])
        self.assertEqual(code, 0)
        attempt_dir = self.repo / ".flow" / "runs" / run_id / "attempts" / "1"
        first_report = (attempt_dir / "report.md").read_text(encoding="utf-8")
        tampered = self.repo / "重 放.md"
        tampered.write_text(PASSED_AUDITOR_REPORT + "\n重放尝试", encoding="utf-8")
        code, _ = self.invoke(["record", "auditor", "--run-id", run_id,
                               "--result", str(tampered), "--evidence", "interface-evidence"])
        self.assertEqual(code, 2)
        self.assertIn("already closed", self.stderr.getvalue())
        self.assertEqual((attempt_dir / "report.md").read_text(encoding="utf-8"), first_report)

    def test_record_refuses_non_auditor_run_and_unknown_run_id(self):
        with self.subTest(case="unknown run id"):
            self.assertEqual(self.invoke(["record", "auditor", "--run-id", "no-such-run",
                                          "--result", "x.md"])[0], 2)
        with self.subTest(case="non auditor run"):
            executor_run = state.create_run(
                self.repo / ".flow", workflow_id="w1", host="zcode", role="executor",
                unit_id="U9", repo="r", worktree="w", branch="b", base_commit="c", base_branch="m",
                requested={"profile": "glm", "model": "m", "reasoning": "max"})
            self.assertEqual(self.invoke(["record", "auditor", "--run-id", executor_run.name,
                                          "--result", "x.md"])[0], 2)


class BriefFlagTests(CliTestCase):
    """brief-reports U3:--brief 只筛选回传字段,错误不截断;默认输出保持完整。"""

    PLANNER_RESULT = {
        "ok": True, "run_id": "planner-unit-map-x", "session_id": "sess-p",
        "units": [{"id": "U1"}], "unit_map": "## U1: 完整正文很长" * 50, "unit_count": 1,
        "candidate_path": "P:/f/.flow/runs/x/attempts/1/unit-map-candidate.md",
        "model_observed": "glm-5.4[1M]",
        "valid": True, "errors": []}

    EXECUTOR_BRIEF = {
        "run_id": "executor-U6-x", "attempt": 1, "attempt_dir": "P:/f/runs/x/attempts/1",
        "process": "ok", "boundary": "ok", "tests": "unverified", "commit": "abc123",
        "file_count": 2, "blockers": [],
        "unverified": ["判分命令未由插件复跑,测试结论不能从 ok 推出"]}

    def test_run_planner_brief_filters_payload(self):
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode", "repo": "R",
                                     "plan_text": "方案", "decisions": "取舍"})
        with mock.patch.object(agent.claude, "run_planner",
                               return_value=self.PLANNER_RESULT):
            code, output = self.invoke(["run", "planner", "--host", "zcode",
                                        "--task", task_path, "--brief"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(sorted(payload),
                         ["candidate_path", "errors", "model_observed",
                          "ok", "run_id", "unit_count", "valid"])
        self.assertNotIn("unit_map", payload)
        self.assertNotIn("units", payload)
        self.assertNotIn("session_id", payload)
        self.assertNotIn("完整正文很长", output)
        self.assertEqual(payload["model_observed"], "glm-5.4[1M]")  # 实际模型随 brief 回传供主会话参考

    def test_run_executor_brief_filters_payload(self):
        task_path = self.write_task({
            "workflow_id": "w1", "host": "zcode", "repo": "R", "unit_id": "U6",
            "unit_goal": "g", "allow_files": ["a.py"], "deps_merged": ["U1"],
            "acceptance": "y", "scoring_commands": ["c"], "risk": "普通",
            "worktree": "W", "branch": "b", "base_commit": "c0", "base_branch": "main"})
        result = {"ok": True, "run_id": "executor-U6-x", "session_id": "sess-e",
                  "commit": "abc123", "changed_files": ["a.py", "b.py"],
                  "attempt_dir": "P:/f/runs/x/attempts/1", "brief": self.EXECUTOR_BRIEF}
        with mock.patch.object(agent.codex, "execute", return_value=result):
            code, output = self.invoke(["run", "executor", "--host", "zcode",
                                        "--task", task_path, "--brief"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(sorted(payload), ["brief", "commit", "errors", "ok", "run_id"])
        self.assertNotIn("changed_files", payload)
        self.assertNotIn("session_id", payload)
        self.assertNotIn("a.py", output)

    def test_resume_brief_filters_payload(self):
        task_path = self.write_task({"unit_id": "U6", "worktree": "w", "branch": "unit/U6"})
        (self.repo / ".flow" / "runs" / "executor-U6-x").mkdir(parents=True)
        result = {"ok": True, "run_id": "executor-U6-x", "session_id": "sess-e",
                  "commit": "abc123", "changed_files": ["a.py"], "attempt_dir": "D",
                  "brief": self.EXECUTOR_BRIEF}
        with mock.patch.object(agent.codex, "repair", return_value=result):
            code, output = self.invoke(["resume", "--run-id", "executor-U6-x",
                                        "--task", task_path, "--brief"])
        self.assertEqual(code, 0)
        payload = json.loads(output)
        self.assertEqual(sorted(payload), ["brief", "commit", "errors", "ok", "run_id"])
        self.assertNotIn("changed_files", payload)

    def test_brief_keeps_long_errors_intact(self):
        """长错误与 blockers 原样回传不截断(U3 评审 S1)。"""
        task_path = self.write_task({
            "workflow_id": "w1", "host": "zcode", "repo": "R", "unit_id": "U6",
            "unit_goal": "g", "allow_files": ["a.py"], "deps_merged": ["U1"],
            "acceptance": "y", "scoring_commands": ["c"], "risk": "普通",
            "worktree": "W", "branch": "b", "base_commit": "c0", "base_branch": "main"})
        long_list = [f"越界文件清单第{n}项——" + "路径细节" * 20 for n in range(15)]
        result = {"ok": False, "run_id": "executor-U6-x", "commit": None,
                  "changed_files": ["rogue.txt"], "attempt_dir": "D",
                  "brief": {**self.EXECUTOR_BRIEF, "process": "exit 3",
                            "boundary": "not-checked", "commit": None, "file_count": 0,
                            "blockers": ["process exit 3", *long_list]},
                  "errors": ["process exit 3", *long_list]}
        with mock.patch.object(agent.codex, "execute", return_value=result):
            code, output = self.invoke(["run", "executor", "--host", "zcode",
                                        "--task", task_path, "--brief"])
        self.assertEqual(code, 1)
        payload = json.loads(output)
        self.assertEqual(payload["errors"], result["errors"])
        self.assertEqual(payload["brief"]["blockers"], result["brief"]["blockers"])
        self.assertIn("越界文件清单第14项", output)

    def test_default_output_keeps_full_payload(self):
        task_path = self.write_task({"workflow_id": "w1", "host": "zcode", "repo": "R",
                                     "plan_text": "方案", "decisions": "取舍"})
        with mock.patch.object(agent.claude, "run_planner",
                               return_value=self.PLANNER_RESULT):
            code, output = self.invoke(["run", "planner", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0)
        self.assertIn("unit_map", json.loads(output))
        self.assertIn("units", json.loads(output))


class ExecutorEvidenceTests(CliTestCase):
    """brief-reports U3:prepare auditor 接受可选执行证据引用,核对工作流/单元/提交。"""

    def make_executor_run(self, *, unit_id="U1", workflow_id="w1", commit="abc123") -> str:
        run_dir = state.create_run(
            self.repo / ".flow", workflow_id=workflow_id, host="zcode", role="executor",
            unit_id=unit_id, repo="r", worktree="w", branch="b", base_commit="c0",
            base_branch="m", requested={"profile": "glm", "model": "m", "reasoning": "max"})
        state.start_attempt(run_dir, {"task": {}})
        state.finish_attempt(run_dir, state="finished", process_exit=0, deliverable="valid",
                             result_data={"session_id": "s", "commit": commit,
                                          "changed_files": ["a.py"], "exit_code": 0})
        return run_dir.name

    def prepare_task(self, **overrides) -> str:
        payload = {"workflow_id": "w1", "unit_id": "U1", "target": "src/a.py 的单元差异",
                   "base": "integration/x", "questions": ["差异是否越界"],
                   "scoring_commands": ["python -m unittest tests.test_a"],
                   "expected_commit": "abc123"}
        payload.update(overrides)
        return self.write_task(payload)

    def test_prepare_links_executor_evidence(self):
        run_id = self.make_executor_run()
        task_path = self.prepare_task()
        code, output = self.invoke(["prepare", "auditor", "--host", "zcode", "--task", task_path,
                                    "--executor-evidence", f"{run_id}:1"])
        self.assertEqual(code, 0, output)
        payload = json.loads(output[output.index("{"):])
        evidence = payload["executor_evidence"]
        self.assertEqual(evidence["run_id"], run_id)
        self.assertEqual(evidence["attempt"], 1)
        self.assertEqual(evidence["commit"], "abc123")
        self.assertEqual(Path(evidence["result_path"]).name, "result.json")

    def test_prepare_evidence_refusals(self):
        run_id = self.make_executor_run(unit_id="U1", workflow_id="w1", commit="abc123")
        wrong_unit_run = self.make_executor_run(unit_id="U9", workflow_id="w1")
        wrong_flow_run = self.make_executor_run(unit_id="U1", workflow_id="w9")
        before = {path.name for path in (self.repo / ".flow" / "runs").iterdir()}
        cases = [
            ("workflow mismatch", f"{wrong_flow_run}:1", dict(), "another workflow"),
            ("unit mismatch", f"{wrong_unit_run}:1", dict(), "another unit"),
            ("attempt missing", f"{run_id}:9", dict(), "no recorded result"),
            ("path-like run id", "../x:1", dict(), "plain run id"),
            ("bad format", "no-colon", dict(), "RUN_ID:ATTEMPT"),
            ("commit mismatch", f"{run_id}:1", dict(expected_commit="wrong"), "does not match"),
            ("unit required", f"{run_id}:1", dict(unit_id=None), "unit_id is required"),
        ]
        for label, reference, overrides, needle in cases:
            with self.subTest(label=label):
                task_path = self.prepare_task(**overrides)
                code, _ = self.invoke(["prepare", "auditor", "--host", "zcode", "--task", task_path,
                                       "--executor-evidence", reference])
                self.assertEqual(code, 2, label)
                self.assertIn(needle, self.stderr.getvalue(), label)  # 拒绝原因可归因(S2)
        # 拒绝路径不落 auditor run 记录
        self.assertEqual({path.name for path in (self.repo / ".flow" / "runs").iterdir()}, before)

    def test_prepare_refuses_auditor_run_as_evidence(self):
        """引用 auditor run 的证据被拒(U3 评审 S2):角色核对不可删。"""
        task_path = self.prepare_task()
        code, output = self.invoke(["prepare", "auditor", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0, output)
        _, _, after = output.partition("RUN_ID=")
        auditor_run_id = after.split()[0]
        code, _ = self.invoke(["prepare", "auditor", "--host", "zcode",
                               "--task", self.prepare_task(),
                               "--executor-evidence", f"{auditor_run_id}:1"])
        self.assertEqual(code, 2)
        self.assertIn("not an executor run", self.stderr.getvalue())

    def test_prepare_without_evidence_still_works(self):
        task_path = self.prepare_task()
        code, output = self.invoke(["prepare", "auditor", "--host", "zcode", "--task", task_path])
        self.assertEqual(code, 0, output)
        self.assertNotIn("executor_evidence", json.loads(output[output.index("{"):]))


class ResumeWiringTests(CliTestCase):
    def test_resume_passes_task_and_run_dir_and_maps_exit_code(self):
        task_path = self.write_task({"unit_id": "U6", "worktree": "w", "branch": "unit/U6"})
        run_dir = self.repo / ".flow" / "runs" / "executor-U6-x"
        run_dir.mkdir(parents=True)
        with mock.patch.object(agent.codex, "repair",
                               return_value={"ok": True, "commit": "abc"}) as repair:
            code, _ = self.invoke(["resume", "--run-id", "executor-U6-x", "--task", task_path])
        self.assertEqual(code, 0)
        self.assertEqual(repair.call_args.args[1], run_dir)
        with mock.patch.object(agent.codex, "repair", return_value={"ok": False, "errors": ["e"]}):
            code, _ = self.invoke(["resume", "--run-id", "executor-U6-x", "--task", task_path])
        self.assertEqual(code, 1)

    def test_resume_refuses_unknown_run_id_without_calling_repair(self):
        task_path = self.write_task({"unit_id": "U6", "worktree": "w", "branch": "unit/U6"})
        with mock.patch.object(agent.codex, "repair") as repair:
            code, _ = self.invoke(["resume", "--run-id", "missing-run", "--task", task_path])
        self.assertEqual(code, 2)
        repair.assert_not_called()


if __name__ == "__main__":
    unittest.main()

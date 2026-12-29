"""U6: Codex Executor 调用器——argv 形态、委派文本、前置检查、提交核实与 execute/repair 编排。"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import codex, state  # noqa: E402

BINDING = {"role": "executor", "kind": "external", "cli": "codex", "profile": "glm",
           "model": "glm-5.3-flash", "reasoning": "max"}

GIT_IDENTITY = ["-c", "user.email=test@example.com", "-c", "user.name=test",
                "-c", "commit.gpgsign=false"]

# 替身 codex:读 stdin 委派、写 -o 报告、发 thread.started、按 FAKE_* 环境变量决定行为
FAKE_CODEX = """\
import json
import os
import subprocess
import sys
import time
from pathlib import Path

args = sys.argv[1:]
dump = os.environ.get("FAKE_ARGV_OUT")
if dump:
    Path(dump).write_text(json.dumps(args), encoding="utf-8")

captured = sys.stdin.read()
capture = os.environ.get("FAKE_STDIN_OUT")
if capture:
    Path(capture).write_text(captured, encoding="utf-8")

output = Path(args[args.index("-o") + 1])
output.write_text("# executor report\\n", encoding="utf-8")

if os.environ.get("FAKE_THREAD", "1") == "1":
    print(json.dumps({"type": "thread.started",
                      "thread_id": os.environ.get("FAKE_THREAD_ID", "sess-u6")}), flush=True)

mode = os.environ.get("FAKE_MODE", "commit")
if mode == "exit3":
    sys.exit(3)
if mode == "commit":
    rels = os.environ.get("FAKE_COMMIT_FILES",
                          os.environ.get("FAKE_COMMIT_FILE", "src/app.py")).split(",")
    for rel in rels:
        target = Path.cwd() / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(f"executor change {time.time_ns()}\\n", encoding="utf-8")
        subprocess.run(["git", "add", rel], check=True)
    subprocess.run(["git", *["-c", "user.email=test@example.com", "-c", "user.name=test",
                             "-c", "commit.gpgsign=false"], "commit", "-m", "executor unit work"],
                   check=True)
sys.exit(0)
"""


def environment(**values):
    # 整体替换 os.environ,保留 Windows 下既有的空 Git 配置变量(与 test_codex_exec 同法)
    return mock.patch.object(codex.os, "environ", {**codex.os.environ, **values})


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(["git", *GIT_IDENTITY, *args], cwd=repo, capture_output=True,
                            text=True, encoding="utf-8", check=True)
    return result.stdout.strip()


def write_file(repo: Path, rel: str, content: str) -> None:
    path = repo / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def make_repo(root: Path, *, branch: str, chinese_dir: bool = False) -> tuple[Path, str]:
    name = Path("中文 仓库 目录") / "repo" if chinese_dir else Path("repo")
    repo = root / name
    repo.mkdir(parents=True)
    git(repo, "init", "-b", "main")
    write_file(repo, "src/app.py", "original\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "base")
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-b", branch)
    return repo, base


def make_task(repo: Path, base: str, branch: str, **overrides) -> dict:
    task = {
        "workflow_id": "flow-2026-12-24",
        "host": "zcode",
        "unit_id": "U6",
        "unit_goal": "Codex Executor 调用器",
        "allow_files": ["src/app.py"],
        "deps_merged": ["U1", "U2"],
        "acceptance": "判分命令全绿才提交",
        "scoring_commands": ["python -m unittest discover -s plugins/rulertu-flow/tests -v"],
        "risk": "低",
        "repo": str(repo),
        "worktree": str(repo),
        "branch": branch,
        "base_commit": base,
        "base_branch": "main",
    }
    task.update(overrides)
    return task


class ExecutorTestCase(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.fake = self.root / "fake_codex.py"
        self.fake.write_text(FAKE_CODEX, encoding="utf-8")
        self.home = self.root / "codex-home"
        self.home.mkdir()
        (self.home / "glm.config.toml").write_text("# profile\n", encoding="utf-8")

    def run_execute(self, task, flow=None, **env):
        flow = self.root / "flow" if flow is None else Path(flow)
        merged = {"CODEX_HOME": str(self.home), **env}
        with environment(**merged), mock.patch.object(
                codex.runner, "resolve_cli",
                return_value=[sys.executable, str(self.fake)]):
            return codex.execute(task, flow_root=flow, timeout=60, heartbeat=5)


class CommandTests(unittest.TestCase):
    def test_first_command_argv_is_frozen(self):
        """build_first_command:argv 精确符合冻结形态(思考档走 --effort 专用旗标,0.180.0 实测)。"""
        worktree, output = Path("C:/wt"), Path("C:/out/report.md")
        argv = codex.build_first_command(["codex"], BINDING, worktree, output)
        self.assertEqual(argv, ["codex", "exec", "-p", "glm", "-m", "glm-5.3-flash",
                                "--effort", "max", "-s", "workspace-write",
                                "-C", str(worktree), "--json", "-o", str(output), "-"])

    def test_repair_command_resumes_with_identical_triple(self):
        """build_repair_command:binding 旗标在 resume 子命令之前(0.180.0 实测形态),三参数与首次一致。"""
        worktree, output = Path("C:/wt"), Path("C:/out/report.md")
        first = codex.build_first_command(["codex"], BINDING, worktree, output)
        repair = codex.build_repair_command(["codex"], BINDING, "sess-9", output)
        self.assertEqual(repair, ["codex", "exec", "-p", "glm", "-m", "glm-5.3-flash",
                                  "--effort", "max", "resume", "sess-9",
                                  "--json", "-o", str(output), "-"])
        self.assertNotIn("-C", repair)
        # binding 旗标必须先于子命令(resume 后给 -p 即被拒),三参数与首次一致
        self.assertEqual([repair[repair.index(f) + 1] for f in ("-p", "-m", "--effort")],
                         [first[first.index(f) + 1] for f in ("-p", "-m", "--effort")])
        self.assertLess(repair.index("--effort"), repair.index("resume"))


class DelegationTests(unittest.TestCase):
    @staticmethod
    def delegation_task() -> dict:
        return {
            "unit_id": "U6",
            "unit_goal": "Codex Executor 调用器",
            "allow_files": ["a.py", "b/c.py"],
            "deps_merged": ["U1", "U2"],
            "acceptance": "判分命令全绿才提交",
            "scoring_commands": ["python -m unittest discover -v"],
            "branch": "unit/u6-executor",
        }

    def test_delegation_contains_contract_and_header_fields(self):
        """build_delegation:契约全文在前,委派头含单元五项与提交规则。"""
        contract = "CONTRACT-FULL-TEXT"
        task = self.delegation_task()
        text = codex.build_delegation(contract, task)
        self.assertLess(text.index(contract), text.index("## 委派头"))
        self.assertIn("单元:U6 — Codex Executor 调用器", text)
        for item in ("文件边界", "a.py", "b/c.py", "依赖单元已合并", "U1", "U2",
                     "判分命令全绿才提交", "python -m unittest discover -v",
                     "unit/u6-executor", "不推送、不合并、不改主工作区", "回报:实际改动文件"):
            self.assertIn(item, text)

    def test_first_run_delegation_carries_notes_and_hints(self):
        """build_delegation 首跑:恒附执行说明;给实施线索时渲染编号段,不给则无该段。"""
        contract = "CONTRACT-FULL-TEXT"
        task = self.delegation_task()
        base = codex.build_delegation(contract, task)
        self.assertIn("## 执行说明", base)
        self.assertIn(codex.FIRST_RUN_NOTES, base)
        self.assertNotIn("## 实施线索", base)
        hinted = codex.build_delegation(contract, task, hints=["线索一", "线索二"])
        self.assertIn("## 实施线索", hinted)
        self.assertIn("1. 线索一", hinted)
        self.assertIn("2. 线索二", hinted)

    def test_repair_delegation_carries_target_and_evidence(self):
        """build_delegation 返修:渲染返修对象与五项证据,不附首跑执行说明与线索段。"""
        contract = "CONTRACT-FULL-TEXT"
        task = self.delegation_task()
        context = {"failure": "门禁红", "repro": "跑 x 用例", "evidence": "尝试 1 日志",
                   "keep": "不改公开接口", "reverify": "先 x 后全部判分"}
        text = codex.build_delegation(contract, task, repair_context=context,
                                      repair_target="单元 U6、尝试 2、被检提交 abc1234")
        self.assertIn("## 返修", text)
        self.assertIn("返修对象:单元 U6、尝试 2、被检提交 abc1234", text)
        self.assertIn(codex.REPAIR_NOTES, text)
        self.assertIn("## 返修证据", text)
        self.assertIn("| 失败行为 | 门禁红 |", text)
        self.assertIn("| 保持条件 | 不改公开接口 |", text)
        self.assertNotIn("## 执行说明", text)
        self.assertNotIn("## 实施线索", text)


class PreflightTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        # 分支校验(F3)要求 worktree 是 HEAD 恰在 task 分支上的真实 git 仓库
        self.worktree, _ = make_repo(self.root, branch="unit/u6-branch")
        self.task = {
            "host": "zcode",
            "worktree": str(self.worktree),
            "branch": "unit/u6-branch",
            "allow_files": ["src/app.py"],
            "scoring_commands": ["python -m unittest discover -v"],
            "deps_merged": ["U1", "U2"],
        }

    def test_profile_missing_is_reported(self):
        """preflight:profile 配置缺失(空 CODEX_HOME 目录)时报错。"""
        empty = self.root / "empty-home"
        empty.mkdir()
        result = codex.preflight(self.task, codex_home=empty)
        self.assertFalse(result["ok"])
        self.assertTrue(any("glm.config.toml" in item for item in result["errors"]))
        with environment(CODEX_HOME=str(empty)):
            env_result = codex.preflight(self.task)
        self.assertFalse(env_result["ok"])

    def test_missing_or_empty_fields_are_reported(self):
        """preflight:必填键缺失或为空、worktree 不存在时逐项报错。"""
        cases = [
            ({"allow_files": None}, "allow_files"),
            ({"allow_files": []}, "allow_files"),
            ({"scoring_commands": []}, "scoring_commands"),
            ({"deps_merged": []}, "deps_merged"),
            ({"worktree": str(self.root / "missing")}, "worktree"),
        ]
        for overrides, needle in cases:
            with self.subTest(**overrides):
                result = codex.preflight({**self.task, **overrides})
                self.assertFalse(result["ok"])
                self.assertIn(needle, " ".join(result["errors"]))

    def test_wrong_branch_is_reported(self):
        """preflight:worktree 分支与 task 不符时报错。"""
        result = codex.preflight({**self.task, "branch": "unit/elsewhere"})
        self.assertFalse(result["ok"])
        self.assertIn("wrong branch", " ".join(result["errors"]))

    def test_non_repository_worktree_is_reported(self):
        """preflight:非 git 仓库的 worktree 读不到分支时报错。"""
        plain = self.root / "plain"
        plain.mkdir()
        result = codex.preflight({**self.task, "worktree": str(plain)})
        self.assertFalse(result["ok"])
        self.assertTrue(any("branch" in item for item in result["errors"]))

    def test_all_present_passes(self):
        """preflight:profile 配置与任务五项齐备时通过,缺配置时拒绝。"""
        without = self.root / "home-without-profile"
        self.assertFalse(codex.preflight(self.task, codex_home=without)["ok"])
        home = self.root / "home"
        home.mkdir()
        (home / "glm.config.toml").write_text("", encoding="utf-8")
        result = codex.preflight(self.task, codex_home=home)
        self.assertTrue(result["ok"])
        self.assertEqual(result["errors"], [])

    def test_hints_and_repair_context_are_validated(self):
        """preflight:线索超三条/类型错、返修证据未知键/缺项/类型错/空 failure 逐项报错。"""
        context = {"failure": "f", "repro": "r", "evidence": "e", "keep": "k", "reverify": "v"}
        cases = [
            ({"implementation_hints": ["a", "b", "c", "d"]}, "at most 3"),
            ({"implementation_hints": "线索"}, "must be a list"),
            ({"implementation_hints": ["a", "  "]}, "non-empty strings"),
            ({"repair_context": {**context, "extra": "x"}}, "unknown fields"),
            ({"repair_context": {"failure": "f"}}, "missing fields"),
            ({"repair_context": {**context, "repro": 1}}, "must be a string"),
            ({"repair_context": {**context, "failure": "   "}}, "must be non-empty"),
            ({"repair_context": ["failure"]}, "must be an object"),
        ]
        for overrides, needle in cases:
            with self.subTest(needle=needle):
                result = codex.preflight({**self.task, **overrides})
                self.assertFalse(result["ok"])
                self.assertIn(needle, " ".join(result["errors"]))

    def test_valid_hints_and_repair_context_pass(self):
        """preflight:合法线索与返修证据不拦截;旧任务不带新字段同样通过。"""
        home = self.root / "home-ok"
        home.mkdir()
        (home / "glm.config.toml").write_text("", encoding="utf-8")
        context = {"failure": "f", "repro": "r", "evidence": "e", "keep": "k", "reverify": "v"}
        result = codex.preflight({**self.task, "implementation_hints": ["线索一"],
                                  "repair_context": context}, codex_home=home)
        self.assertTrue(result["ok"], result)
        plain = codex.preflight(self.task, codex_home=home)
        self.assertTrue(plain["ok"], plain)


class VerifyCommitTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_committed_in_boundary_passes(self):
        """verify_commit:分支匹配、已提交且文件在边界内时通过。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        write_file(repo, "src/app.py", "changed\n")
        git(repo, "add", "src/app.py")
        git(repo, "commit", "-m", "work")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["src/app.py"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["commit"], git(repo, "rev-parse", "HEAD"))
        self.assertEqual(result["changed_files"], ["src/app.py"])

    def test_head_on_wrong_branch_fails(self):
        """verify_commit:HEAD 在错误分支时报错。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        git(repo, "checkout", "-b", "elsewhere/branch")
        write_file(repo, "src/app.py", "changed\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "work")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["src/app.py"])
        self.assertFalse(result["ok"])
        self.assertTrue(any("wrong branch" in item for item in result["errors"]))

    def test_no_commit_fails_with_empty_commit(self):
        """verify_commit:相对基点无提交时报错且 commit 为空。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["src/app.py"])
        self.assertFalse(result["ok"])
        self.assertIsNone(result["commit"])
        self.assertEqual(result["changed_files"], [])
        self.assertTrue(result["errors"])

    def test_out_of_boundary_change_is_rejected(self):
        """verify_commit:边界外文件被拒绝并在 changed_files 中列出。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        write_file(repo, "rogue.txt", "outside\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "rogue")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["src/app.py"])
        self.assertFalse(result["ok"])
        self.assertIn("rogue.txt", result["changed_files"])
        self.assertIn("rogue.txt", " ".join(result["errors"]))

    def test_repo_path_with_chinese_and_spaces(self):
        """verify_commit:中文与空格的仓库目录路径同样可用。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify", chinese_dir=True)
        write_file(repo, "src/app.py", "changed\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "work")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["src/app.py"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["changed_files"], ["src/app.py"])

    def test_non_repository_reports_error_without_raising(self):
        """verify_commit:非 git 仓库返回错误而不抛异常。"""
        bare = self.root / "not-a-repo"
        bare.mkdir()
        result = codex.verify_commit(bare, "main", "head~1", ["a.py"])
        self.assertFalse(result["ok"])
        self.assertTrue(result["errors"])
        self.assertIsNone(result["commit"])

    def test_non_ascii_in_boundary_filename_passes(self):
        """verify_commit:边界内中文文件名按可读原文匹配,不误判越界。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        write_file(repo, "docs/说明文档.md", "内容\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "docs")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["docs/说明文档.md"])
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["changed_files"], ["docs/说明文档.md"])

    def test_non_ascii_out_of_boundary_is_rejected_verbatim(self):
        """verify_commit:越界中文文件名被拒绝且错误信息为可读原文。"""
        repo, base = make_repo(self.root, branch="unit/u6-verify")
        write_file(repo, "外部/机密.md", "机密\n")
        git(repo, "add", ".")
        git(repo, "commit", "-m", "rogue")
        result = codex.verify_commit(repo, "unit/u6-verify", base, ["docs/说明文档.md"])
        self.assertFalse(result["ok"])
        self.assertIn("外部/机密.md", result["changed_files"])
        self.assertIn("外部/机密.md", " ".join(result["errors"]))


class ExecuteTests(ExecutorTestCase):
    def test_execute_success_commits_and_finishes(self):
        """execute 端到端:替身真实提交边界内文件,run 以 finished/valid 收尾并记录 commit。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        stdin_out = self.root / "stdin-capture.txt"
        result = self.run_execute(task, FAKE_STDIN_OUT=str(stdin_out))
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["session_id"], "sess-u6")
        self.assertEqual(result["changed_files"], ["src/app.py"])
        head = git(repo, "rev-parse", "HEAD")
        self.assertEqual(result["commit"], head)
        self.assertTrue(result["run_id"].startswith("executor-U6-"))
        run_dir = self.root / "flow" / "runs" / result["run_id"]
        record = state.read_run(run_dir)
        self.assertEqual(record["status"]["state"], "finished")
        self.assertEqual(record["status"]["deliverable"], "valid")
        self.assertEqual(record["status"]["process_exit"], 0)
        self.assertEqual(record["status"]["attempt"], 1)
        self.assertEqual(record["manifest"]["role"], "executor")
        self.assertEqual(record["manifest"]["requested"]["profile"], "glm")
        self.assertTrue(record["attempts"][0]["has_result"])
        result_data = json.loads(
            (run_dir / "attempts" / "1" / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result_data["session_id"], "sess-u6")
        self.assertEqual(result_data["commit"], head)
        self.assertEqual(result_data["changed_files"], ["src/app.py"])
        self.assertEqual(result_data["exit_code"], 0)
        self.assertIn("-p glm", result_data["commands"])
        self.assertEqual((run_dir / "attempts" / "1" / "report.md").read_text(encoding="utf-8"),
                         "# executor report\n")
        attempt_task = json.loads(
            (run_dir / "attempts" / "1" / "task.json").read_text(encoding="utf-8"))
        self.assertTrue(attempt_task["delegation"].startswith("# Executor"))
        self.assertIn("## 委派头", attempt_task["delegation"])
        self.assertIn("单元:U6 — Codex Executor 调用器", attempt_task["delegation"])
        self.assertEqual(Path(result["attempt_dir"]).name, "1")
        captured = stdin_out.read_text(encoding="utf-8")
        self.assertIn("# Executor", captured)
        self.assertIn("## 委派头", captured)

    def test_execute_rejects_out_of_boundary_change(self):
        """execute 越界:替身提交边界外文件,run 以 failed/invalid 收尾并列出越界文件。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task, FAKE_COMMIT_FILE="rogue.txt")
        self.assertFalse(result["ok"])
        self.assertEqual(result["changed_files"], ["rogue.txt"])
        self.assertIn("rogue.txt", " ".join(result["errors"]))
        record = state.read_run(self.root / "flow" / "runs" / result["run_id"])
        self.assertEqual(record["status"]["state"], "failed")
        self.assertEqual(record["status"]["deliverable"], "invalid")

    def test_process_failure_marks_failed_without_retry(self):
        """execute 进程失败:退出码 3 记为 failed/invalid,子进程只启动一次不重试。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        real_popen = codex.runner.subprocess.Popen
        launches = []

        def counting(argv, *args, **kwargs):
            # preflight 的只读 git 检查也走 Popen,只统计 codex 子进程
            if argv[0] == sys.executable:
                launches.append(list(argv))
            return real_popen(argv, *args, **kwargs)

        with environment(CODEX_HOME=str(self.home), FAKE_MODE="exit3"), mock.patch.object(
                codex.runner, "resolve_cli",
                return_value=[sys.executable, str(self.fake)]), mock.patch.object(
                codex.runner.subprocess, "Popen", side_effect=counting):
            result = codex.execute(task, flow_root=self.root / "flow", timeout=60, heartbeat=5)
        self.assertFalse(result["ok"])
        self.assertEqual(result["errors"], ["process exit 3"])
        self.assertEqual(len(launches), 1)
        record = state.read_run(self.root / "flow" / "runs" / result["run_id"])
        self.assertEqual(record["status"]["state"], "failed")
        self.assertEqual(record["status"]["process_exit"], 3)
        self.assertEqual(record["status"]["deliverable"], "invalid")

    def test_execute_without_commit_fails(self):
        """execute 未提交:替身退出 0 但无提交,commit 为空且 run 失败。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task, FAKE_MODE="plain")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["commit"])
        self.assertEqual(result["changed_files"], [])
        self.assertTrue(result["errors"])
        record = state.read_run(self.root / "flow" / "runs" / result["run_id"])
        self.assertEqual(record["status"]["state"], "failed")
        self.assertEqual(record["status"]["deliverable"], "invalid")

    def test_brief_layers_process_boundary_and_tests(self):
        """brief-reports U2:brief 三层判定分开,tests 标未核实,证据引用指向本次尝试。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task)
        self.assertTrue(result["ok"], result)
        brief = result["brief"]
        self.assertEqual(brief["process"], "ok")
        self.assertEqual(brief["boundary"], "ok")
        self.assertEqual(brief["tests"], "unverified")
        self.assertTrue(brief["unverified"])  # U2 评审 S2:防误推文案必须随 brief 在场
        self.assertIn("不能从 ok 推出", brief["unverified"][0])
        self.assertEqual(brief["file_count"], 1)
        self.assertEqual(brief["blockers"], [])
        self.assertEqual(brief["attempt"], 1)
        self.assertEqual(brief["run_id"], result["run_id"])
        self.assertEqual(brief["commit"], result["commit"])
        self.assertNotIn("changed_files", brief)
        self.assertTrue(brief["attempt_dir"].endswith("attempts\\1") or
                        Path(brief["attempt_dir"]).name == "1")

    def test_brief_boundary_violation_carries_blockers(self):
        """越界失败:process 与 boundary 分开,blockers 完整保留越界文件,不截断。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task, FAKE_COMMIT_FILE="rogue.txt")
        self.assertFalse(result["ok"])
        brief = result["brief"]
        self.assertEqual(brief["process"], "ok")
        self.assertEqual(brief["boundary"], result["errors"])
        self.assertIn("rogue.txt", " ".join(brief["blockers"]))
        self.assertEqual(brief["file_count"], 1)

    def test_brief_process_failure_marks_boundary_not_checked(self):
        """进程失败:process=exit 3、boundary=not-checked(终局不再核验),blockers 给原因。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task, FAKE_MODE="exit3")
        self.assertFalse(result["ok"])
        brief = result["brief"]
        self.assertEqual(brief["process"], "exit 3")
        self.assertEqual(brief["boundary"], "not-checked")
        self.assertEqual(brief["blockers"], ["process exit 3"])

    def test_brief_without_commit_keeps_zero_files(self):
        """无提交失败:commit 为空、文件数 0、blockers 说明无提交。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        result = self.run_execute(task, FAKE_MODE="plain")
        self.assertFalse(result["ok"])
        self.assertIsNone(result["brief"]["commit"])
        self.assertEqual(result["brief"]["file_count"], 0)
        self.assertTrue(result["brief"]["blockers"])

    def test_brief_keeps_count_only_for_long_boundary(self):
        """长边界清单:brief 只带文件数不回传清单,完整清单仍在本次尝试 result.json。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        extra = [f"src/extra{n}.py" for n in range(1, 9)]
        task = make_task(repo, base, "unit/u6-executor",
                         allow_files=["src/app.py", *extra])
        result = self.run_execute(task,
                                  FAKE_COMMIT_FILES=",".join(["src/app.py", *extra[:3]]))
        self.assertTrue(result["ok"], result)
        brief = result["brief"]
        self.assertEqual(brief["file_count"], 4)
        self.assertNotIn("extra1.py", json.dumps(brief))
        record = json.loads(
            (self.root / "flow" / "runs" / result["run_id"] / "attempts" / "1" / "result.json")
            .read_text(encoding="utf-8"))
        self.assertEqual(record["changed_files"], ["src/app.py", *extra[:3]])

    def test_preflight_failure_blocks_process(self):
        """execute 前置检查不过:ExecutorError 且不启动进程。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor",
                         worktree=str(self.root / "missing-wt"))
        with environment(CODEX_HOME=str(self.home)), mock.patch.object(
                codex.runner.subprocess, "Popen") as popen:
            with self.assertRaises(codex.ExecutorError) as ctx:
                codex.execute(task, flow_root=self.root / "flow")
        popen.assert_not_called()
        self.assertIn("preflight", str(ctx.exception))

    def test_recursion_marker_blocks_before_process(self):
        """递归保护:标记已设置时抛 ExecutorError 且不启动任何进程。"""
        with environment(**{codex.RECURSION_MARKER: "1"}), mock.patch.object(
                codex.runner.subprocess, "Popen") as popen:
            with self.assertRaises(codex.ExecutorError) as ctx:
                codex.execute({}, flow_root=self.root / "flow")
        popen.assert_not_called()
        self.assertIn(codex.RECURSION_MARKER, str(ctx.exception))


class RepairTests(ExecutorTestCase):
    def make_run(self, **overrides) -> Path:
        args = {
            "workflow_id": "flow-2026-12-24",
            "host": "zcode",
            "role": "executor",
            "unit_id": "U6",
            "repo": "C:/repo",
            "worktree": str(self.root / "wt"),
            "branch": "unit/u6-executor",
            "base_commit": "base123",
            "base_branch": "main",
            "requested": {"profile": "glm", "model": "glm-5.3-flash", "reasoning": "max"},
        }
        args.update(overrides)
        return state.create_run(self.root / "flow", **args)

    def matching_task(self) -> dict:
        return make_task(Path(self.root / "wt"), "base123", "unit/u6-executor")

    def test_repair_rejects_mismatched_run(self):
        """repair 错会话拒绝:unit/branch/worktree 与 task 不符时报 run mismatch。"""
        run_dir = self.make_run()
        task = self.matching_task()
        for field, value in (("unit_id", "U9"), ("branch", "unit/other"),
                             ("worktree", str(self.root / "elsewhere"))):
            with self.subTest(field=field):
                with self.assertRaises(codex.ExecutorError) as ctx:
                    codex.repair({**task, field: value}, run_dir)
                self.assertIn("run mismatch", str(ctx.exception))
        with self.assertRaises(codex.ExecutorError) as ctx:
            codex.repair(task, run_dir)
        self.assertIn("no session", str(ctx.exception))

    def test_recursion_marker_blocks_repair(self):
        """repair 递归保护:标记已设置时抛 ExecutorError 且不启动任何进程。"""
        run_dir = self.make_run()
        with environment(**{codex.RECURSION_MARKER: "1"}), mock.patch.object(
                codex.runner.subprocess, "Popen") as popen:
            with self.assertRaises(codex.ExecutorError) as ctx:
                codex.repair(self.matching_task(), run_dir)
        popen.assert_not_called()
        self.assertIn(codex.RECURSION_MARKER, str(ctx.exception))

    def test_repair_refuses_without_session(self):
        """repair 无会话:最近 attempt 无 session_id 时拒绝,不得新开会话顶替。"""
        run_dir = self.make_run()
        state.start_attempt(run_dir, {"task": {}, "delegation": "x"})
        state.finish_attempt(run_dir, state="finished", process_exit=0, deliverable="valid",
                             result_data={"session_id": None, "commit": "c0ffee"})
        with mock.patch.object(codex.runner.subprocess, "Popen") as popen:
            with self.assertRaises(codex.ExecutorError) as ctx:
                codex.repair(self.matching_task(), run_dir)
        popen.assert_not_called()
        self.assertIn("no session to resume", str(ctx.exception))
        record = state.read_run(run_dir)
        self.assertEqual(record["status"]["state"], "finished")
        self.assertEqual(record["status"]["attempt"], 1)

    def test_repair_brief_points_to_second_attempt_and_first_survives(self):
        """brief-reports U2:首轮失败+返修成功,两次证据独立可查,首轮 failed 结果不被覆盖。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        first = self.run_execute(task, FAKE_MODE="exit3", FAKE_THREAD_ID="sess-u6")
        self.assertFalse(first["ok"])
        run_dir = self.root / "flow" / "runs" / first["run_id"]
        with environment(CODEX_HOME=str(self.home), FAKE_THREAD_ID="sess-u6-r2"), \
                mock.patch.object(codex.runner, "resolve_cli",
                                  return_value=[sys.executable, str(self.fake)]):
            second = codex.repair(task, run_dir, timeout=60, heartbeat=5)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["brief"]["attempt"], 2)
        self.assertEqual(second["brief"]["process"], "ok")
        first_result = json.loads(
            (run_dir / "attempts" / "1" / "result.json").read_text(encoding="utf-8"))
        second_result = json.loads(
            (run_dir / "attempts" / "2" / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(first_result["state"], "failed")
        self.assertEqual(first_result["errors"], ["process exit 3"])
        self.assertEqual(second_result["state"], "finished")
        self.assertNotEqual(first_result["session_id"], second_result["session_id"])

    def test_repair_resumes_session_with_original_binding(self):
        """repair 端到端:resume 同一会话,三参数与首次一致,不受传入绑定与 task host 影响。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        argv1 = self.root / "argv-1.json"
        first = self.run_execute(task, FAKE_ARGV_OUT=str(argv1), FAKE_THREAD_ID="sess-u6")
        self.assertTrue(first["ok"], first)
        rogue = {"executor": {host: {**BINDING, "profile": "rogue-profile",
                                     "model": "rogue-model", "reasoning": "low"}
                              for host in ("zcode", "claude-code", "codex")}}
        argv2 = self.root / "argv-2.json"
        run_dir = self.root / "flow" / "runs" / first["run_id"]
        with environment(CODEX_HOME=str(self.home), FAKE_ARGV_OUT=str(argv2),
                         FAKE_THREAD_ID="sess-u6-r2"), mock.patch.object(
                codex.runner, "resolve_cli",
                return_value=[sys.executable, str(self.fake)]):
            second = codex.repair({**task, "host": "claude-code"}, run_dir,
                                  bindings=rogue, timeout=60, heartbeat=5)
        self.assertTrue(second["ok"], second)
        self.assertEqual(second["run_id"], first["run_id"])
        self.assertEqual(second["session_id"], "sess-u6-r2")
        self.assertEqual(second["changed_files"], ["src/app.py"])
        self.assertEqual(second["commit"], git(repo, "rev-parse", "HEAD"))
        args1 = json.loads(argv1.read_text(encoding="utf-8"))
        args2 = json.loads(argv2.read_text(encoding="utf-8"))
        self.assertEqual(args2[:2], ["exec", "-p"])
        self.assertEqual(args2[args2.index("resume") + 1], "sess-u6")
        self.assertEqual(args2[-1], "-")
        self.assertEqual([args2[args2.index(f) + 1] for f in ("-p", "-m", "--effort")],
                         [args1[args1.index(f) + 1] for f in ("-p", "-m", "--effort")])
        self.assertNotIn("rogue", " ".join(args2))
        record = state.read_run(run_dir)
        self.assertEqual(record["status"]["attempt"], 2)
        self.assertEqual(record["status"]["state"], "finished")
        self.assertEqual(record["attempts"][-1]["n"], 2)

    def test_repair_delegation_records_derived_target_and_evidence(self):
        """repair 委派:返修对象由脚本从 run 记录推导(单元/尝试/被检提交),五项证据逐项渲染。"""
        repo, base = make_repo(self.root, branch="unit/u6-executor")
        task = make_task(repo, base, "unit/u6-executor")
        first = self.run_execute(task, FAKE_THREAD_ID="sess-u6")
        self.assertTrue(first["ok"], first)
        repair_task = {**task, "repair_context": {
            "failure": "门禁红:测试 x 失败",
            "repro": "python -m unittest tests.test_x",
            "evidence": "尝试 1 stderr.log",
            "keep": "不改变公开接口",
            "reverify": "先跑 x,再跑全部判分命令",
        }}
        run_dir = self.root / "flow" / "runs" / first["run_id"]
        with environment(CODEX_HOME=str(self.home)), mock.patch.object(
                codex.runner, "resolve_cli",
                return_value=[sys.executable, str(self.fake)]):
            second = codex.repair(repair_task, run_dir, timeout=60, heartbeat=5)
        self.assertTrue(second["ok"], second)
        delegation = json.loads(
            (run_dir / "attempts" / "2" / "task.json").read_text(encoding="utf-8"))["delegation"]
        self.assertIn(f"返修对象:单元 U6、尝试 1、被检提交 {first['commit']}", delegation)
        self.assertIn(codex.REPAIR_NOTES, delegation)
        self.assertIn("| 失败行为 | 门禁红:测试 x 失败 |", delegation)
        self.assertIn("| 复验 | 先跑 x,再跑全部判分命令 |", delegation)
        self.assertNotIn("## 执行说明", delegation)  # 返修不重附首跑执行说明

    def test_repair_rejects_malformed_repair_context(self):
        """repair 证据拒绝:repair_context 带未知键或缺项时报错,新尝试不建立、进程不启动。"""
        run_dir = self.make_run()
        state.start_attempt(run_dir, {"task": {}, "delegation": "x"})
        state.finish_attempt(run_dir, state="finished", process_exit=0, deliverable="valid",
                             result_data={"session_id": "sess-1", "commit": "c0ffee"})
        bad = {**self.matching_task(),
               "repair_context": {"failure": "gate red", "extra": "x"}}
        with mock.patch.object(codex.runner.subprocess, "Popen") as popen:
            with self.assertRaises(codex.ExecutorError) as ctx:
                codex.repair(bad, run_dir)
        popen.assert_not_called()
        message = str(ctx.exception)
        self.assertIn("repair_context rejected", message)
        self.assertIn("unknown fields", message)
        self.assertIn("missing fields", message)
        record = state.read_run(run_dir)
        self.assertEqual(record["status"]["attempt"], 1)


if __name__ == "__main__":
    unittest.main()

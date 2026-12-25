"""U5:Claude Code Planner 调用器——命令拼装、委派组装、单元图校验与端到端编排(全程替身,不依赖真实 claude)。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import claude, state  # noqa: E402

# 全角冒号显式构造,防止源码转写退化成半角(0x3A)造成假阴性(沿用 U4 的坑位防御)
FULLWIDTH_COLON = chr(0xFF1A)

FIELD_LABELS = ("目标", "文件边界", "依赖", "验收与判分命令", "风险档")


def environment(**values):
    # 替换整个 environ 映射,保留原有变量(test_codex_exec 同款)
    return mock.patch.object(claude.os, "environ", {**claude.os.environ, **values})


def unit_section(uid: str = "U1", title: str = "示例单元", *, omit: str | None = None,
                 files: str = "runtime/a.py", deps: str = "无", risk: str = "普通") -> str:
    """按委派头模板构造一个合格单元节;omit 指定删除的字段行。"""
    lines = (
        (f"## {uid}: {title}", ""),  # 标题行哨兵,不参与 omit 过滤
        ("- 目标:一句话说清交付物", "目标"),
        (f"- 文件边界:{files}", "文件边界"),
        (f"- 依赖:{deps}", "依赖"),
        ("- 验收与判分命令:python -m unittest discover -s plugins/rulertu-flow/tests", "验收与判分命令"),
        (f"- 风险档:{risk}", "风险档"),
    )
    return "\n".join(text for text, label in lines if label != omit)


VALID_MAP = "\n\n".join([
    unit_section("U1", "绑定加载", files="runtime/contracts.py"),
    unit_section("U2", "运行器接入", files="runtime/claude.py、tests/test_planner.py",
                 deps="U1", risk="高危:改动跨模块公共契约"),
])

# 回读型替身 CLI:校验 stdin 委派确实含关键标记(契约固定短语/方案正文/取舍正文),
# 缺失即非零退出并在 stderr 说明——"委派经 stdin 传递"由测试套件直接钉住
RESULT_STUB = (
    "import json, sys\n"
    "stdin_text = sys.stdin.buffer.read().decode('utf-8', 'replace')\n"
    "markers = ('单元图撰写者', '定稿方案正文', '取舍甲、取舍乙')\n"
    "missing = [marker for marker in markers if marker not in stdin_text]\n"
    "if missing:\n"
    "    print('delegation markers missing on stdin: ' + ', '.join(missing), file=sys.stderr)\n"
    "    sys.exit(9)\n"
    "text = open(sys.argv[1], encoding='utf-8').read()\n"
    "sys.stdout.buffer.write(json.dumps({'result': text, 'session_id': 'sess-planner-1'}).encode('ascii'))\n"
)


class CommandTests(unittest.TestCase):
    def test_build_command_assembles_full_noninteractive_argv(self):
        """argv 断言:-p、--model、--tools 只读三件套与 --output-format json 全部就位。"""
        self.assertEqual(
            claude.build_command(["claude"], model="opus"),
            ["claude", "-p", "--model", "opus", "--tools", "Read,Glob,Grep", "--output-format", "json"],
        )
        wrapped = claude.build_command(["node", "claude.js"], model="opus")
        self.assertEqual(wrapped[:3], ["node", "claude.js", "-p"])
        self.assertIn("--tools", wrapped)
        self.assertIn("--output-format", wrapped)


class DelegationTests(unittest.TestCase):
    CONTRACT = "## Planner 契约全文\n拆解约束正文。"

    def test_delegation_contains_contract_fulltext_and_return_mode(self):
        """委派 = 契约全文 + 分隔线 + 委派头,产出模式明确要求返回正文不写文件。"""
        delegation = claude.build_delegation(self.CONTRACT, "方案正文", "取舍正文")
        self.assertTrue(delegation.startswith(self.CONTRACT))
        self.assertIn("\n\n---\n\n", delegation)
        self.assertIn("- 产出模式:返回正文(把完整单元图正文作为回报主体,不写文件)。", delegation)

    def test_delegation_contains_five_field_template_and_payloads(self):
        """委派头含五项格式模板逐字文案,方案与取舍原文分别挂在自己的标签下。"""
        delegation = claude.build_delegation(self.CONTRACT, "定稿方案正文", "已裁决取舍正文")
        self.assertIn("- 任务:把下方定稿方案拆成单元图。", delegation)
        self.assertIn("## <单元编号>: <标题>", delegation)
        self.assertIn("- 目标:<一句话>", delegation)
        self.assertIn("- 文件边界:<逗号或顿号分隔的路径清单>", delegation)
        self.assertIn("- 依赖:<逗号或顿号分隔的单元编号,无依赖写 无>", delegation)
        self.assertIn("- 验收与判分命令:<每条验收附一条命令,以退出码为结论>", delegation)
        self.assertIn("- 风险档:<普通|高危>,高危附触发判据", delegation)
        self.assertIn("- 已裁决取舍:\n  已裁决取舍正文", delegation)
        self.assertIn("- 定稿方案:\n  定稿方案正文", delegation)


class ParseResultTests(unittest.TestCase):
    def test_valid_json_extracts_result_session_and_raw(self):
        """合法 JSON 对象提取 result/session_id,原对象整体进 raw。"""
        raw = json.dumps({"result": "单元图正文", "session_id": "sess-1", "cost": 3}, ensure_ascii=False)
        parsed = claude.parse_result(raw)
        self.assertEqual(parsed["result"], "单元图正文")
        self.assertEqual(parsed["session_id"], "sess-1")
        self.assertEqual(parsed["raw"]["cost"], 3)
        self.assertIsNone(parsed["model_observed"])

    def test_message_stream_array_extracts_final_result_entry(self):
        """真实 claude CLI 格式(stdout 为消息流数组)取最后一个 result 元素(ZCode 实测发现 3)。"""
        stream = [
            {"type": "system", "subtype": "heartbeat", "estimated_tokens": 1},
            {"type": "assistant", "message": {"content": [{"type": "text", "text": "拆解中"}]}},
            {"type": "result", "subtype": "success", "is_error": False,
             "result": "单元图正文", "session_id": "sess-real",
             "modelUsage": {"glm-5.4[1M]": {"costUSD": 0.86, "canonicalModel": "glm-5.4[1m]"}}},
        ]
        parsed = claude.parse_result(json.dumps(stream, ensure_ascii=False))
        self.assertEqual(parsed["result"], "单元图正文")
        self.assertEqual(parsed["session_id"], "sess-real")
        self.assertEqual(parsed["model_observed"], "glm-5.4[1M]")

    def test_model_observed_prefers_costliest_model_when_multiple(self):
        """多模型混合用量取成本最大者为实际模型。"""
        stream = [{"type": "result", "result": "正文", "session_id": "s",
                   "modelUsage": {"opus": {"costUSD": 0.1}, "glm-5.4": {"costUSD": 0.9}}}]
        self.assertEqual(claude.parse_result(json.dumps(stream))["model_observed"], "glm-5.4")

    def test_stream_without_result_entry_raises(self):
        """消息流数组无 result 元素 → PlannerError。"""
        stream = [{"type": "system", "subtype": "heartbeat"}]
        with self.assertRaises(claude.PlannerError):
            claude.parse_result(json.dumps(stream))

    def test_model_matches_normalizes_provider_and_context_suffix(self):
        """模型归一比较:provider 前缀、[1M] 上下文后缀与大小写不影响判定。"""
        for observed, expected, matched in (
                ("glm-5.4[1M]", "glm-5.4", True),
                ("account:bigmodel/GLM-5.4", "glm-5.4", True),
                ("GLM-5.4", "glm-5.4", True),
                ("glm-5.3-flash", "glm-5.4", False),
                ("opus", "opus", True)):
            with self.subTest(observed=observed):
                self.assertEqual(claude._model_matches(observed, expected), matched)

    def test_missing_session_id_normalizes_to_none(self):
        """缺 session_id 归一为 None。"""
        self.assertIsNone(claude.parse_result(json.dumps({"result": "x"}))["session_id"])

    def test_missing_or_non_string_result_field_raises(self):
        """缺 result 字段或 result 非字符串 → PlannerError。"""
        for payload in (json.dumps({"session_id": "s"}), json.dumps({"result": 42})):
            with self.subTest(payload=payload), self.assertRaises(claude.PlannerError):
                claude.parse_result(payload)

    def test_bad_json_and_non_object_raise(self):
        """坏 JSON、标量、空串都归一为 PlannerError,不抛原始异常。"""
        for payload in ("{not json", "42", ""):
            with self.subTest(payload=payload), self.assertRaises(claude.PlannerError):
                claude.parse_result(payload)


class ValidateUnitMapTests(unittest.TestCase):
    def assert_invalid(self, text: str, fragment: str) -> dict:
        result = claude.validate_unit_map(text)
        self.assertFalse(result["valid"])
        self.assertIn(fragment, "\n".join(result["errors"]))
        return result

    def test_valid_map_parses_all_units_and_fields(self):
        """正例:两单元五项齐全,依赖、文件清单、风险档(高危带判据)全部解析到位。"""
        result = claude.validate_unit_map(VALID_MAP)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["errors"], [])
        self.assertEqual([unit["id"] for unit in result["units"]], ["U1", "U2"])
        first, second = result["units"]
        self.assertEqual(first["title"], "绑定加载")
        self.assertEqual(first["goal"], "一句话说清交付物")
        self.assertEqual(first["files"], ["runtime/contracts.py"])
        self.assertEqual(first["deps"], [])
        self.assertEqual(first["acceptance"], "python -m unittest discover -s plugins/rulertu-flow/tests")
        self.assertEqual(first["risk"], "普通")
        self.assertEqual(second["deps"], ["U1"])
        self.assertEqual(second["files"], ["runtime/claude.py", "tests/test_planner.py"])
        self.assertEqual(second["risk"], "高危:改动跨模块公共契约")

    def test_fullwidth_colons_in_headings_and_fields_are_accepted(self):
        """全角冒号标题与字段行必须兼容(委派头模板本身用全角冒号)。"""
        colon = FULLWIDTH_COLON
        text = (
            f"## U1{colon} 全角标题\n"
            f"- 目标{colon}全角字段目标\n"
            f"- 文件边界{colon}runtime/a.py\n"
            f"- 依赖{colon}无\n"
            f"- 验收与判分命令{colon}python -c ''\n"
            f"- 风险档{colon}普通\n"
        )
        result = claude.validate_unit_map(text)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["units"][0]["goal"], "全角字段目标")

    def test_bare_labels_without_list_dash_are_accepted(self):
        """无破折号的顶格字段行同样解析(顶格即字段行)。"""
        text = (
            "## U1: 裸标签单元\n"
            "目标:无破折号目标\n"
            "文件边界:runtime/b.py\n"
            "依赖:无\n"
            "验收与判分命令:python -c ''\n"
            "风险档:普通\n"
        )
        result = claude.validate_unit_map(text)
        self.assertTrue(result["valid"], result["errors"])

    def test_missing_each_of_five_fields_is_rejected(self):
        """缺五项字段行任一项都判无效并指名缺失字段。"""
        for label in FIELD_LABELS:
            with self.subTest(label=label):
                self.assert_invalid(unit_section(omit=label), f"missing field {label}")

    def test_empty_field_value_is_rejected(self):
        """字段行存在但值为空同样判无效。"""
        self.assert_invalid(
            "## U1: 空值\n- 目标:\n- 文件边界:runtime/a.py\n- 依赖:无\n"
            "- 验收与判分命令:cmd\n- 风险档:普通\n",
            "empty field 目标",
        )

    def test_invalid_risk_level_is_rejected(self):
        """风险档不在 {普通, 高危} 判无效。"""
        self.assert_invalid(unit_section(risk="中危"), "invalid risk level")

    def test_duplicate_unit_id_is_rejected(self):
        """重复编号判无效。"""
        text = unit_section("U1", files="runtime/a.py") + "\n\n" + unit_section("U1", files="runtime/b.py")
        self.assert_invalid(text, "duplicate unit id: U1")

    def test_unknown_dependency_is_rejected(self):
        """依赖引用未定义编号判无效。"""
        self.assert_invalid(unit_section(deps="U9"), "unknown unit: U9")

    def test_two_unit_cycle_is_rejected(self):
        """两单元互相依赖(U1→U2→U1)经 DFS 判环。"""
        text = "\n\n".join([
            unit_section("U1", files="runtime/a.py", deps="U2"),
            unit_section("U2", files="runtime/b.py", deps="U1"),
        ])
        self.assert_invalid(text, "cycle detected")

    def test_self_dependency_cycle_is_rejected(self):
        """自依赖也算环。"""
        self.assert_invalid(unit_section(deps="U1"), "cycle detected")

    def test_file_conflict_between_units_is_rejected(self):
        """同一文件归属两个单元判无效。"""
        text = "\n\n".join([
            unit_section("U1", files="runtime/shared.py"),
            unit_section("U2", files="runtime/shared.py"),
        ])
        self.assert_invalid(text, "file claimed by multiple units: runtime/shared.py")

    def test_empty_text_reports_no_unit_section(self):
        """空文本无单元节,errors 给出明确原因且 units 为空。"""
        result = claude.validate_unit_map("")
        self.assertFalse(result["valid"])
        self.assertEqual(result["units"], [])
        self.assertIn("no unit section", "\n".join(result["errors"]))


class RunPlannerTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.flow_root = self.root / "流 水 .flow"  # 中文与空格路径
        self.flow_root.mkdir()
        self.repo = self.root / "中文 仓库"
        self.repo.mkdir()

    def task(self, **overrides) -> dict:
        values = {"host": "zcode", "plan_text": "定稿方案正文", "decisions": "取舍甲、取舍乙",
                  "repo": str(self.repo), "workflow_id": "flow-2026-12-24"}
        values.update(overrides)
        return values

    def stub_result(self, text: str) -> list[str]:
        result_file = self.root / "result.txt"
        result_file.write_text(text, encoding="utf-8")
        return [sys.executable, "-c", RESULT_STUB, str(result_file)]

    def launch(self, prefix: list[str], task: dict) -> dict:
        with mock.patch.object(claude.runner, "resolve_cli", return_value=prefix):
            return claude.run_planner(task, flow_root=self.flow_root, timeout=60, heartbeat=1)

    def test_successful_dispatch_returns_candidate_map_and_finishes_run(self):
        """替身端到端:返回候选正文与单元清单,run 终态 finished,attempt 产物齐全,不落盘 unit-map。"""
        result = self.launch(self.stub_result(VALID_MAP), self.task())
        self.assertTrue(result["ok"], result["errors"])
        self.assertTrue(result["valid"])
        self.assertEqual(result["errors"], [])
        self.assertEqual(result["session_id"], "sess-planner-1")
        self.assertEqual(result["unit_map"], VALID_MAP)
        self.assertEqual([unit["id"] for unit in result["units"]], ["U1", "U2"])
        # 旧格式替身无 modelUsage:模型未观测,不宣称匹配(ZCode 实测发现 3)
        self.assertIsNone(result["model_observed"])
        self.assertIsNone(result["model_match"])

        run_dir = self.flow_root / "runs" / result["run_id"]
        status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["state"], "finished")
        self.assertEqual(status["deliverable"], "valid")
        self.assertEqual(status["process_exit"], 0)
        snapshot = state.read_run(run_dir)
        manifest = snapshot["manifest"]
        self.assertEqual(manifest["role"], "planner")
        self.assertEqual(manifest["unit_id"], "unit-map")
        self.assertEqual(manifest["host"], "zcode")
        self.assertEqual(manifest["repo"], str(self.repo))
        self.assertEqual(manifest["worktree"], str(self.repo))
        self.assertEqual(manifest["branch"], "main")
        self.assertEqual(manifest["base_commit"], "HEAD")
        self.assertEqual(manifest["base_branch"], "main")
        self.assertEqual(manifest["requested"], {"profile": None, "model": "opus", "reasoning": None})

        attempt = run_dir / "attempts" / "1"
        self.assertTrue((attempt / "events.jsonl").is_file())
        self.assertTrue((attempt / "stderr.log").is_file())
        self.assertIn("sess-planner-1", (attempt / "events.jsonl").read_text(encoding="utf-8"))
        delegation = json.loads((attempt / "task.json").read_text(encoding="utf-8"))["delegation"]
        self.assertIn("单元图撰写者", delegation)  # 真实 planner 契约全文已注入
        self.assertIn("定稿方案正文", delegation)
        self.assertIn("取舍甲、取舍乙", delegation)
        result_record = json.loads((attempt / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(result_record["state"], "finished")
        self.assertEqual(result_record["deliverable"], "valid")
        self.assertEqual([unit["id"] for unit in result_record["units"]], ["U1", "U2"])
        # 任何路径都不得落盘 unit-map.md,主控复核后自行写入
        self.assertFalse((self.flow_root / "unit-map.md").exists())
        self.assertFalse(list(self.repo.rglob("unit-map.md")))

    def test_real_stream_format_checks_model_against_binding(self):
        """真实消息流格式替身:modelUsage 与绑定不符 → model_match=False,ok 仍 True(产物可校验)。"""
        stream_stub = (
            "import json, sys\n"
            "stream = [\n"
            "    {'type': 'system', 'subtype': 'heartbeat'},\n"
            "    {'type': 'result', 'subtype': 'success',\n"
            "     'result': open(sys.argv[1], encoding='utf-8').read(),\n"
            "     'session_id': 'sess-real-model',\n"
            "     'modelUsage': {'glm-5.4[1M]': {'costUSD': 0.9}}},\n"
            "]\n"
            "sys.stdout.write(json.dumps(stream, ensure_ascii=False))\n"
        )
        result_file = self.root / "stream-result.txt"
        result_file.write_text(VALID_MAP, encoding="utf-8")
        result = self.launch([sys.executable, "-c", stream_stub, str(result_file)], self.task())
        self.assertTrue(result["ok"], result["errors"])
        self.assertTrue(result["valid"])
        self.assertEqual(result["model_observed"], "glm-5.4[1M]")
        self.assertFalse(result["model_match"])  # 绑定 opus vs 实际 glm-5.4,如实标记不阻断

    def test_valid_candidate_persisted_to_attempt_dir(self):
        """brief-reports U2:候选图仅在成功校验后原子写入尝试目录,精简字段给单元数与路径。

        落盘调用点经 mock 钉住必须走 state.atomic_write(U2 评审 S1)。
        """
        with mock.patch.object(claude.state, "atomic_write",
                               wraps=claude.state.atomic_write) as write:
            result = self.launch(self.stub_result(VALID_MAP), self.task())
        self.assertTrue(result["ok"], result["errors"])
        attempt = self.flow_root / "runs" / result["run_id"] / "attempts" / "1"
        candidate = attempt / "unit-map-candidate.md"
        self.assertTrue(candidate.is_file())
        self.assertEqual(candidate.read_text(encoding="utf-8"), VALID_MAP)
        self.assertTrue(any(call.args[0] == candidate for call in write.call_args_list))
        self.assertEqual(result["unit_count"], 2)
        self.assertEqual(result["candidate_path"], str(candidate))
        record = json.loads((attempt / "result.json").read_text(encoding="utf-8"))
        self.assertEqual(record["candidate_path"], str(candidate))

    def test_large_map_persisted_intact(self):
        """大单元图(30 单元)完整落盘,unit_count 与正文一致,不截断。"""
        big_map = "\n\n".join(
            unit_section(f"U{n}", f"批量单元{n}", files=f"runtime/m{n}.py")
            for n in range(1, 31))
        result = self.launch(self.stub_result(big_map), self.task())
        self.assertTrue(result["ok"], result["errors"])
        self.assertEqual(result["unit_count"], 30)
        self.assertEqual(Path(result["candidate_path"]).read_text(encoding="utf-8"), big_map)

    def test_invalid_candidate_is_never_persisted(self):
        """无效候选不落盘、不返回候选路径(run 目录内无候选残留)。"""
        result = self.launch(self.stub_result("这不是单元图"), self.task())
        self.assertFalse(result["ok"])
        self.assertNotIn("unit_count", result)
        self.assertNotIn("candidate_path", result)
        run_dir = self.flow_root / "runs" / result["run_id"]
        self.assertEqual(list(run_dir.rglob("unit-map-candidate.md")), [])

    def test_invalid_result_fails_without_candidate_map(self):
        """替身回非单元图:ok=False、deliverable=invalid、返回体无 unit_map 键。"""
        result = self.launch(self.stub_result("这不是单元图"), self.task())
        self.assertFalse(result["ok"])
        self.assertFalse(result["valid"])
        self.assertNotIn("unit_map", result)
        self.assertNotIn("session_id", result)
        self.assertTrue(result["errors"])
        run_dir = self.flow_root / "runs" / result["run_id"]
        status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["deliverable"], "invalid")
        self.assertFalse((run_dir / "unit-map.md").exists())

    def test_process_failure_is_failed_once_without_retry(self):
        """替身退出码 3:state=failed、process_exit=3、只调用一次无重试。"""
        stub = "import sys\nsys.stdin.buffer.read()\nsys.exit(3)\n"
        result = self.launch([sys.executable, "-c", stub], self.task())
        self.assertFalse(result["ok"])
        self.assertFalse(result["valid"])
        self.assertNotIn("unit_map", result)
        self.assertTrue(any("exited with code 3" in error for error in result["errors"]))
        run_dir = self.flow_root / "runs" / result["run_id"]
        status = json.loads((run_dir / "status.json").read_text(encoding="utf-8"))
        self.assertEqual(status["state"], "failed")
        self.assertEqual(status["deliverable"], "invalid")
        self.assertEqual(status["process_exit"], 3)
        self.assertEqual(status["attempt"], 1)
        snapshot = state.read_run(run_dir)
        self.assertEqual(len(snapshot["attempts"]), 1)
        self.assertTrue(snapshot["attempts"][0]["has_events"])

    def test_nested_dispatch_is_refused_before_any_launch(self):
        """环境已含递归标记:直接 PlannerError,不建 run、不启动进程。"""
        with environment(**{claude.RECURSION_MARKER: "1"}), \
                mock.patch.object(claude.runner, "run_events") as launch:
            with self.assertRaises(claude.PlannerError) as ctx:
                claude.run_planner(self.task(), flow_root=self.flow_root)
        launch.assert_not_called()
        self.assertIn("nested dispatch refused", str(ctx.exception))
        self.assertFalse((self.flow_root / "runs").exists())

    def test_invalid_timeout_env_refuses_before_any_record(self):
        """RULERTU_PLANNER_TIMEOUT 非法:抛 RunError 且 flow_root 下无 runs 目录残留。"""
        with environment(RULERTU_PLANNER_TIMEOUT="nope"), \
                mock.patch.object(claude.runner, "resolve_cli") as resolve:
            with self.assertRaises(claude.runner.RunError) as ctx:
                claude.run_planner(self.task(), flow_root=self.flow_root)
        resolve.assert_not_called()
        self.assertIn("RULERTU_PLANNER_TIMEOUT", str(ctx.exception))
        self.assertFalse((self.flow_root / "runs").exists())


if __name__ == "__main__":
    unittest.main()

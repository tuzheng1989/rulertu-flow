import importlib.util
import json
import shutil
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


def _load_collect():
    spec = importlib.util.spec_from_file_location("collect", SCRIPTS / "collect.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _utc(minutes_ago):
    return (datetime.now(timezone.utc) - timedelta(minutes=minutes_ago)
            ).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class CodexCollectTests(unittest.TestCase):
    def setUp(self):
        self.collect = _load_collect()
        self.root = Path(__file__).resolve().parent / ("scratch_" + uuid.uuid4().hex)
        self.sessions = self.root / "sessions"
        self.sessions.mkdir(parents=True)
        self._orig = {k: getattr(self.collect, k) for k in
                      ("CODEX_PROJECTS", "CODEX_SESSION_INDEX", "CODEX_HISTORY")}
        self.collect.CODEX_PROJECTS = self.sessions
        self.collect.CODEX_SESSION_INDEX = self.root / "session_index.jsonl"
        self.collect.CODEX_HISTORY = self.root / "history.jsonl"

    def tearDown(self):
        for k, v in self._orig.items():
            setattr(self.collect, k, v)
        shutil.rmtree(self.root)

    def write_rollout(self, sid, records, day="2026/11/26", source="vscode",
                      cwd="D:\\runspace\\kyros-sage"):
        meta = {"timestamp": _utc(60), "ordinal": 0, "type": "session_meta",
                "payload": {"id": sid, "session_id": sid, "cwd": cwd, "source": source}}
        folder = self.sessions / day
        folder.mkdir(parents=True, exist_ok=True)
        (folder / f"rollout-2026-11-26T10-00-00-{sid}.jsonl").write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in [meta] + records) + "\n",
            encoding="utf-8")

    def user_msg(self, minutes_ago, text, kinds=("user.text",)):
        passthrough = {"content_item_kinds": list(kinds)} if kinds is not None else {}
        return {
            "timestamp": _utc(minutes_ago),
            "ordinal": 1,
            "type": "response_item",
            "payload": {"type": "message", "id": "msg_x", "role": "user",
                        "content": [{"type": "input_text", "text": text}],
                        "internal_chat_message_metadata_passthrough": passthrough},
        }

    def agent_msg(self, minutes_ago, text):
        return {"timestamp": _utc(minutes_ago), "ordinal": 2, "type": "event_msg",
                "payload": {"type": "agent_message", "message": text}}

    def test_collects_user_inputs_from_rollout_only_sessions(self):
        sid = "01a21568-69d1-7ab1-8c61-f88c6296a843"
        self.write_rollout(sid, [
            self.user_msg(40, "# AGENTS.md instructions for D:\\runspace\\kyros-sage\n<INSTRUCTIONS>",
                          kinds=("agents_md.instructions", "environments.environment_context")),
            self.user_msg(40, "<environment_context>\n<current_date>2026-11-26",
                          kinds=("environments.environment_context",)),
            self.user_msg(40, "<skill>\n<name>deep-research</name>",
                          kinds=("skills.selected_skill_instructions",)),
            self.user_msg(30, "我想给前端的态势展示加一个图层开关，先调研现有实现"),
            self.agent_msg(25, "我先读一遍前端代码。"),
            self.user_msg(20, "继续"),                               # trivial 输入
            self.user_msg(15, '<image name=[Image #1] path="C:\\Users\\EDY\\a.png">',
                          kinds=("user.text", "user.image", "user.text")),  # 带图的真实输入
            self.user_msg(10, '<claudian_recovery_history length="179">\nUser: 之前的内容'),
        ])
        start, end = self.collect.days_range(1)
        result, full_sids, skipped_zst = self.collect.collect_codex(start, end)
        self.assertEqual(list(result), [sid[:8]])
        group = result[sid[:8]]
        self.assertEqual([i["content"] for i in group["items"]],
                         ["我想给前端的态势展示加一个图层开关，先调研现有实现",
                          '<image name=[Image #1] path="C:\\Users\\EDY\\a.png">'])
        self.assertEqual(group["cwd"], "D:\\runspace\\kyros-sage")
        self.assertEqual(full_sids, {sid})
        self.assertEqual(skipped_zst, 0)

    def test_skips_subagent_thread_files_and_filters_window(self):
        parent = "01a20c69-3078-74f2-8588-5d8e336d0e62"
        child = "01a20c6a-aaaa-4bbb-8ccc-000000000001"
        self.write_rollout(parent, [self.user_msg(30, "父会话的真实请求：做一次竞品调研")])
        self.write_rollout(child, [self.user_msg(30, "父会话的真实请求：做一次竞品调研")],
                           source={"subagent": {"thread_spawn": {"parent_thread_id": parent}}})
        late = "01a20c6b-bbbb-4ccc-8ddd-000000000002"
        self.write_rollout(late, [self.user_msg(30, "窗口内的一条输入"),
                                  self.user_msg(5 * 24 * 60, "窗口外的旧输入")])
        start, end = self.collect.days_range(1)
        result, full_sids, _ = self.collect.collect_codex(start, end)
        self.assertEqual(sorted(result), sorted([parent[:8], late[:8]]))
        self.assertEqual([i["content"] for i in result[late[:8]]["items"]], ["窗口内的一条输入"])
        self.assertEqual(full_sids, {parent, late})

    def test_history_jsonl_fills_sessions_missing_from_rollout(self):
        plain = "01a21129-d3f6-7910-b7bf-de3224c48688"
        self.write_rollout(plain, [self.user_msg(30, "rollout 里已有的会话输入")])
        compressed = "01a1f7b7-6903-7ae0-83e7-30ca17265ace"
        now = datetime.now(timezone.utc).timestamp()
        rows = [
            {"session_id": plain, "ts": now - 600, "text": "rollout 已采集，history 不应重复"},
            {"session_id": compressed, "ts": now - 1200, "text": "已压缩的命令行会话：补采第一条"},
            {"session_id": compressed, "ts": now - 1300, "text": "补采的第二条输入"},
            {"session_id": compressed, "ts": now - 1400, "text": "继续"},
            {"session_id": compressed, "ts": now - 9 * 24 * 3600, "text": "窗口外的旧输入"},
        ]
        self.collect.CODEX_HISTORY.write_text(
            "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")
        self.collect.CODEX_SESSION_INDEX.write_text(
            json.dumps({"id": compressed, "thread_name": "旧名"}, ensure_ascii=False) + "\n"
            + json.dumps({"id": compressed, "thread_name": "写年度总结"}, ensure_ascii=False) + "\n",
            encoding="utf-8")
        start, end = self.collect.days_range(1)
        result, full_sids, _ = self.collect.collect_codex(start, end)
        self.assertEqual([i["content"] for i in result[plain[:8]]["items"]],
                         ["rollout 里已有的会话输入"])
        filled = result[compressed[:8]]
        self.assertEqual([i["content"] for i in filled["items"]],
                         ["已压缩的命令行会话：补采第一条", "补采的第二条输入"])
        self.assertEqual(filled["title"], "写年度总结")   # 重命名追加的行取最后一条
        self.assertNotIn("cwd", filled)
        self.assertEqual(full_sids, {plain, compressed})

    def test_counts_compressed_rollouts_in_window(self):
        today = self.sessions / datetime.now().strftime("%Y/%m/%d")
        today.mkdir(parents=True)
        (today / "rollout-2026-11-26T10-00-00-01a21568-69d1-7ab1-8c61-f88c6296a843.jsonl.zst").write_bytes(
            b"\x28\xb5\x2f\xfd\x00\x00")
        old = self.sessions / "2026/01/01"
        old.mkdir(parents=True)
        (old / "rollout-2026-01-01T10-00-00-01a21568-69d1-7ab1-8c61-f88c6296a843.jsonl.zst").write_bytes(
            b"\x28\xb5\x2f\xfd\x00\x00")
        start, end = self.collect.days_range(1)
        self.assertEqual(self.collect.collect_codex(start, end), ({}, set(), 1))

    def test_count_totals_counts_items_not_dict_keys(self):
        codex = {"01a21568": {"items": [{"content": "a"}, {"content": "b"}], "cwd": "x", "title": "t"}}
        zcode = {"rulertu-flow": {"items": [{"content": "c"}], "session_summaries": {"aaa": {}}}}
        git = {"evochat": [{"hash": "1"}, {"hash": "2"}]}
        self.assertEqual(self.collect.count_totals({}, codex, zcode, git), {
            "total_claude_sessions": 0,
            "total_codex_sessions": 2,
            "total_zcode_sessions": 1,
            "total_git_commits": 2,
        })

    def test_summarize_attaches_summary_to_rollout_session(self):
        sid = "01a21568-69d1-7ab1-8c61-f88c6296a843"
        outcome = "调研完成，三个候选方案的对比表已写入文档，建议采用方案二。"
        self.write_rollout(sid, [self.user_msg(30, "调研图层开关的实现方案"),
                                 self.agent_msg(20, "先看现有代码。"),
                                 self.agent_msg(10, outcome)])
        start, end = self.collect.days_range(1)
        codex, full_sids, _ = self.collect.collect_codex(start, end)
        self.collect.attach_deep_summaries({}, {}, codex, full_sids)
        self.assertIn("方案二", codex[sid[:8]]["summary"]["outcome"])


if __name__ == "__main__":
    unittest.main()

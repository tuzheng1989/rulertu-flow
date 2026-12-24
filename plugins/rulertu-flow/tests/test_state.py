"""U3: run/attempt records with atomic writes, exclusive locking, state machine and recovery checklist."""
from __future__ import annotations

import json
import os
import re
import sys
import tempfile
import threading
import unittest
from datetime import datetime
from pathlib import Path

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

from runtime import state  # noqa: E402

MANIFEST_ARGS = {
    "workflow_id": "flow-2026-12-24",
    "host": "zcode",
    "role": "executor",
    "unit_id": "U6",
    "repo": "C:/repo/rulertu-flow",
    "worktree": "C:/repo/.worktrees/U6",
    "branch": "unit/U6-state",
    "base_commit": "abc1234",
    "base_branch": "integration/cross-host-agents",
    "requested": {"profile": "glm", "model": "glm-5.3-flash", "reasoning": "max"},
}


class AtomicWriteTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_str_and_bytes_round_trip_and_no_tmp_residue(self):
        text_path = self.root / "缺 父目录" / "status.json"
        state.atomic_write(text_path, "第一行中文\nsecond line")
        self.assertEqual(text_path.read_text(encoding="utf-8"), "第一行中文\nsecond line")
        bytes_path = self.root / "other" / "blob.bin"
        state.atomic_write(bytes_path, b"\x00\x01payload")
        self.assertEqual(bytes_path.read_bytes(), b"\x00\x01payload")
        self.assertEqual([entry.name for entry in text_path.parent.iterdir()], ["status.json"])
        self.assertEqual([entry.name for entry in bytes_path.parent.iterdir()], ["blob.bin"])

    def test_failed_replace_cleans_tmp_and_leaves_target_untouched(self):
        target = self.root / "actually-a-dir"
        target.mkdir()
        with self.assertRaises(OSError):
            state.atomic_write(target, "内容")
        self.assertTrue(target.is_dir())
        self.assertEqual([entry.name for entry in self.root.iterdir()], ["actually-a-dir"])

    def test_concurrent_writers_leave_exactly_one_complete_payload(self):
        target = self.root / "shared.json"
        payloads = [json.dumps({"writer": index, "body": "内容" * 200}) for index in range(8)]
        errors: list[Exception] = []

        def spam(writer: int):
            try:
                for _ in range(20):
                    state.atomic_write(target, payloads[writer])
            except Exception as exc:  # noqa: BLE001 - 收集后统一断言
                errors.append(exc)

        threads = [threading.Thread(target=spam, args=(writer,)) for writer in range(len(payloads))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(errors, [])
        self.assertIn(target.read_text(encoding="utf-8"), payloads)


class RunTestCase(unittest.TestCase):
    """所有 run 级用例共享:临时 .flow 根含中文与空格,create_run 一次。"""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "流 水 .flow"
        self.root.mkdir()
        self.run_dir = state.create_run(self.root, **MANIFEST_ARGS)

    def load_status(self) -> dict:
        return json.loads((self.run_dir / "status.json").read_text(encoding="utf-8"))

    def start(self, goal: str = "g") -> Path:
        return state.start_attempt(self.run_dir, {"goal": goal})

    def finish(self, **overrides) -> Path:
        kwargs = dict(state="finished", process_exit=0, deliverable="valid", result_data={})
        kwargs.update(overrides)
        return state.finish_attempt(self.run_dir, **kwargs)


class RunLifecycleTests(RunTestCase):
    def test_create_run_writes_frozen_manifest_and_status_schema(self):
        self.assertEqual(self.run_dir.parent, self.root / "runs")
        self.assertRegex(self.run_dir.name, r"^executor-U6-\d{8}T\d{6}Z-[0-9a-f]{4}$")

        manifest = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest, {
            "run_id": self.run_dir.name,
            **MANIFEST_ARGS,
            "cli": None,
            "contract_version": None,
            "created_at": manifest["created_at"],
        })
        self.assertTrue(datetime.fromisoformat(manifest["created_at"]).tzinfo is not None)

        status = self.load_status()
        self.assertEqual(status, {
            "run_id": self.run_dir.name,
            "workflow_id": "flow-2026-12-24",
            "role": "executor",
            "unit_id": "U6",
            "host": "zcode",
            "state": "defined",
            "attempt": 0,
            "process_exit": None,
            "deliverable": None,
            "gate_result": None,
            "updated_at": status["updated_at"],
        })
        self.assertTrue(datetime.fromisoformat(status["updated_at"]).tzinfo is not None)

    def test_full_chain_start_and_finish_first_attempt(self):
        task = {"unit_id": "U6", "goal": "实现状态记录", "contract": "references/roles/executor.md"}
        attempt_dir = state.start_attempt(self.run_dir, task)
        self.assertEqual(attempt_dir, self.run_dir / "attempts" / "1")
        self.assertEqual(json.loads((attempt_dir / "task.json").read_text(encoding="utf-8")), task)
        status = self.load_status()
        self.assertEqual((status["state"], status["attempt"]), ("running", 1))
        self.assertEqual((status["process_exit"], status["deliverable"], status["gate_result"]), (None, None, None))

        result_path = state.finish_attempt(
            self.run_dir, state="finished", process_exit=0, deliverable="valid",
            result_data={"summary": "delivered", "commit": "deadbeef"},
        )
        self.assertEqual(result_path, self.run_dir / "attempts" / "1" / "result.json")
        result = json.loads(result_path.read_text(encoding="utf-8"))
        self.assertEqual(result, {
            "summary": "delivered",
            "commit": "deadbeef",
            "state": "finished",
            "process_exit": 0,
            "deliverable": "valid",
            "finished_at": result["finished_at"],
        })
        self.assertTrue(datetime.fromisoformat(result["finished_at"]).tzinfo is not None)
        status = self.load_status()
        self.assertEqual((status["state"], status["process_exit"], status["deliverable"]), ("finished", 0, "valid"))

        record = state.read_run(self.run_dir)
        self.assertEqual(record["manifest"]["run_id"], self.run_dir.name)
        self.assertEqual(record["status"]["state"], "finished")
        self.assertEqual(record["attempts"], [{"n": 1, "has_result": True, "has_events": False}])

    def test_record_gate_writes_back_on_terminal_run(self):
        self.start()
        self.finish()
        state.record_gate(self.run_dir, "passed")
        self.assertEqual(self.load_status()["gate_result"], "passed")

    def test_read_run_refuses_missing_run_directory(self):
        with self.assertRaises(state.StateError):
            state.read_run(self.root / "runs" / "executor-U6-19700101T000000Z-beef")


class LockTests(RunTestCase):
    def test_second_lock_on_same_run_is_refused(self):
        with state.lock(self.run_dir):
            self.assertEqual(json.loads((self.run_dir / ".lock").read_text(encoding="utf-8"))["pid"], os.getpid())
            with self.assertRaises(state.LockedError):
                with state.lock(self.run_dir):
                    pass

    def test_stale_lock_from_dead_pid_is_taken_over(self):
        state.atomic_write(self.run_dir / ".lock", json.dumps({"pid": 999999, "created_at": "2026-12-24T00:00:00+08:00"}))
        with state.lock(self.run_dir):
            lock_data = json.loads((self.run_dir / ".lock").read_text(encoding="utf-8"))
            self.assertEqual(lock_data["pid"], os.getpid())
            self.assertTrue(datetime.fromisoformat(lock_data["created_at"]).tzinfo is not None)

    def test_lock_from_live_pid_is_refused_and_preserved(self):
        original = json.dumps({"pid": os.getpid(), "created_at": "2026-12-24T00:00:00+08:00"})
        state.atomic_write(self.run_dir / ".lock", original)
        with self.assertRaises(state.LockedError):
            with state.lock(self.run_dir):
                pass
        self.assertEqual((self.run_dir / ".lock").read_text(encoding="utf-8"), original)

    def test_lock_file_removed_on_exit_even_after_error(self):
        with self.assertRaises(RuntimeError):
            with state.lock(self.run_dir):
                raise RuntimeError("boom")
        self.assertFalse((self.run_dir / ".lock").exists())


class StateMachineTests(RunTestCase):
    def test_start_attempt_refuses_while_running_and_leaves_status_untouched(self):
        self.start()
        with self.assertRaises(state.StateError):
            self.start()
        status = self.load_status()
        self.assertEqual((status["state"], status["attempt"]), ("running", 1))

    def test_close_attempt_refuses_defined_and_terminal_states(self):
        with self.assertRaises(state.StateError):
            state.close_attempt(self.run_dir, state="finished", process_exit=0)
        self.assertEqual(self.load_status()["state"], "defined")
        self.start()
        state.close_attempt(self.run_dir, state="stopped", note="宿主中断")
        with self.assertRaises(state.StateError):
            state.close_attempt(self.run_dir, state="failed", process_exit=1)
        self.assertEqual((self.load_status()["state"], self.load_status()["note"]), ("stopped", "宿主中断"))

    def test_close_attempt_refuses_non_terminal_state_values(self):
        self.start()
        for bad in ("defined", "running"):
            with self.subTest(state=bad):
                with self.assertRaises(state.StateError):
                    state.close_attempt(self.run_dir, state=bad)

    def test_close_attempt_records_timeout_without_exit_code(self):
        self.start()
        state.close_attempt(self.run_dir, state="timeout", process_exit=None, note="超时收尾")
        status = self.load_status()
        self.assertEqual((status["state"], status["process_exit"], status["note"]), ("timeout", None, "超时收尾"))

    def test_finish_attempt_refuses_from_defined_state(self):
        with self.assertRaises(state.StateError):
            self.finish()
        self.assertEqual(self.load_status()["state"], "defined")

    def test_finish_attempt_refuses_non_terminal_state_values(self):
        self.start()
        for bad in ("defined", "running"):
            with self.subTest(state=bad):
                with self.assertRaises(state.StateError):
                    state.finish_attempt(
                        self.run_dir, state=bad, process_exit=0, deliverable="valid", result_data={}
                    )

    def test_finish_attempt_refuses_from_terminal_state(self):
        self.start()
        self.finish()
        with self.assertRaises(state.StateError):
            self.finish()
        self.assertEqual(self.load_status()["state"], "finished")

    def test_corrupted_status_state_refuses_dispatch_and_broken_attempt_raises_state_error(self):
        self.start()
        raw = json.loads((self.run_dir / "status.json").read_text(encoding="utf-8"))
        raw["attempt"] = "not-a-number"
        (self.run_dir / "status.json").write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(state.StateError):
            state.needs_verification(self.run_dir)
        raw["state"] = "banana"
        (self.run_dir / "status.json").write_text(json.dumps(raw), encoding="utf-8")
        with self.assertRaises(state.StateError):
            self.start()

    def test_record_gate_requires_terminal_state_and_known_outcome(self):
        with self.assertRaises(state.StateError):
            state.record_gate(self.run_dir, "passed")
        self.start()
        with self.assertRaises(state.StateError):
            state.record_gate(self.run_dir, "passed")
        self.finish(state="failed", process_exit=1, deliverable="invalid")
        for bad in ("skipped", "", None):
            with self.subTest(outcome=bad):
                with self.assertRaises(state.StateError):
                    state.record_gate(self.run_dir, bad)
        state.record_gate(self.run_dir, "failed")
        self.assertEqual(self.load_status()["gate_result"], "failed")


class AttemptIsolationTests(RunTestCase):
    def test_new_attempt_writes_new_task_and_keeps_old_result(self):
        task1 = {"goal": "第一轮委派"}
        state.start_attempt(self.run_dir, task1)
        result1_path = self.finish(result_data={"answer": "第一轮答案"})
        result1_before = result1_path.read_bytes()
        self.assertEqual(self.load_status()["deliverable"], "valid")

        task2 = {"goal": "返修委派"}
        attempt2 = state.start_attempt(self.run_dir, task2)
        self.assertEqual(attempt2, self.run_dir / "attempts" / "2")
        self.assertEqual(json.loads((attempt2 / "task.json").read_text(encoding="utf-8")), task2)
        self.assertEqual(result1_path.read_bytes(), result1_before)
        status = self.load_status()
        self.assertEqual((status["state"], status["attempt"]), ("running", 2))
        self.assertEqual((status["process_exit"], status["deliverable"], status["gate_result"]), (None, None, None))

        result2_path = self.finish(state="failed", process_exit=3, deliverable="invalid",
                                   result_data={"answer": "第二轮答案"})
        self.assertEqual(result2_path, self.run_dir / "attempts" / "2" / "result.json")
        self.assertEqual(result1_path.read_bytes(), result1_before)
        self.assertEqual(json.loads(result2_path.read_text(encoding="utf-8"))["answer"], "第二轮答案")

        record = state.read_run(self.run_dir)
        self.assertEqual(record["attempts"], [
            {"n": 1, "has_result": True, "has_events": False},
            {"n": 2, "has_result": True, "has_events": False},
        ])
        status = self.load_status()
        self.assertEqual((status["state"], status["attempt"], status["deliverable"]), ("failed", 2, "invalid"))


class RecoveryTests(RunTestCase):
    BASE_CHECKLIST = [
        "进程是否仍存活(无法从记录判定)",
        "分支 HEAD 是否已产生提交",
        "未提交差异是否存在",
        "门禁记录是否存在",
    ]

    def test_running_with_events_but_no_result_reports_unreported_session(self):
        self.start()
        state.atomic_write(self.run_dir / "attempts" / "1" / "events.jsonl", '{"type":"thread.started"}\n')
        self.assertEqual(state.needs_verification(self.run_dir), self.BASE_CHECKLIST + ["会话已建立但未回报(疑似提交后中断)"])

    def test_running_without_events_lists_base_items_only(self):
        self.start()
        self.assertEqual(state.needs_verification(self.run_dir), self.BASE_CHECKLIST)

    def test_running_with_result_does_not_report_unreported_session(self):
        self.start()
        state.atomic_write(self.run_dir / "attempts" / "1" / "events.jsonl", "{}\n")
        state.atomic_write(self.run_dir / "attempts" / "1" / "result.json", "{}\n")
        self.assertEqual(state.needs_verification(self.run_dir), self.BASE_CHECKLIST)

    def test_terminal_state_needs_no_verification(self):
        self.start()
        self.finish()
        self.assertEqual(state.needs_verification(self.run_dir), [])

    def test_defined_state_needs_no_verification(self):
        self.assertEqual(state.needs_verification(self.run_dir), [])


class ManifestUpdateTests(RunTestCase):
    def test_shallow_merge_preserves_other_fields_and_replaces_whole_values(self):
        state.manifest_update(self.run_dir, {"cli": ["codex", "exec"], "contract_version": "2026-12-24"})
        manifest = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["cli"], ["codex", "exec"])
        self.assertEqual(manifest["contract_version"], "2026-12-24")
        self.assertEqual(manifest["base_commit"], "abc1234")
        self.assertEqual(manifest["requested"]["model"], "glm-5.3-flash")

        # 浅合并:整体替换,不做深合并
        state.manifest_update(self.run_dir, {"requested": {"profile": "glm"}})
        manifest = json.loads((self.run_dir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["requested"], {"profile": "glm"})
        self.assertEqual(manifest["contract_version"], "2026-12-24")


if __name__ == "__main__":
    unittest.main()

"""check_delegation.py:委派单派发前机械自检(用 kyros-observer T4 真实损坏形态做钉子)。

真实案例:该会话并发派发三个 executor,同批 T2(2856 字符)/T3(2057 字符)完好,
T4 初始委派仅 922 字符——路径被上下文词污染(`C:\\Users` → `C:\\接缝tuzhe`)、
"分解"退化成"分类"、"钩子"退化成"钟子",且在「票正文…」处截断,单元定义/
验收/判分整段缺失;executor 拿到残缺指令即偏离要求。
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

PLUGIN_SCRIPTS = Path(__file__).parents[1] / "scripts"
sys.path.insert(0, str(PLUGIN_SCRIPTS))

import check_delegation  # noqa: E402

WORKTREE = r"C:\Users\tuzhe\runspace\kyros-observer\.worktrees\T4"

# 完好委派的形态(与 implement-plan 委派模板同构)
GOOD = f"""# 委派单 · 单元 T4(轨迹评估器阶段一 · W2)

## 工作区与分支

- worktree:`{WORKTREE}`(分支 `evomav/trajectory-evals-t4`,基点 = 集成分支 `fd76a794d`,含 T1 全部交付)
- 依赖已合并确认:T1(#17)已合并——types.ts 契约可消费。不得修改 T1 文件。
- worktree 初始化:`CI=true pnpm install`。`.env`:复制 T1 模板(不提交)。
- 环境基线必读:`.flow/env-notes.md`(x64 Node 前置、行尾配置、pre-commit 逃生门)。

## 单元定义(必读)

1. 票正文(目标/边界/验收/判分全文):#20
2. 目标:队列契约与队列类——新增 QueueName/QueueJobs/payload zod/TQueueJobTypes;
   队列类静态单例复用 packages/shared/src/server/redis/ 惯例;getQueue 穷举检查按仓库
   惯例走 Exclude 列表(B1 修订)。
- 文件边界:packages/shared/src/server/queues.ts、packages/shared/src/server/redis/trajectoryEvalQueue.ts、
  worker/src/queues/trajectoryEvalQueue.ts、worker/src/app.ts 等,以票面为准
- 验收标准:判分命令全绿才提交;三参数(profile/model/effort)与首次一致;不推送、不改主工作区
- 判分命令:`pnpm vitest run --project shared tests/test_queues.ts -v`
- 回报:实际改动文件、命令文本、退出码、提交哈希;完整日志落盘 `.flow/logs/T4/`
"""

# T4 损坏委派的形态:上下文词污染进路径、关键节缺失、篇幅截断
CORRUPTED = """# 角色

Executor · 任务执行者。你只实施委派单中一个已分类的子任务。委派单给出目标、可断言验收标准、改动锚点与边界。

3. **本委派单覆盖角色契约的默认禁令:完成后在 worktree 分支上创建本地 git 提交(不推送)。提交用 `git commit --no-verify`(本机 pre-commit 钟子因 Windows 行尾配置必失败,见 env-notes)。**

# 委派单 · 单元 T4(轨迹评估器阶段一 · W2)

## 工作区与分支

- **worktree**:`C:\\接缝tuzhe` 不适用——worktree:(分支 `evomav/trajectory-evals-t4`,基点 = 集成分支)

## 单元定义(必读)

1. 票正文(目标/边界/验收/判分全文):`C:\\Users\\tu
"""


class CheckDelegationTests(unittest.TestCase):
    def setUp(self):
        self.dir = TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)

    def write(self, text: str, name: str = "委派.md") -> Path:
        path = self.root / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_good_delegation_passes_all_anchors(self):
        errors = check_delegation.check(self.write(GOOD), "T4", WORKTREE, 800)
        self.assertEqual(errors, [])

    def test_corrupted_t4_form_is_rejected(self):
        """真实损坏形态:污染路径、缺 worktree、缺判分/验收节、篇幅截断——逐项被抓。"""
        path = self.write(CORRUPTED)
        errors = check_delegation.check(path, "T4", WORKTREE, 800)
        self.assertTrue(errors)
        self.assertTrue(any("worktree 路径" in item for item in errors))
        self.assertTrue(any("疑似截断" in item for item in errors))
        self.assertTrue(any("「判分命令:」" in item for item in errors))
        self.assertTrue(any("「验收标准:」" in item for item in errors))
        self.assertTrue(any("「文件边界:」" in item for item in errors))

    def test_empty_and_missing_files_are_rejected(self):
        self.assertEqual(check_delegation.check(self.write(""), "T4", WORKTREE, 0),
                         ["委派文件为空"])
        missing = self.root / "不存在.md"
        self.assertTrue(check_delegation.check(missing, "T4", WORKTREE, 0)[0].startswith("委派文件不可读"))

    def test_main_exit_codes(self):
        good = self.write(GOOD, "good.md")
        bad = self.write(CORRUPTED, "bad.md")
        self.assertEqual(check_delegation.main([str(good), "--unit", "T4",
                                                "--worktree", WORKTREE,
                                                "--min-length", "0"]), 0)
        self.assertEqual(check_delegation.main([str(bad), "--unit", "T4",
                                                "--worktree", WORKTREE,
                                                "--min-length", "0"]), 1)

    def test_planner_and_auditor_profiles(self):
        """planner/auditor 委派走各自字段行锚点;T4 损坏形态对它们同样拒绝。"""
        planner = self.write(
            f"# 委派 · 拆解单元图(unit-map)\n\n- worktree:`{WORKTREE}`(主工作区只读,单元图落盘 .flow/)\n"
            "- 已裁决取舍:\n  - 保留单事务边界\n"
            "- 定稿方案:\n  正文若干……\n", "planner.md")
        self.assertEqual(check_delegation.check(planner, "unit-map", WORKTREE, 0,
                                                profile="planner"), [])
        auditor = self.write(
            f"# 委派 · 评审\n\nworktree:`{WORKTREE}`(受审分支)\n"
            "评审对象:T4 差异\n对比基点:main\n判分命令:略\n", "auditor.md")
        self.assertEqual(check_delegation.check(auditor, "T4", WORKTREE, 0,
                                                profile="auditor"), [])
        # T4 损坏形态(缺 planner/auditor 各自锚点)对两个 profile 都拒绝
        bad = self.write(CORRUPTED, "bad.md")
        self.assertTrue(check_delegation.check(bad, "T4", WORKTREE, 0, profile="planner"))
        self.assertTrue(check_delegation.check(bad, "T4", WORKTREE, 0, profile="auditor"))


if __name__ == "__main__":
    unittest.main()

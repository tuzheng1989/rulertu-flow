---
name: implement-plan
description: 用 planner/executor/auditor 三个子代理并发实施一份已定稿的方案：拆单元图、worktree 并发实施、机器门禁与独立评审，产出一条集成分支。当用户要求实施某份方案、按单元图开工、继续上次的实施或收尾提交时使用；单票小改或方案未定稿不触发。
---

# 方案实施（提交即验证）

把一份已定稿的方案交给三个子代理并发实施：planner 拆单元图，executor 在独立 worktree 实施单元，auditor 只读评审。验证职责前置到提交之前——判分命令全绿才允许提交。机器门禁由主控在每次合并后与收尾亲自执行；独立评审（auditor、Codex）由主控派发，不由主控自答。

## 输入与产物

方案可以是 issue、文件或对话里指明的内容；已用 `to-tickets` 拆过票的沿用现有票。开工前确认方案已定稿（取舍已裁决）；未定稿时停下，请用户先定稿。

临时产物（单元图草稿、评审记录、失败日志、Codex 意见落盘）放仓库根 `.flow/`，开工时把 `.flow/` 写入 `.git/info/exclude`。主工作区不做任何代码改动与提交——所有单元改动发生在各自 worktree，主工作区只接收合并。最终产物是一条集成分支，从开工时的基点分支拉出（基点默认为仓库默认分支，用户另有指定从其指定），基点分支名记入 `.flow/base-branch.txt`。

单元状态以 GitHub Issues 票的开关为准（issue tracker 约定见仓库 AGENT.md）：用户确认开工后，每单元一张票，票正文含单元图五项。跨会话恢复时先列未关票，从中断处继续，不依赖会话记忆。

## 代理调用

- 宿主有 `subagents:planner` / `subagents:executor` / `subagents:auditor` 时按名派发，封装自带角色契约；同时派发的 executor 上限 3 个。
- 对每个缺少封装的角色，先运行 `python "<脚本绝对路径>" <角色>`（POSIX 可用 `python3`）。将[契约读取脚本](../../scripts/read_role.py)相对本 SKILL.md 所在目录解析成绝对路径，角色取 `planner`、`executor` 或 `auditor`。仅在退出码为 0 且拿到完整正文后，将 stdout 全文与本次委派一起注入通用子代理。其余可用封装仍按名直调。
- 脚本在源码中读取 `plugins/subagents/references/roles/<角色>.md`，在安装缓存中读取 `<marketplace>/subagents/<版本>/references/roles/<角色>.md`。缓存中若宿主已指明生效的 subagents 版本，传 `--version X.Y.Z`，否则按数字选最高的三段版本。两个插件独立升版，不套用 rulertu-flow 的版本号。
- 本地没有 subagents 契约、选定版本缺文件、内容为空或读取失败时，停止该角色派发，报告角色及错误路径，提示检查同一市场的 subagents 安装。不得改用旧版本、其他项目的副本或空提示词。
- 三个封装都不钉模型，继承会话模型与推理档；契约不可用时阻断并报告，不降级为无契约派发。
- **委派单先落盘再派发**：三类委派（planner 拆解、executor 实施、auditor 评审）的完整委派单先写入 `.flow/delegations/<单元编号或角色>.md`，Agent 的 prompt 只写该文件路径与一句执行指令——长文本不经模型生成通道，杜绝截断与转写污染（真实案例：kyros-observer 的 T4 委派仅 922 字符即截断、worktree 路径被上下文词污染成 `C:\接缝tuzhe`，executor 拿到残缺指令）。
- **派发前机械自检**：对落盘委派跑 `python ../../scripts/check_delegation.py <委派文件> --unit <编号> --worktree <worktree路径> --profile <planner|executor|auditor>`（相对本 SKILL.md 所在目录解析），校验非空、篇幅下限（防截断）、单元编号、worktree 路径与该角色的字段行锚点（executor：`判分命令:` / `验收标准:` / `文件边界:`）；不通过即修正重检，不带病派发。prompt 自身仍应一眼扫过——它是唯一不经自检的部分。

显式启用跨宿主模式时，三角色改按下方「跨宿主模式」派发；未启用时以上按名派发行为不变。

## 跨宿主模式（显式启用）

用户明确要求跨宿主模式时才进入本节，三角色按插件绑定表（`references/bindings.toml`）派发，以下规则优先于按名派发与通用子代理回退。宿主指启动本次工作流的主会话，委派时显式传入 `zcode`、`claude-code` 或 `codex`。角色绑定：Planner 统一 Claude Code CLI `opus`（指 CLI 的模型参数名，其底层路由由宿主环境配置决定——实测本机路由至 glm-5.4，属用户设计；插件只核对参数传入并回读实际模型，不判定路由）；Executor 统一 Codex CLI `glm` / `glm-5.3-flash` / `max`（codex 事件流暂无模型回读字段）；Auditor 为宿主原生独立会话（ZCode `glm-5.4/max`、Claude Code `opus` 不指定推理档、Codex `gpt-6.3-astra/high`），不建设 ZCode CLI 适配器。

入口为插件级脚本 `agent.py`（相对本 SKILL.md `../../scripts/agent.py`），命令以仓库根为工作目录，Windows 用 `python`、POSIX 用 `python3`：

| 角色 | 命令 | 要点 |
|---|---|---|
| Planner | `run planner --host <宿主> --task <任务文件> --brief` | 任务文件含 `workflow_id`、`plan_text`（定稿方案）、`decisions`（已裁决取舍）、`repo`。stdout 先打印 `RUN_ID` 再等待结束输出精简回执（单元数、校验结果、候选路径）。候选全文在尝试目录 `unit-map-candidate.md`，主控按需读取全文、校验（五项、依赖无环、并行边界不重叠）后自行原子写入 `.flow/unit-map.md`；无效结果不落盘不覆盖旧图，拆解错误退回 Planner 修订 |
| Executor | `run executor --host <宿主> --task <任务文件> --brief` | 每单元一个任务文件（单元五项 + `worktree/branch/base_commit/base_branch/allow_files/deps_merged`）。并行由主控同时启动多条命令（上限 3），首次与返修参数一致，提交经 Git 核实（分支归属、相对基点差异、越界拒绝），进程失败不自动重做。精简回执只带提交、文件数与 `process/boundary/tests` 三层判定（`tests` 恒标 `unverified`，测试结论不能从 ok 推出，判分由 Auditor 或主控复跑核实）；完整文件清单在尝试目录 `result.json`，阻塞项与错误原样回传不截断 |
| Auditor（原生） | `prepare auditor --host <宿主> --task <任务文件> [--executor-evidence <run_id>:<attempt>]`，宿主派发原生子会话后 `record auditor --run-id <id> --result <回报文件> --evidence <none\|text-only\|interface-evidence>` | Python 只准备委派与收取回报，不宣称已创建原生子代理。评审 Executor 单元时用 `--executor-evidence` 引用其运行编号与尝试编号，`prepare` 核对工作流、单元与对应提交，attempt 缺失按缺口拒绝、不回退最新尝试。`record` 把回报原文转存尝试目录 `report.md`（唯一一份）并写 `metrics.json` 计量；已终结 run 重放被拒绝。委派全文在 run 目录 `attempts/1/task.json` 的 `delegation` 字段；派发步骤与证据分层宣称规则见 [native-auditor](references/native-auditor.md) |
| 状态与恢复 | `status --run-id <id>`；`resume --run-id <id> --task <任务文件> [--brief]` | `status` 只读查询并列出需核对的现场；`resume` 仅续接原 Executor（同一单元、分支、worktree、会话），拒绝用调用参数覆盖原绑定。返修上限仍按检查预算表 |

- 退出码：`0` 成功；`1` 记录在案的失败（回报被拒、verify 不通过）；`2` 输入或配置拒绝（缺契约/profile、未知宿主、委派校验不通过）——不静默降级，逐项报告。
- **三角色软预算与计量**：Planner、Executor、Auditor 优先保留必修问题、阻塞原因、未验证项和核验所需信息；试测起点（正常回报／异常回报，单位 token）Planner 300／600、Executor 200／500、Auditor 300／800，超额不触发截断或重跑，记录实际超额情况。主会话默认用 `--brief` 收精简回执，只在决策需要时展开尝试目录中的完整产物；Auditor 先独立复跑，出现必修项或证据矛盾后才查看对应尝试记录（按 `--executor-evidence` 的运行编号与尝试编号定位）。计量数据保留在本次尝试目录（`metrics.json`），不随回执回传，原生报告单独记录，不把 `record` 打印的短结果当成主会话收到的全部内容。
- 开工前可用 `doctor --host <宿主>` 列出实际 CLI 路径、版本、来源、profile 与契约可用性；账号可用性与真实提交能力仍以首次调用为冒烟。
- 每次委派的 run 记录落在 `.flow/runs/<run_id>/`（manifest/status/attempts），同一方案由 `workflow_id` 关联。跨会话恢复以未关闭的单元票为入口：用 `status` 判定仍在执行、已提交待验、已合并待验、可返修或现场冲突，不静默改派已有任务；更换宿主导致原生评审无法履行时报告缺口，由用户决定。
- 模型组合属待验证选择，实测后可调整绑定表；缺字段时绑定表加载即拒绝，不得手工绕过。
- 原生 Auditor 负责高危单元合并前评审与收尾测试真实性检查；开工前的单元图评审与收尾可用性终审仍走只读 `codex_exec.py`（分别用方案评审与变更评审简报，各自新开会话），不复用 Executor 的写权限或会话，主控不代签独立评审。

## 检查预算

| 时机 | 检查 | 谁做 |
|---|---|---|
| 单元内 | 判分命令与受影响范围的测试，全绿才提交 | executor |
| 每次合并后 | 机器门禁：判分命令、全量测试、构建与静态检查 | 主控 |
| 开工前 | 评审单元图 | Codex |
| 开工前 | 确认单元图，一次 | 用户 |
| 高危单元合并前 | 定向评审该单元差异 | auditor |
| 收尾 | 查测试是否真实；终审能否真用（并行） | auditor、Codex |
| 收尾 | 确认收尾结论，一次 | 用户 |

两条硬规则：

1. 评审（Codex 与 auditor）只做一轮，不设分数门槛。主控按根因合并必修项，保留所有受影响位置。修订后只复核被修条目，沿触发路径确认修全，并检查修法直接引入的严重回归，不重调评审。必要检查未完成时报告缺口，不当作通过。
2. 门禁红了退回同一个 executor 修一次；仍红就停止修复循环，报告用户，该单元此后按高危处理（见并发实施），不换人、不重试刷绿。

## 拆解

派 planner 出单元图草稿。涉及对外行为、命令、命名或协作方式变化时，把[影响矩阵](../reconcile/references/impact-matrix.md)中相关的现役说明交给对应单元，明确共享文档唯一归属和复验方法。主控核对并行单元的文件边界不重叠、依赖无环。核对不通过退回 planner 修，只复核被修条目。

## 开工前评审

1. Codex 评审单元图，回答三个问题：单元覆盖是否齐全（方案条目都有归属）；边界与依赖是否会让单元互相踩踏；高危定档与判分命令是否可靠。
2. 主控按评审意见修订单元图，只复核被修条目；然后请用户确认一次。
3. 用户确认后才创建 issues。
4. Codex 不可用时停下报告，由用户决定跳过评审还是等它可用。

## 并发实施

- 把依赖就绪（依赖单元已合并）的单元同时派发，上限 3；每个单元一个 worktree 和一个分支（仓库根 `.worktrees/<单元编号>`）。派发委派包含：单元编号与目标、文件边界、依赖已合并的确认、验收标准与判分命令。
- executor 回报提交哈希后，主控把该分支合并进集成分支，随即跑机器门禁（该单元判分命令、全量测试、构建与静态检查），绿了关闭该单元的票。
- 高危单元在合并前多一步：派 auditor 定向评审该单元差异（对比基点为集成分支），必修项退回同一 executor 修复后重走门禁，再合并。
- 普通单元出现下列任一信号，此后按高危处理：门禁修一次仍红（同时触发硬规则 2 的停止修复循环与报告）；executor 报告需要越界或动公共契约；单元实际触及跨模块契约或共享设施。
- 中途停下（高危必修项修复后门禁仍红、评审必修项无法修复、依赖成环）时停下报告并等待用户裁决，票保持现状；下次会话从未关票恢复。

auditor 高危定向评审的问题清单（随委派注入）：

1. 差异是否越出单元声明的文件边界；
2. 是否改了公共契约、共享设施或构建配置而单元图未声明；
3. 判分命令是否真实验收了单元目标的行为，还是只覆盖表面（如构造函数赋值）；
4. 失败分支与边界条件是否处理，还是只走了正常成功路径；
5. 有无未在回报中声明的额外改动。

## 收尾

全部票关闭后收尾。主控依据基点到集成分支的差异，核对发生变化的入口、示例和旧名引用，区分历史与现役。范围内会误导使用的冲突并入下方必修清单，跨项目问题仅报告。无需另起全仓审计。以下两项并行：

1. auditor 查测试是否真实：对比基点为 `.flow/base-branch.txt` 记录的基点分支，评审对象为集成分支相对该基点的全部差异；判分命令为集成分支上的全部单元判分命令。问题清单：
   - 同义反复：断言是否复读实现算法（期望值抄实现，按构造必然通过）；
   - 与实现耦合：测试是否钉死内部调用细节（mock 内部协作者、断言调用次数、测私有方法），而非公开接口的行为；
   - 被跳过与放宽：差异里有无 skip/xfail、删除断言、放宽阈值、加等待重试；
   - 复跑：亲自复跑全部判分命令与抽查测试，退出码与回报一致。
2. Codex 按真实使用路径终审：从用户视角走一遍方案目标，判断合并结果能否真用——不评审代码风格，只验收方案承诺。

主控把文档核对和两项评审的必修项合并为一张清单。有必修项时派一个 executor 修复，主控为它建 worktree 和修复分支，文件边界限于必修项涉及文件。沿用集成分支上的判分命令，文档修订补查入口、示例和旧名引用。修复分支合并后重跑机器门禁，仍红则停下报告并等待用户裁决。全部绿后请用户确认一次。确认后经 `rulertu-flow:commit` 起草提交文案、`rulertu-flow:pr` 起草 PR 描述，推送与发 PR 须经用户确认。

## Codex 调用

本技能每方案固定调用 Codex 两次，分别按[方案评审](../codex-cli/references/plan-review.md)和[变更评审](../codex-cli/references/diff-review.md)组装开工前单元图评审与收尾终审简报。执行层是插件级脚本 `codex_exec.py`（相对本技能 `../../scripts/codex_exec.py`）：

```
python ../../scripts/codex_exec.py <output> <prompt> [session-id]
```

（Windows 用 `python`，POSIX 用 `python3`；`../../` 自本技能文件目录起算，即插件根下的 `scripts/codex_exec.py`。）

- 授权前提：只在用户明确授权时运行。codex CLI 是否登录可用无法预先检查，以首次调用本身作为冒烟，失败按进程失败处理（退出码 `3`），不回退为同宿主自答。可用环境变量 `CODEX_PROFILE` 注入 `-p <profile>`（如 `glm`，规避宿主账号配额）；未设置时回退旧名 `CODEX_REVIEW_PROFILE`，两者都未设置则无 profile。
- `<output>`：Codex 最终消息落盘路径（放 `.flow/`），父目录自动创建；同名派生 `.events.jsonl`、`.stderr.log`、`.log` 三份产物。
- `<prompt>`：自包含任务描述。固定只读沙箱（`-s read-only -C <仓库根>`），仓库根按调用时所在目录解析，prompt 中引用文件一律用绝对路径；简报文件放在仓库根 `.flow/` 下确保沙箱可读。
- `[session-id]`：续用既有 Codex 会话（传上一轮 stdout 打印的 SESSION_ID）。本技能的两次调用相互独立，不传此参数。
- 仅退出码 `0` 可读取本轮答案，其他情况不得使用旧文件。输入、环境或递归错误为 `2`，进程、超时或落盘失败为 `3`（临时故障可重试一次），答案无效或会话缺失为 `4`。详见 [codex-cli](../codex-cli/SKILL.md) 的脚本说明。
- Codex 返回的意见由主控核验后采纳，不盲信；Codex 不可用时停下报告，由用户决定跳过还是等它可用。

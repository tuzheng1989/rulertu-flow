# 原生 Auditor 委派与回收(跨宿主)

## 定位

原生 Auditor 由**宿主实际创建独立子会话**完成评审。Python 侧(`runtime.auditor`)只提供两个纯函数:

- `prepare_delegation(binding, header)`:组装委派文本(Auditor 契约全文 + 委派头);
- `record_result(binding, header, report_text, dispatch_evidence)`:核对回报并给出结论。

Python 不派发、不启动进程、不写文件,**不能凭本地配置(bindings.toml)宣称已创建原生子代理**。若宿主无法独立派发、无法指定所需参数(模型 / 推理档)或明确拒绝配置,该项**标记未完成**并如实上报用户,不得降级宣称。

委派头必填字段:`target`(评审对象)、`base`(对比基点)、`cwd`(判分命令运行目录)、`questions`(问题清单,非空列表)、`scoring_commands`(判分命令,非空列表);缺任一项 `prepare_delegation` 抛 `AuditorError`。

## 三宿主派发步骤

### ZCode 主控

1. 取绑定:`contracts.binding_for(bindings, host, role)`,按实际宿主传 `zcode` / `auditor`;
2. 组装委派:委派文本 = `prepare_delegation(binding, header)` 输出全文;
3. 派发:主控用 **Agent 工具(subagents 插件的 `auditor` 角色代理)** 创建独立子会话,把委派文本整体作为任务描述传入;该 wrapper 的 frontmatter 已钉 `model` + `thoughtLevel`(与 `bindings.toml` 的 `[auditor.host.zcode]` 一致,门禁 `validate_repo.py` 断言两者一致)——不钉时子代理继承会话模型,回报的实际模型与绑定核对必判 conflict。委派头同时要求评审对象与对比基点分节**逐字包含委派原文**(不转写、不加粗、不插叙),否则机器核对的子串匹配会误判不符;
4. 回收:子会话完成回报后,主控把回报原文写入 result 文件,执行
   `agent.py record auditor --run-id <id> --result <file>` 核对(该入口由接入单元提供;脚本不可用时按下文规则人工核对)。

### Claude Code 主控

1. 绑定与委派组装同上(host 传 `claude-code`);
2. 派发:主控用 **Task 工具(general-purpose)** 创建独立子会话,传入委派文本;
3. 回收:同 ZCode,回报原文写文件后经 `agent.py record auditor --run-id <id> --result <file>` 核对(该入口由接入单元提供;脚本不可用时按下文规则人工核对)。

### Codex 主控

- 首版按宿主**现有协作能力**派发独立子会话;
- 若无法独立派发、无法指定模型 / 推理档参数,按**未完成**标记并报告用户;
- **不得以只读 codex_exec 评审顶替原生独立会话**。

## 证据分层宣称规则

`dispatch_evidence` 三级,宣称必须与证据层级匹配:

| 层级 | 含义 | 宣称规则 |
|------|------|----------|
| `interface-evidence` | 经宿主子代理接口真实派发 | 服务回传模型且与指定一致 → `model_status=confirmed`,可宣称配置满足要求 |
| `text-only` | 只有请求文本(委派里写明了参数) | **配置满足要求不可宣称**,`record_result` 判 blocked |
| `none` | 没有任何独立调用证据 | 判 blocked |

补充规则:

- 服务未回传实际模型版本 → 保留 `unknown`,并注明证据层级,不得补宣称;
- 未知宿主**不猜测模型**,按未完成处理;
- 报告缺固定分节、评审对象 / 对比基点与委派不符、判分复跑无退出码数字、复跑非零却宣称通过、评审者自报未完成、模型声明缺失或与指定冲突,`record_result` 均判 blocked;
- 报告"必修"段非空且结论为通过 → `verdict=findings`(评审有效,主控处置返修);
- 必修段空且结论为通过 → `verdict=passed`。

## 回收与 record 入口

1. 子会话回报**原文**(不删节、不改写)由主控写入 result 文件;
2. 执行 `agent.py record auditor --run-id <id> --result <file>`,内部调用 `record_result` 核对(该入口由接入单元提供;宿主环境中脚本不可用时,主控按 `record_result` 同规则人工核对);`record` 把回报原文转存尝试目录 `report.md`(唯一一份原文),并把计量写盘到尝试目录 `metrics.json`(`report_chars` 等),不随 `record` 打印的短结果回传——原生报告单独计量,短结果不等同主会话收到的全部内容;
3. `record_result` 只认报告文本本身:分节完整性、对象 / 基点一致性、判分复跑按序号逐项对应退出码、结论与必修段、派发配置声明;已终结 run 的重放被拒绝,回报原文不会被覆写;
4. **主控不得代签独立评审**:不得自行撰写或补写报告冒充子会话回报,不得在无独立会话时填写 `interface-evidence`。

回报格式硬要求(委派头已声明,缺段视为未完成):分节标题行**顶格不缩进**,回报必须包含 `## 评审对象`、`## 对比基点`、`## 判分复跑`、`## 必修`、`## 建议`、`## 未核实范围`、`## 结论:通过 或 ## 结论:未完成`。判分复跑段中**每条判分命令必须带序号**(C1、C2…,与委派清单一一对应)并在其后写明 `退出码 <数字>`——委派按序号逐项对应,缺项、重复回报且退出码冲突、序号越界、回报命令与委派不符(替换)、无法无歧义匹配均判不通过,重复回报不能抵消漏项;旧报告可按命令原文无歧义匹配兼容。必修项每条带 F 编号;有过程故障需说明原因时增加分节 `## 故障追溯`,按必修编号逐条写 `F1:已查明(证据:<位置>)` 或 `F1:未查明(缺口:<缺什么>)`——追溯结论独立于验收结论,未查明不改变验收判定,追溯说明不计入必修条数。回报必须包含一行 `派发配置:模型 <实际模型>`;无必修项时必修段留空,不要写『无』等占位文字。

## 评审 Executor 单元时的证据引用

评审某个 Executor 单元差异时,`prepare auditor` 可带 `--executor-evidence <run_id>:<attempt>`:

- 按运行编号与尝试编号定位既有 run 目录,核对工作流、单元与对应提交(task 可带 `expected_commit` 与该次尝试的提交比对);
- 引用路径形态(含 `/`、`\`、`..`)与其他任务(工作流或单元不符)的证据一律拒绝;attempt 没有已落盘 result.json 时按缺口拒绝,**不回退到最新尝试顶替**;
- 引用非 Executor run 一律拒绝;非 Executor 的评审(如开工前单元图评审)不强制提供该引用。

## 与既有只读 codex_exec 评审路径的关系

- 开工前单元图评审(plan-review 简报)与收尾可用性终审(diff-review 简报)**仍走只读 codex_exec**,不复用 Executor 写权限或会话;
- 原生 Auditor 独立子会话用于单元级评审委派与回收;
- 两条路径不互相替代:codex_exec 评审不产生 `interface-evidence`,原生 Auditor 回报也不回填 codex_exec 简报。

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
3. 派发:主控用 **Agent 工具(general-purpose)** 创建独立子会话,把委派文本整体作为任务描述传入;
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
2. 执行 `agent.py record auditor --run-id <id> --result <file>`,内部调用 `record_result` 核对(该入口由接入单元提供;宿主环境中脚本不可用时,主控按 `record_result` 同规则人工核对);
3. `record_result` 只认报告文本本身:分节完整性、对象 / 基点一致性、判分复跑退出码、结论与必修段、派发配置声明;
4. **主控不得代签独立评审**:不得自行撰写或补写报告冒充子会话回报,不得在无独立会话时填写 `interface-evidence`。

回报格式硬要求(委派头已声明,缺段视为未完成):分节标题行**顶格不缩进**,回报必须包含 `## 评审对象`、`## 对比基点`、`## 判分复跑`、`## 必修`、`## 建议`、`## 未核实范围`、`## 结论:通过 或 ## 结论:未完成`。判分复跑段中**每条判分命令后**必须写明 `退出码 <数字>`(多条判分命令逐条写,任一非零即判分未通过);回报必须包含一行 `派发配置:模型 <实际模型>`;无必修项时必修段留空,不要写『无』等占位文字。

## 与既有只读 codex_exec 评审路径的关系

- 开工前单元图评审(plan-review 简报)与收尾可用性终审(diff-review 简报)**仍走只读 codex_exec**,不复用 Executor 写权限或会话;
- 原生 Auditor 独立子会话用于单元级评审委派与回收;
- 两条路径不互相替代:codex_exec 评审不产生 `interface-evidence`,原生 Auditor 回报也不回填 codex_exec 简报。

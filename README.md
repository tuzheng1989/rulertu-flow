# Rulertu Flow

面向 ZCode 与 Codex 双宿主的个人插件市场（marketplace），包含七个互相独立的插件：从提交即验证的三子代理并发实施工作流，到 Agent 工程、知识产权申报、前端开发、通用子代理与日常工作技能。按需选装。

## 插件一览

| 插件 | 定位 |
|------|------|
| `rulertu-flow` | 工作流引擎：三子代理并发实施已定稿方案——拆单元图、分批实施与独立验证，提供项目知识对齐、commit/PR 文案与提交守卫 |
| `work-skills` | 19 个日常工作技能：阅读研究、思维工具、写作改写、文档转换、工作总结 |
| `agent-skills` | 13 个 Agent 工程技能：Agent 设计知识包、Jev 社区实践、主动型 Agent 架构、评测、DeepAgents、检索指南、Zev-1 决策模型接入、企业落地 FDE 方法论 |
| `copyright-skills` | 5 个知识产权申报技能：软著材料生成与合规预审、专利分析与交底书 |
| `rulertu-frontend` | 前端开发工程师代理 + 7 个配套技能（z.ai 官方技能包，Apache-2.0） |
| `flow-deck` | 工作流可视化仪表盘：评审进度、批次守卫、依赖 DAG、git 状态与子代理监控 |
| `subagents` | 通用子代理：planner 拆解方案成单元图、executor 在独立 worktree 实施单元、auditor 只读独立评审 |

## 特色

- **验证门禁**：每次合并后由主控执行全量机器门禁（判分命令、全量测试、构建与静态检查），高危单元合并前 auditor 定向评审该单元差异；`implement-plan` 按 planner/executor/auditor 三个子代理并发实施已定稿方案。
- **提交即验证**：三个子代理不钉模型、继承会话模型与推理档；验证前置到提交之前——判分命令全绿才允许提交，机器门禁在每次合并后由主控执行；模型或契约不可用时阻断报告，不静默降级。
- **双宿主**：同一 marketplace 同时服务 ZCode 与 Codex；独立评审由 auditor 子代理只读执行，需要跨模型第二意见或只读咨询时经 `codex-cli` 外调 Codex CLI。
- **commit/PR 文案路由**：会话内任何提交与 PR 文案先经 `commit` / `pr` 技能起草，PreToolUse 守卫（`hooks/commit-router.js`）在技能未加载时向模型提醒一次，不拦截提交。
- **流程可视化**：`flow-deck` 以 mod 形式对工作流零侵入地可视化——评审进度横条、批次边界守卫（`flow_batch`）、波次依赖 DAG、git 改动面板与子代理监控。

## 安装

Codex（不会改动真实配置的试装可设置临时 `CODEX_HOME`）：

```sh
codex plugin marketplace add .
codex plugin add rulertu-flow@rulertu-flow
codex plugin list
```

ZCode（CLI 或桌面端 Settings → Plugin Management 的 Discover 页）：

```sh
zcode plugins marketplace add tuzheng1989/rulertu-flow
zcode plugins install rulertu-flow@rulertu-flow
```

## 选择性与安装范围

七个插件互相独立，按需单独安装，同时支持用户全局与项目级两种范围。

ZCode：安装时用 `-s` 指定范围——`user`（本用户全局，默认）、`project`（随当前项目）：

```sh
zcode plugins install work-skills@rulertu-flow              # 用户全局（默认）
zcode plugins install agent-skills@rulertu-flow -s project  # 项目级
```

Codex：marketplace 位置决定可见范围——仓库内 `.agents/plugins/marketplace.json` 随仓库分发（项目级，克隆即得）；把本仓库加到 `~/.agents/plugins/` 则为个人全局。所有条目均为 `policy.installation: "AVAILABLE"` 按需选装，装后可在 `~/.codex/config.toml` 逐插件启停。

## rulertu-flow：工作流引擎

6 个技能：

- `implement-plan`：用 planner/executor/auditor 三个子代理并发实施一份已定稿方案——拆单元图、worktree 并发实施、提交即验证，产出一条集成分支；可显式启用跨宿主模式，Planner 走 Claude Code CLI、Executor 走 Codex CLI 按绑定表执行，原生 Auditor 随宿主，委派记录落在 `.flow/runs/` 支持跨会话恢复。
- `codex-cli`：直接驱动 Codex CLI 的通用指南——非交互执行、会话保持与管理、指定模型与思考档、沙箱分级、profile 与环境诊断；按独立提案、方案评审、变更评审和只读咨询分别准备简报。
- `commit`：依据实际改动起草或改写提交说明，标题写具体变化，正文按需解释原因与约束。
- `pr`：依据最终 diff 起草或改写 PR 标题与正文，说明问题、行为变化和实际验证结果。
- `reconcile`：对照代码审计或同步项目文档、规则和使用示例，核实交接状态。默认按本次变化追踪引用，审计只读。
- `update`：检测 ZCode、Claude Code 和 Codex 的 CLI，更新可用宿主的插件市场、插件和配套工具，包含 Codex CLI 本体。

`commit` 和 `pr` 默认用中文面向项目维护者写作，用户与目标仓库的明确要求优先。二者专注于文案，实际提交、推送或创建与更新 PR 沿用会话中已有授权。可直接要求"为暂存改动写 commit message"或"为当前分支写 PR 标题和正文"。

两个技能同时承担会话内的文案路由：任何 `git commit`、PR 创建或更新的文案先经对应技能起草，完成其他任务需要提交时主动提醒。插件附带 PreToolUse 守卫（`hooks/commit-router.js`），在 transcript 未见技能加载时向模型提醒一次，不拦截提交。

## work-skills：日常工作技能

19 个技能，按用途分组：

- **阅读与研究**：`article-guide`（文章互动导读：选项式确定起点、分块讲解、按需搜索与保存学习进度）、`deep-research`（深度研究，多源搜索通道）、`company-research`（公司调研）、`strategic-analysis`（战略分析）、`roundtable-analysis`（多视角圆桌分析）、`deepxiv`（论文检索与阅读）、`sag`（本地语义搜索）
- **思维工具**：`brainstorm`（思维探索引擎三模式：深钻——检验假设，区分已知事实、推断和证据缺口；扩散——可能性地图横向铺开，只发散不收敛；创意——把参考物的深层机制翻译成意料之外、情理之中的设计）、`feynman-tutor`（费曼式教学）
- **写作与转化**：`writing-for-human`（面向人类读者的写作、改稿与审阅）、`write-report`（报告成稿后处理：compose 改稿 / audit 引用审计 / format 格式研究，内置长文引擎）、`humanizer`（去 AI 味改写与检测）、`book-to-skill`（书籍转技能）、`paper-to-code`（论文转代码）
- **文档转换**：`docs-trans`（转换单一入口：anydoc-to-md 文档转 MD 含 OCR 三级路由 / url-to-md 网页转 MD / md-to-pdf 含 Mermaid 预渲染 / html-to-pdf）、`gongwen-trans`（GB/T 9704 公文 DOCX/PDF 生成）、`screen-condense`（录屏自动精简）
- **工作总结**：`work-summary`（汇总个人或团队工作记录，支持持久工作区及跨周期分尺度融合）
- **数据分析**：`data-analysis`（Excel/Word/PDF/PPT/图片 数据分析统一入口，含大文件 Parquet 引擎与 47 个 capability 子技能）

依赖说明：`deep-research` 需要 `web-search-prime` / `web-reader` 两个 MCP server 与 deepxiv CLI（专门通道失败会自动降级到 MCP 搜索）；`docs-trans` 各 mode 依赖见其 SKILL.md 依赖速查表（url mode 需 bun 首次 `bun install`；md-to-pdf 需 playwright；html-to-pdf 需本机 Chrome）；`gongwen-trans` 的 pdf 输出需本机 Microsoft Word；`data-analysis` 的 matplotlib 画图依赖中文字体（字体块已内置 Windows 候选）。

## agent-skills：Agent 工程

13 个技能：

- `ai-agent-design`：《深入理解 AI Agent》知识包统一路由，含百科 / 原文 / 方法 / 案例 / 实践五组件（原书插图不随插件分发）
- `jev-agent-design`：Jev Agent 社区架构案例、接入改造与评测指南，覆盖动作循环、路由、上下文压缩、检索与验证
- `proactive-agent-design`：主动型 Agent 6A 架构设计、评审诊断与主动行为评测——设计九问、分段介入与四份交付模板
- `agent-evaluator`：Agent 评测 Harness 构建
- `agent-trace-eval`：Agent 轨迹判读方法，已有执行轨迹的批量判读——清洗测量、代码优先、按问题类型选型与 LLM 裁判校验
- `deepagents`：LangChain DeepAgents 使用指南（`deepagents-update` 负责同步其文档与 Python 包）
- `agent-retrieval`：确定性 BM25 + 向量双路 RRF 融合检索库使用指南：接入分层与契约排查
- `model-info`：模型参数查询
- `rhetra`：调用级 Flow Harness 使用指南
- `dsh`：DeepSeek Harness（dsh）Agent 底座使用指南，覆盖运行部署、SDK 应用集成、插件开发与 Profile 调优
- `zev`：Zev-1（Zleap 决策模型）接入指南：判断 / 选择 / 评分三种题型的接口调用、结果读取与报错限流处理
- `fde-guide`：企业 Agent 落地方法论（Anthropic FDE 的 5 阶段 13 步）——用例评估的两道检查点与四个去向、调研与 ARD、验收标准、评测与 hillclimb、生产影子模式、签批、推广维护，以及对照 13 步诊断已有项目

会话内可用 `/agent-skills:proactive-agent-design` 调用，例如"设计一个持续发现项目风险的助手"或"评审现有 Agent 为什么反复打扰用户"。技能通过九问逐步形成决策，缺失信息保留待定；论文校准与【导读】【共创】来源分开标注。

## copyright-skills：知识产权申报

5 个技能：

- `software-copyright-cn`：从代码仓库生成软著申报全套材料——登记表底稿、带图说明书、源代码 docx，附渲染实测与提交前校验
- `copyright-code-review`：提交前源代码合规预审——AI 特征注释、敏感信息、第三方权属、材料一致性，分级问题清单 + 审批修复
- `copy-polisher`：申报文稿与源码注释去 AI 味改稿/检测
- `patent-analysis`：发明专利点挖掘与三性预筛
- `patent-drafting`：专利技术交底书撰写

源代码口径（2026-09-08）：提交文档保留注释与空行（中文功能注释是审查要点），行数达标按代码行统计——3,000 行阈值、前/后 1,500 段截取、登记表源程序量全部代码行口径，manifest 双轨可核。支持一份项目按模块真实边界拆多份软著批量申报：`batch_validate.py` 在构建前做唯一归属、每份满 3,000 代码行、条目两两查重三道校验，同代码换名称的批量申报不做。

测试：

```sh
python -m pytest plugins/copyright-skills/tests -q
```

## rulertu-frontend：前端开发

前端开发工程师插件：`frontend-dev` 代理（在现有项目中完成界面开发、前端排障、性能优化与浏览器验收，经 `rulertu-frontend:frontend-dev` 子代理调用）加 7 个配套技能——`build-web-interface-cn`（网页界面开发）、`troubleshoot-frontend-functionality-cn`（前端问题排查与修复）、`optimize-web-performance-cn`（网页性能优化）、`test-browser-experience-cn`（网页功能与兼容性测试）、`interface-requirement-contract-cn`（前端需求与验收设计）、`interaction-state-implementation-cn`（页面交互与状态开发）、`agent-frontend-cn`（Agent 对话前端方法论）。

技能来自 z.ai 官方技能包（Apache-2.0），各技能目录保留 LICENSE 与 NOTICE。

## flow-deck：工作流仪表盘

ZCode 下经 `ui.surfaces` 提供 GitHub Issues 常驻侧边面板。以下 Claude Code mod 功能依赖对应上报或历史文件，当前 `implement-plan` 不自动上报批次。

- `/deck flow` 面板：评审轮次与评分趋势、执行阶段进度、波次依赖 DAG（按批三态着色）、git 改动面板、子代理运行状态
- 批次边界守卫：每批派单后经 `flow_batch` 声明允许改动的文件集合，越界 Edit/Write 按 `guardMode` 提醒或拦截
- 执行进度：收到 `flow_report` 后，输入框上方显示批次和阶段。验证进度和风险等级（`tLevel`）按上报内容显示，批次进度可跨会话恢复。
- 评审进度：评审文件落盘即弹 toast，statusline 常驻当前评审摘要

详见 [plugins/flow-deck/README.md](plugins/flow-deck/README.md)。


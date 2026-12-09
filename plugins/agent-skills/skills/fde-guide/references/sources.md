# 来源与证据边界

需要核对出处、引用原文，或判断某条建议有多可靠时读本文件。

## 出处

- 原文：[How Anthropic's engineers turn ideas into AI agents](https://claude.com/resources/articles/how-anthropics-engineers-turn-ideas-into-ai-agents)，Anthropic「Notes from the Field」系列，2026-12-07 发布。Abby Sticha 执笔，Giorgio Demarchi、Alex Paris、Garvan Doyle、Joe Sweeny、Alena Fedorenko 及 Anthropic FDE 团队的其他成员参与贡献。2026-12-09 抓取。
- 用户提供的中文转述：微信公众号「AGI Hunt」《Anthropic 长文揭秘 FDE 企业 Agent 落地 13 步》，<https://mp.weixin.qq.com/s/YtTFDFsXJCx5FZVHbofWSA>，2026-12-07 发布。
- 本技能以原文为准。转述逐段对照过：正文、六条 Pro tip、六张图的文字描述都与原文一致。原文正文另有九处行内链接，转述只保留了链接文字，链接见下文。

## 核对方法

- 原文页面保存后抽出正文、六条 Pro tip 提示框、图注和行内链接，约 3.3 万字符，逐段阅读。网页抓取工具会丢掉提示框，提示框是从页面原始 HTML 里抽出来核对的。
- 六张图里三张是静态图，直接查看；另三张是动图，按时间点抽帧查看。图里的文字见下文。
- 原文链接到的文章本技能都没有打开阅读，只记录原文给出的链接和一句话说明。

## 六张图的文字转写

图里只有英文，下面是中文转写，括号里保留关键英文。

**图 1 构建循环（动图）。** 一个用例从 Idea 出发，进入由四个阶段围成的循环：Prioritize（01 Prioritize the use case）→ Discover and design（02 到 05）→ Build（06 到 10）→ Go live（11 Finalize go-live sign-off），上线后进入 Sustain（12 Rollout、13 Maintain，标为 ONGOING）。循环中央写着：The build loop. Each new use case starts again at Step 1 on the same platform.

**图 2 两道检查点与四个去向。** 候选用例（Surfaced by customer or pulled from the use case backlog）先过「Is it agent-shaped?」。答 Yes 再过「Is it ready to build?」：Ready 去 Build（Continues to Discover & Design），Not yet 去 Delay（Stays on the roadmap while gaps close）。答 No 也过「Is it ready to build?」：Ready 去 Redirect（Other tooling, e.g., Claude Code, Cowork, Claude Design），Not yet 去 Backlog（Revisit as models and readiness change）。

**图 3 确定性工作流与高判断 Agent。** 左边是 Deterministic（Traditional automation or deterministic code）：1. Task arrives → 2. Pull the data → 3. Apply the rules → 4. Compute the result → 5. Deliver output，Same steps in the same order, every time。右边是 High judgment（Many valid paths to the answer，每种颜色是一次示例运行）：Task arrives 之后有三条路线——Read the documents → Reconcile the figures；Query the systems → Flag for human review；Check policy or precedent → Revise the approach → Query the systems → Flag for human review——都汇到 Answer, with rationale。The agent chooses its route based on what it finds.

**图 4 技术与商业匹配度。** 横轴 Technical fit，纵轴 Commercial fit。

| | 技术匹配度低 | 技术匹配度高 |
| --- | --- | --- |
| 商业匹配度高 | Agent candidate: prove the tech case。Watch out：Confirm reasoning and judgment beats rules or robotic process automation before committing。Risk: over-engineering | Highest priority builds。High on both axes |
| 商业匹配度低 | Deprioritize。Low on both axes | Agent candidate: prove the business case。Watch out：Ensure appropriate human-in-the-loop controls and find repeatability before scaling |

**图 5 两种验收线（动图）。** 左边 Bar set after the results：Approvers see the results, then raise the bar or bring up edge cases nobody discussed。The target keeps shifting，Agent 每达到一次，团队就被打回去 hillclimbing。右边 Bar agreed at design time：Approvers set a bar based on well-defined requirements and workflow accuracy today。Step 2 Criteria agreed with the people who sign off；Step 3 Evidence gathered against that bar；Step 4 Should just be a go/no-go decision。

**图 6 hillclimb 循环（动图）。** 左边是四步循环：1 Run the full set（Every case, with several trials each）→ 2 Read the traces（Mark the step where the agent went wrong）→ 3 Cluster the failures（Fix the most common mode first）→ 4 Patch the primitives（System prompt, tools or skills）→ Rerun the full set。循环下方：Clustering before patching keeps the agent tuned to the end-to-end workflow rather than to individual cases。右边 Versioned releases：v0 是 Prototype，准确率 50%；v1 到 v5 是 Hillclimb，逐渐升向 Acceptance bar，v5 离验收线差 The last 10%。

## 行内链接

原文正文里嵌在句子里的九处链接：

| 出现位置 | 链接文字 | 链接 |
| --- | --- | --- |
| 第 03 步 | Building effective agents | <https://www.anthropic.com/engineering/building-effective-agents> |
| 第 04 步 | designing the MCP servers | <https://claude.com/resources/articles/building-agents-that-reach-production-systems-with-mcp> |
| 第 04 步 | Writing effective tools for agents | <https://www.anthropic.com/engineering/writing-tools-for-agents> |
| 第 04 步 | Securely deploying AI agents | <https://code.claude.com/docs/en/agent-sdk/secure-deployment> |
| 第 04 步 | Claude Managed Agents | <https://www.anthropic.com/engineering/managed-agents> |
| 第 04 步 | Self-hosted Claude Managed Agents | <https://platform.claude.com/docs/en/managed-agents/self-hosted> |
| 第三阶段开头 | hillclimbing | <https://claude.dev/blog/automating-eval-design-and-hillclimbing/> |
| 第 06 步 | the skills that capture how the work is done | <https://claude.com/resources/articles/building-agents-with-skills-equipping-agents-for-specialized-work> |
| 第 07 步 | Demystifying evals for AI agents | <https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents> |

## 延伸阅读

原文文末列出的八份：

| 标题 | 原文给出的一句话说明 | 链接 |
| --- | --- | --- |
| Building effective agents | workflows versus agents, and the patterns between them | <https://www.anthropic.com/research/building-effective-agents> |
| Scaling Managed Agents: Decoupling the brain from the hands | | <https://www.anthropic.com/engineering/managed-agents> |
| Self-hosted Claude Managed Agents | how to run Claude Managed Agents on your own infrastructure | <https://platform.claude.com/docs/en/managed-agents/self-hosted> |
| Claude Agent SDK overview | | <https://docs.claude.com/en/docs/agent-sdk/overview> |
| Securely deploying AI agents | how to sandbox agents, manage credentials, and control network access | <https://code.claude.com/docs/en/agent-sdk/secure-deployment> |
| Writing effective tools for agents | how to design tools an agent can use well | <https://www.anthropic.com/engineering/writing-tools-for-agents> |
| Define success criteria and build evaluations | how to turn acceptance criteria into evals you can measure against | <https://docs.anthropic.com/en/docs/test-and-evaluate/define-success> |
| Demystifying evals for AI agents | | <https://www.anthropic.com/engineering/demystifying-evals-for-ai-agents> |

## 通用化改写

原文有三处表述绑定 Anthropic 自家的产品，本技能改成通用说法，产品名作为原文举例保留。托管选项里的 Claude Managed Agents 是原文的实际选项，照原样保留并标注发布时的状态。

| 原文表述 | 本技能写法 |
| --- | --- |
| Recordings of discovery sessions for Claude to analyze | 调研会议的录音，供模型分析 |
| Redirect：Other tooling (e.g., Claude Code, Cowork, Claude Design) | 改用其他工具或产品，并注明原文举的是这三个产品 |
| Claude Code-based workflows to review agent runs | 基于编码 Agent 的工作流，并注明原文是基于 Claude Code |

## 证据边界

- **经验自述。** 全部内容是 Anthropic FDE 团队基于客户部署的经验总结，原文的说法是「按我们的经验」。没有样本量、客户数、周期长度或成功率，也没有与其他方法的对照。
- **图中的数字是示意。** 原文注明图 6 的数字仅作示意（原型 50%、v5 约 90%）。图 5 里的 Step 2、3、4 指第二到第四阶段，不是 13 步里的第 2 到 4 步。
- **产品信息会变。** Claude Managed Agents 在原文发布时处于公开测试阶段；各链接的目标页面可能已经更新。
- **范围是单个 Agent 用例。** 原文讲的是把单个 Agent 从想法推进到生产，并说明重点放在目标和战略确定之后的工作上。
- **术语以原文为准。** agent-shaped、ARD、DRI、SME、hillclimb、golden dataset、production shadow mode 的含义见原文。

## 与相邻技能的对应

对应关系是本技能补充的，依据是各技能 description 写明的范围。

| 原文步骤 | 相邻技能 | 分工 |
| --- | --- | --- |
| 第 03、04 步 架构与平台 | ai-agent-design、proactive-agent-design | 本技能说明要定下什么；具体设计归它们 |
| 第 07 步 评测集与评分器 | agent-evaluator | 本技能给出 FDE 对评测数据来源的六条规则；评测体系搭建归它 |
| 第 08 步 读轨迹、归类失败 | agent-trace-eval | 本技能给出四步循环；大批量轨迹的判读归它 |

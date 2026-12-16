# 检索配置选型指南

为你的域选择检索配置。每条建议都有公开基准上的**配对消融实验**背书（SkillRet 6,006 技能池 / ToolRet 44,453 工具池，300/100 查询样本），完整数字见 agent-retrieval 仓库的 `experiments/jev-benchmark-findings.md`。

**核心结论一句话：没有普适最优配置**——两个基准选出了**不同**的赢家，解释它们的规律才是可迁移的资产。

## 配置面（六个旋钮）

| # | 旋钮 | 位置 | 成本 |
|---|------|------|------|
| 1 | 语料投影 `corpus_text` | 调用方函数 | 零 |
| 2 | doc2query 语料扩展（docgen，离线） | 索引构建期 | 一次性 LLM 批处理 |
| 3 | 向量路（`vector=` 开关与嵌入器选择） | `rank_candidates` | 一次性语料嵌入 + 每查询计算 |
| 4 | Jev 精排（System One，top-N 窗口） | 检索后调用方 | 每查询 ~5k tokens / ~1s |
| 5 | 精排窗口 N | 调用方参数 | 随 N 线性 |
| 6 | BM25 参数（k1/b、词过滤） | `BM25Index` 构造 | 零 |

内核保持无状态零依赖——以上全部是调用方决策，这是刻意设计：下面这些旋钮的取舍**无法硬编码**，只能按域消融。

## 三条定律（由证伪得出，非直觉）

**定律一：Jev 精排的增益与检索弱度成正比。**
SkillRet（docgen 后检索变强）：+13% recall@5 → docgen 后 **MRR 边际转负**。ToolRet（检索仍弱）：BM25 +24%、fusion MRR +17%。**二段精排只在一段检索最弱处回本。**

**定律二：docgen 的增益与词汇贫乏度成正比。**
SkillRet（一句话 description）：BM25 recall@5 **+51%**，单路反超 plain fusion。ToolRet（词汇丰富的 documentation JSON）：仅 +3.8%，且 fusion recall@50 反降 1.7pp（扩展噪声把长尾 gold 挤出深位）。

**定律三：向量路的存废只能靠域消融裁决。**
docgen 后 SkillRet 的向量路完全冗余（纯 BM25 全面反超 plain fusion）；ToolRet 仍需要它（docgen+fusion 比 docgen+BM25 高 16% recall@5——JSON 文档的参数语义不被口语问句覆盖）。**永远别假设，跑消融。**

两基准均证伪（不要伸手）：字段级多路 RRF（无权重合并让窄字段噪声登顶）；Jev 触发迭代检索（Jev 置信度不携带"gold 不在窗口内"信号——双基准 τ∈{0.3,0.5,0.7} 触发率全 0）。

域外边界与复证：查询侧拆分（上游 `experiments/benchmarks/query_rewrite.py`——带步骤标记的多步请求拆步各自检索）只有 SkillRet 同类英文技能域的证据，触发器是英文步骤标记正则，中文查询零触发（zh-plot 0/100）——非英文域别伸手；BM25F 字段加权（字段权重进 tf、不进融合）在中文域与现状持平（探索性离线复跑读数 70→71，未预注册），与 #17「推荐语料上持平、收益被 docgen 替代而非叠加」同向。

## 决策表

| 你的处境 | 推荐栈 | 实测（SkillRet / ToolRet recall@5） |
|---|---|---|
| 默认均衡 | docgen + BM25 + Jev@窗口20 | 0.763 / 0.424 |
| 延迟受限（查询期不能调 LLM） | docgen + BM25（无 Jev） | 0.724 / 0.329 |
| 召回至上（答案必须在候选里） | docgen + fusion + Jev@窗口50 | 0.769 / 0.424（recall@10 0.834†） |
| 完全没有 LLM 预算 | docgen + BM25 | 0.724 / 0.329 |
| 基线（能做得更好就别止步于此） | plain fusion | 0.634 / 0.353 |

† ToolRet 实测；两基准是取值区间的两端，你的域落在中间。

窗口 N 不是普适常数：表中 @20 / @50 是公开双基准的读数，换域必须配对选型——中文 GIS 工具域（zh-plot-v1）的选型批里 @50 就被 @30 占优，见下文「Jev 精排」的窗口条。

## 组件使用要点

### doc2query（docgen）——描述短或术语重时优先
- 每资源离线生成 3–5 条口语化问句，**只拼进检索面**（doc2query-- 原则）；判定证据（`declared=` 投影）保持原字段——生成文本是召回线索，不是资源的身份声明。
- 0.2.0 起库内有一等客户端（`[docgen]` extra）：`DocGenClient`（`complete` 通用基元 + `generate` doc2query 封装）、`build_docgen` 工厂（缺 base_url/api_key 返 `None` = 未启用，语义对齐 `build_embedder`）、`docgen_corpus_text`（包装基础投影，扩展只骑在检索面上——正是 doc2query-- 分离的钩子）、`parse_generated_queries`。
- 接线口径：`DocGenConfig.identity()`（model/api 风格/每资源问题数）**未接入**语料 `corpus_hash`——内容寻址只哈希语料文本，生成后的语料文本实际变化时才产生新哈希、自动重嵌；配置变化不一定改变输出。
- 关掉/跳过的时机：文档本就词汇丰富（ToolRet 型）且只关心深位召回。
- 中文口语域复现定律二：查询口语、声明术语的词面鸿沟上，docgen 对纯 BM25 的增益（R@5 0.690→0.910）大于向量路（0.690→0.810）——词汇贫乏域 docgen 仍是最便宜的大头（上游指南读数；BM25+docgen 臂为离线探索，未入预注册批）。
- 「只骑在检索面上」有成本实测：Jev 窗口投影只送 name+description（见 [[judges.md]]），docgen 文本不进判定面——中文 GIS 域叠中文 docgen 后 R@5 +2.0pp（区间 [0.0, 5.0]，零退化），判定 input token 反降 3.0%，判定用量不随语料扩展上涨。
- 模型坑：推理型模型（GLM-4.5/5.3）的 thinking token 计入 max_tokens，预算 500 会把正文**静默挤空**（finish_reason=length）——关 thinking 或预算 ≥2000（库内客户端已固化：chat 分支显式 `"thinking": {"type": "disabled"}` + max_tokens 2000，responses 分支 `reasoning: {"effort": "minimal"}`）。
- 生成结果与资源绑定持久化；语料变更的重嵌由内容寻址快照自动处理。

### 向量路——异构/术语密集域保留，短声明面域可砍
- 关掉是合法的生产选择（SkillRet 上 docgen+BM25 各指标反超 plain fusion）。
- 文档内嵌结构化语义（参数/schema）时必须开（ToolRet +16% recall@5）。
- 换嵌入器：改 `EmbeddingConfig` identity 即可——内容寻址快照让新旧并存、回滚零成本。

### Jev 精排——检索弱处用，检索强处跳过
- 判定措辞用"能力匹配"（"能否执行任务的具体步骤"），不是关键词相关性——能力维度是词面与向量分数都不具备的。
- 窗口操作点按域配对选型确定，不是普适常数。公开双基准取 20（50 窗口 +1pp recall 但 2 倍 token 且 −0.02 MRR，区分度稀释）；中文 GIS 域（zh-plot-v1，82 工具 / 100 查询的预注册选型批）选出 @30——对 @50 R@5 持平略高（89.5% 对 88.5%，配对 +1.0pp、区间 [0, 3]，唯一 1 胜来自 @50 回退计 0 分）、input token 省 12.3%、回退 1% 对 3%（两条 @50 `JudgeResponseError` 跨批次同臂复现；@20/@30/@50 回退 0/1/3 次）。**回退率随窗口上升是大窗口的隐性成本**——选窗口时把它和召回、token 一起配对看。限度：该批用量线（≤ @50 的 85%）未达（87.7%），查询为已见集，采纳属人工决定而非协议通过。
- 扩窗救不回窗口外的 gold：召回不足且 gold 的 `matched_terms` 为空 = **词面鸿沟**（查询口语 vs 声明术语，n-gram 零重叠，gold 在第一阶段就没有分）——改第一阶段（先 docgen、再叠向量路），别加窗口。中文 GIS 域 11 条词面鸿沟查询：BM25 全列表零分 → fusion+Jev@30 后 7 全中 + 1 部分，余 3 条仍在 @30 窗口外（重排无法恢复）→ 叠中文 docgen 后再收回 2 条，余 1 条未中 + 1 条部分命中，均属声明面手工补词范畴。
- 已知边界：Jev 置信度 ≠ "gold 在窗口内"（任何部分相关候选都会拉高分数）——别拿它当召回失败的触发器。
- 每候选 description 截断 ~2000 字符——长尾文档会撑爆 System One 输入预算（HTTP 400）。

#### 题型两档并存（#13/#14/#15 三票预注册实验终局，0.2.0 落配置面）

- **noul（默认）**："能否执行任务所需的一个具体步骤"，二元概率——硬 recall 下限场景维持。
- **score 量规 + P(3) 折叠**：4 档量规（0 无关 / 1 仅主题 / 2 部分覆盖 / 3 直接覆盖），排序标量 = P(第 3 档"直接覆盖")——**分级排序消费处**（MRR/NDCG）选用。三独立样本 NDCG@10 **+0.028 / +0.030 / +0.042**（CI 下界全 > 0，无衰减），成本 ~1.4× input tokens。
- **机制结论**：量规的排序信息**几乎全部在第 3 档**——含第 2 档的折叠从稀释（期望分 +0.026 量级）到主动有害（P(≥2)：−0.05，CI 全负，三样本复现）。期望与 P(≥2) 折叠不再重访。
- **准入红线**：任何判定读数（noul 概率或 P(3)）**不得单独作准入闸**——端点对纯问候语稳定给 P(3)=0.96（三连复现，noul 同样拦不住全部无任务文本）。准入配 `clearly_related` 式声明面证据。
- **量化噪声背景**：端点概率 0.01 量化、同臂重跑抖动 0.02–0.05（judge_parity 实测）——判定阈值校准与"微差异"判读以此为底座，0.02 量级的点估计差异在噪声带内。
- 组件编排（Judge 端口 / select_with_judge / 两实现取舍）见 [[judges.md]]。

### Cross-encoder reranker API——通路已验证，模型需自验
- 客户端与两段臂是生产形态（稀疏对齐、退避重试、常量分检测）；已测唯一端点（paratera GLM-Rerank）恒返 1.0，判定无效。**信任何 reranker 前先看分数分布**——runner 的 `degraded_cases` 字段会替你检测。

## 为自己的域复跑验证（标准流程）

1. `run_benchmark --arm both --retriever single --k 5 10 20 50`：plain 与 docgen 语料各跑一遍，读 `recall@20/50`——那是各配置的召回天花板。
2. **定律一**：一段 recall@5 < ~0.5 → 加 Jev 窗口臂；> ~0.7 → 预期 MRR 边际为负，跳过。
3. **定律二**：声明面短/术语重 → 先 docgen（最便宜的大头）；文档本就丰富 → 预期个位数增益，看 recall@50 动不动再定。
4. **定律三**：胜出语料上直接对比 BM25 臂 vs fusion 臂；fusion ≤ BM25 → 砍向量路与嵌入预算。
5. 永远同抽样、同嵌入器身份内比较；内核确定性保证每个数字精确可复现。

配对统计 0.2.0 起有库内出口 `agent_retrieval.stats`（纯标准库，core 不需 extra）：runner 报告 JSON（`{"cases": [{"case_id", "<臂名>": {指标: float}}]}` 形状）直接喂 `paired_report(path_a, arm_a, path_b, arm_b, metrics)`，得逐指标配对差 CI95 与 improved/tied/worsened 计数。参数冻结在仓规约：10,000 次重采样、种子 20261022、CI95（`paired_bootstrap` 可单独用）。CLI 侧 `python -m experiments.benchmarks.ablation_stats pair/power` 仍在 experiments，不上库。

窗口选型在五步里没有独立步骤：Jev 开启后要定窗口时，可参照仓库 `experiments/benchmarks/plot_jev.py`（zh-plot 域专用的多窗口配对运行器，可作范式移植）——`--windows 20,30,50` 一批跑完多窗口，`--first-stage fusion` 须配 `--embedder-identity`，`--docgen-file` 追加 doc2query 语料；已有 evidence 时离线复算无需凭据，加 `--live` 才重调模型，`--summary` 输出配对区间。

## 值得记总裁的坑

- 推理模型 + 小 max_tokens = 静默空输出（finish_reason=length）。关 thinking 或抬预算。
- 网关把限流报成普通 400（不是 429）——除鉴权失败外任何 4xx 都退避重试，Flash 级模型压在 ~30 RPM 以下。
- 多路无权重 RRF 会让窄字段噪声登顶。字段级融合要打赢单路好投影，需要学习型权重。
- 同源分布警示：LLM 生成的评测查询会美化 LLM 生成的扩展（docgen）。方向可信，幅度按基准特定看待。

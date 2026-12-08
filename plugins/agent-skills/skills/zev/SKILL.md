---
name: zev
description: Zev-1 决策模型接入指南：调用 Zleap 的 Zev-1（POST https://api.zleap.com/v1/systemone）对一段文本做判断、选择或评分，拿回程序可直接使用的结构化结果。当用户提到 "Zev"、"Zev-1"、"zleap"、"systemone"，或需要把语义上的是非、归类、分级判断交给一个返回概率的 HTTP 接口而不是生成式模型时触发——例如判断一条消息是否属于某类、把客户留言分到有限候选类别、给工单打紧急程度等级；也包括读取 Zev-1 的 noul、choice、score 结果时怎么设阈值和人工复核，以及接口报错、限流、余额不足的处理。边界：判断组件在 Agent 架构里的选点、状态投影、评测与降级归 jev-agent-design；Zleap 平台的网页搜索、抓取、文档解析与翻译不在本技能范围。
---

# Zev — Zev-1 决策模型接入指南

Zev-1 是 Zleap 开放平台的决策模型。请求带上一段文本（`state`）和若干命名问题，返回程序可直接使用的结构化结果：是非概率、候选选择或有序评分，不生成自由文本。本技能覆盖接口调用、结果读取和失败处理。

> **版本锚点**：内容基于 Zleap 官方文档 2026-12-08 快照，来源页面见文末「官方文档映射」。Zev-1 当前限时免费，限流与计费条款可能变化；与官方文档冲突时以 [Zev-1 文档](https://platform.zleap.com/docs/decision) 为准并更新本技能。

## 适用与边界

本技能管「怎样调用 Zev-1 并正确使用它的返回值」。下面两件事不在其中：

- **判断组件的设计归 jev-agent-design**：它在 Agent 架构里放在哪、状态投影与候选怎么构造、怎样评测和降级。两者的题型概念对应（Noul / Choice / Score），但那里的案例基于 TypeSafe 的 Jev，接口不同；Zleap 文档也没有说明 Zev-1 与 Jev 的关系，两个模型的接口、模型名和限额不要互相套用。
- **平台的其他接口不在范围**：Zleap 同站还有网页搜索、网页抓取、文档解析、格式转换和文本翻译，各有独立文档。

官方没有提供 SDK，只给了 cURL、Python（`requests`）和 JavaScript（`fetch`）的调用示例。按项目已有的 HTTP 客户端实现，不为调用 Zev-1 引入新依赖。

## 选择题型

| 要回答的问题 | `type` | 请求里的 `criteria` | 返回时读什么 |
| --- | --- | --- | --- |
| 某个陈述是否成立 | `noul` | 可选：`true`、`false` 两条判断标准 | `noul`：肯定判断的概率，0–1 |
| 属于有限候选中的哪一个 | `choice` | 必填：非空的候选项对象 | `choice`、`confidence`、`probabilities` |
| 处于有序等级的哪一级 | `score` | 必填：从低到高的等级数组 | `score`、`confidence`、`probabilities`、`legend` |

`choice` 的候选要能预先枚举，属性名是程序使用的选项标识；`score` 的数组下标就是分值，从 `0` 开始。候选枚举不出来、或需要生成文本的问题，这三种题型表达不了。

## 接入流程

1. **准备 Key**。用[控制台](https://platform.zleap.com/keys)创建的 API Key，须已启用并有目标 API 的使用权限。Key 只放在服务端或本地环境变量（官方示例用 `ZLEAP_API_KEY`），不进仓库，也不贴进对话——需要用户配置时，只确认环境变量已设好。
2. **构造请求**。`model` 固定为 `Zev-1`；`state` 是要分析的文本；`questions` 以问题名称为键。同一请求可以混合多种题型，为每个问题起稳定且不同的名称，返回按名称对应。
3. **调用**。`POST https://api.zleap.com/v1/systemone`，请求头 `Authorization: Bearer <Key>` 和 `Content-Type: application/json`。这是同步接口，成功返回 HTTP 200，直接读 `answers`，没有任务 ID，也不需要轮询。客户端分别设置连接超时和请求超时。
4. **读结果**。通过问题名称取 `answers`，再按 `type` 分支。只读需要的字段，允许响应多出新字段。
5. **定消费规则**。判断阈值和人工复核阈值依据业务评测确定；置信度不足时交给人工或已有的业务流程。
6. **处理失败**。非 2xx 按状态码分支，当作错误上报，不当作否定判断或 0 分。

字段表与调用示例见 [[references/api-reference.md]]；状态码、重试、限流和计费见 [[references/errors-and-limits.md]]。

## 读结果的规则

四条都是官方文档写明的语义，写消费代码前逐条对照：

- **`noul` 是概率，不是布尔值。** 取值 0–1，接近 `0` 倾向否定，接近 `0.5` 表示不确定。阈值由应用按自己的业务标准设置。
- **`choice` 的 `confidence` 不等于选中项的概率。** `choice` 是概率最高的候选标识，与请求 `criteria` 的属性名一致；`probabilities` 列出各候选的概率，合计约为 1；`confidence` 是结果的置信度，用来识别需要复核的结果。
- **`score` 可以是小数。** 它是各等级概率的加权平均，分值范围由等级数量决定：三个等级对应 `0`、`1`、`2`。官方示例中各等级概率为 0.1、0.1、0.8，所以 `score = 0 × 0.1 + 1 × 0.1 + 2 × 0.8 = 1.7`。
- **示例里的概率不是准确率。** `0.97`、`0.88` 只是样例读数，不能据此估计服务表现。

## 失败处理要点

- 按状态码分支，不按提示文案。参数和权限类错误先改请求或配置，原样重试无效。
- 429 按 `Retry-After` 等待，没有该头时用有上限的退避间隔，不立即重复请求；413 减小输入。
- 402 是余额不足或消费限额：Zev-1 免费期不扣余额，但账户须保留正余额。
- 重试 POST 会再次发起处理。为每次业务操作保留关联编号，核对原请求后再决定是否重试。
- 排查时记录状态码、响应内容、发生时间和 `X-Request-Id`；日志里隐藏 Authorization 和敏感正文。

## 限额

- Zev-1 每分钟请求上限：免费用户 100 次，充值用户 500 次，企业用户可联系申请更高限额。
- 官方没有给出 `state` 的长度上限、单请求的问题数上限、候选项与评分等级的数量上限、超时秒数。需要这些边界时用真实数据实测或查最新文档，不预设。

## 参考文档索引

| 文档 | 内容 | 何时读 |
| --- | --- | --- |
| [[references/api-reference.md]] | 三种题型的请求与返回字段表、请求与响应示例、cURL / Python / JavaScript 调用示例 | 写调用代码时 |
| [[references/errors-and-limits.md]] | 错误响应与状态码表、重试规则、各客户端的错误与超时行为、限流、计费与余额、数据处理 | 报错、被限流、上线前 |

## 官方文档映射

| 主题 | 官方页面 |
| --- | --- |
| Zev-1 判断、选择、评分 | [Zev-1](https://platform.zleap.com/docs/decision) |
| Key 的权限、保存与轮换 | [鉴权与 API Key](https://platform.zleap.com/docs/authentication) |
| 状态码与重试 | [错误处理](https://platform.zleap.com/docs/errors) |
| 请求频率与超时 | [限制与超时](https://platform.zleap.com/docs/limits) |
| 免费期规则与余额 | [计费与余额](https://platform.zleap.com/docs/billing) |
| 资料处理方式 | [数据与安全](https://platform.zleap.com/docs/data) |
| 版本前缀与兼容性约定 | [版本与文档说明](https://platform.zleap.com/docs/versions) |

每页都有 Markdown 源：`https://platform.zleap.com/docs/markdown/<页面名>.md`，如 `decision.md`。抓取 HTML 渲染页可能丢表格，核对字段和数字用 Markdown 源。

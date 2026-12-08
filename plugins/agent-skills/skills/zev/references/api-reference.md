# Zev-1 接口参考

> 字段表、请求与响应示例精编自官方 Zev-1 文档页（2026-12-08 快照）。三种题型重复的公共字段在这里只列一次，其余各行保持官方原样。调用示例中 cURL 与 JavaScript 是官方原文；Python 改用标准库 `urllib`（官方示例用 `requests`）。

## 接口与请求头

`POST https://api.zleap.com/v1/systemone`，同步接口。请求完成后返回 HTTP 200 OK，直接读取响应的 `answers` 中各问题的结构化结果。本接口无需获取任务 ID，也无需轮询任务状态。

| 必填请求头 | 取值 |
| --- | --- |
| `Authorization` | `Bearer YOUR_API_KEY`，使用控制台创建的 API Key。 |
| `Content-Type` | `application/json` |

## 请求的公共字段

三种题型的请求都有下面三个字段，区别只在每道题的 `type` 与 `criteria`。

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `model` | string | 必填 | 模型名称为 `Zev-1`。 |
| `state` | string | 必填 | 需要模型分析的文本。 |
| `questions` | object | 必填 | 以问题名称为键的对象。同一请求可以包含多个问题，返回时保留这些名称。 |

## 返回的公共字段

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `model` | string | — | 使用的模型名称。 |
| `answers` | object | — | 与 `questions` 中的问题名称一一对应。 |
| `usage` | object | — | 实际输入、输出 token 用量。费用按这些计数结算。 |

`usage` 的两个字段是 `input_tokens` 和 `output_tokens`，见响应示例。

## 判断（`noul`）

### 请求参数

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `questions.<问题名称>.type` | string | 必填 | 固定为 `noul`，使用判断模式。 |
| `questions.<问题名称>.instructions` | string | 可选 | 描述需要判断的陈述或问题。例如：这条消息是否与账单或退款有关？ |
| `questions.<问题名称>.criteria` | object | 可选 | 补充肯定和否定的判断标准。使用 `true`、`false` 两个属性描述各自的含义。 |
| `questions.<问题名称>.criteria.true` | string | 可选 | 肯定判断的标准，例如涉及付款、账单或退款。 |
| `questions.<问题名称>.criteria.false` | string | 可选 | 否定判断的标准，例如仅涉及产品使用或技术支持。 |

### 返回字段

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `answers.<问题名称>.type` | string | — | 固定为 `noul`。 |
| `answers.<问题名称>.noul` | number | — | 肯定判断的概率，范围为 0–1；接近 0.5 表示不确定。 |

### 请求示例

```json
{
  "model": "Zev-1",
  "state": "我上周申请了退款，请帮我查询一下处理进度。",
  "questions": {
    "billing": {
      "type": "noul",
      "instructions": "这条消息是否与账单或退款有关？"
    }
  }
}
```

### 响应示例

```json
{
  "model": "Zev-1",
  "answers": {
    "billing": {
      "type": "noul",
      "noul": 0.97
    }
  },
  "usage": {
    "input_tokens": 128,
    "output_tokens": 8
  }
}
```

## 选择（`choice`）

### 请求参数

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `questions.<问题名称>.type` | string | 必填 | 固定为 `choice`，使用选择模式。 |
| `questions.<问题名称>.instructions` | string | 可选 | 描述需要完成的选择任务。例如：这条客户留言属于哪一类？ |
| `questions.<问题名称>.criteria` | object | 必填 | 非空的候选项对象。属性名是程序使用的选项标识，属性值描述该选项的适用条件。例如：`billing` 对应账单、付款或退款问题。 |
| `questions.<问题名称>.criteria.<选项标识>` | string | 每个候选项 | 该选项的判断标准。返回的 `choice` 与 `probabilities` 使用相同的选项标识，建议各选项的定义清楚且便于区分。 |

### 返回字段

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `answers.<问题名称>.type` | string | — | 固定为 `choice`。 |
| `answers.<问题名称>.choice` | string | — | 概率最高的候选项标识，与请求 criteria 中的属性名一致。 |
| `answers.<问题名称>.confidence` | number | — | 选择结果的置信度，范围为 0–1。 |
| `answers.<问题名称>.probabilities` | object | — | 各候选项的概率，以候选项标识为属性名；概率合计约为 1。 |

### 请求示例

```json
{
  "model": "Zev-1",
  "state": "我上周申请了退款，请帮我查询一下处理进度。",
  "questions": {
    "category": {
      "type": "choice",
      "instructions": "这条客户留言属于哪一类？",
      "criteria": {
        "billing": "账单、付款或退款问题",
        "technical": "产品使用或技术问题",
        "other": "其他问题"
      }
    }
  }
}
```

### 响应示例

```json
{
  "model": "Zev-1",
  "answers": {
    "category": {
      "type": "choice",
      "choice": "billing",
      "confidence": 0.88,
      "probabilities": {
        "billing": 0.92,
        "technical": 0.05,
        "other": 0.03
      }
    }
  },
  "usage": {
    "input_tokens": 140,
    "output_tokens": 18
  }
}
```

## 评分（`score`）

### 请求参数

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `questions.<问题名称>.type` | string | 必填 | 固定为 `score`，使用评分模式。 |
| `questions.<问题名称>.instructions` | string | 可选 | 描述评分任务。例如：评估需要处理的紧急程度。 |
| `questions.<问题名称>.criteria` | string[] | 必填 | 非空的等级数组，按从低到高排列。数组下标就是分值，从 `0` 开始；例如三个等级对应 `0`、`1`、`2` 分。 |
| `questions.<问题名称>.criteria[]` | string | 每个等级 | 该分值的具体标准。例如依次填写“可以等待”“本周需要处理”“今天需要处理”，明确每一级的差别。 |

### 返回字段

| 字段 | 类型 | 要求 | 说明 |
| --- | --- | --- | --- |
| `answers.<问题名称>.type` | string | — | 固定为 `score`。 |
| `answers.<问题名称>.score` | number | — | 各等级的概率加权平均，可能是小数；分值范围由 criteria 的等级数量决定。 |
| `answers.<问题名称>.confidence` | number | — | 评分结果的置信度，范围为 0–1。 |
| `answers.<问题名称>.probabilities` | object | — | 每个等级的概率，以 legend 的等级编号为属性名；概率合计约为 1。 |
| `answers.<问题名称>.legend` | object | — | 从 0 开始的等级编号与请求中的等级说明。 |

### 请求示例

```json
{
  "model": "Zev-1",
  "state": "我上周申请了退款，请帮我查询一下处理进度。",
  "questions": {
    "urgency": {
      "type": "score",
      "instructions": "评估需要处理的紧急程度。",
      "criteria": [
        "可以等待",
        "本周需要处理",
        "今天需要处理"
      ]
    }
  }
}
```

### 响应示例

```json
{
  "model": "Zev-1",
  "answers": {
    "urgency": {
      "type": "score",
      "score": 1.7,
      "confidence": 0.55,
      "legend": {
        "0": "可以等待",
        "1": "本周需要处理",
        "2": "今天需要处理"
      },
      "probabilities": {
        "0": 0.1,
        "1": 0.1,
        "2": 0.8
      }
    }
  },
  "usage": {
    "input_tokens": 140,
    "output_tokens": 20
  }
}
```

## 调用示例（判断题型）

选择与评分题型只需替换请求体里的 `questions`。

### cURL

```bash
curl https://api.zleap.com/v1/systemone \
  -H "Authorization: Bearer $ZLEAP_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{
  "model": "Zev-1",
  "state": "我上周申请了退款，请帮我查询一下处理进度。",
  "questions": {
    "billing": {
      "type": "noul",
      "instructions": "这条消息是否与账单或退款有关？"
    }
  }
}'
```

Windows 的 Git Bash 下不要把含中文的请求体直接写在命令行里：自带的 `curl` 按系统代码页编码发送命令行参数，服务端收到的不是 UTF-8（2026-12-08 在 Windows 11 中文版实测，请求体变成 GBK）。把请求体保存为 UTF-8 文件再发送：

```bash
# body.json 的内容是上面的请求示例
curl https://api.zleap.com/v1/systemone \
  -H "Authorization: Bearer $ZLEAP_API_KEY" \
  -H "Content-Type: application/json" \
  -d @body.json
```

### Python

标准库写法，不需要安装依赖。`urlopen` 遇到非 2xx 响应会抛 `HTTPError`，不会把它当正常结果返回。

```python
import json
import os
from urllib.request import Request, urlopen


def ask(state, questions):
    """调用 Zev-1，返回完整响应（含 answers 与 usage）。"""
    body = json.dumps({"model": "Zev-1", "state": state, "questions": questions}).encode("utf-8")
    request = Request(
        "https://api.zleap.com/v1/systemone",
        data=body,
        method="POST",
        headers={
            "Authorization": "Bearer " + os.environ["ZLEAP_API_KEY"],
            "Content-Type": "application/json",
        },
    )
    with urlopen(request, timeout=30) as response:
        return json.load(response)


result = ask(
    "我上周申请了退款，请帮我查询一下处理进度。",
    {"billing": {"type": "noul", "instructions": "这条消息是否与账单或退款有关？"}},
)
print(result["answers"]["billing"]["noul"])
```

`timeout=30` 是示例值，官方没有给出超时秒数，按业务定。

### JavaScript

```javascript
const response = await fetch("https://api.zleap.com/v1/systemone", {
  method: "POST",
  headers: {
    "Authorization": `Bearer ${process.env.ZLEAP_API_KEY}`,
    "Content-Type": "application/json"
  },
  body: JSON.stringify({
  "model": "Zev-1",
  "state": "我上周申请了退款，请帮我查询一下处理进度。",
  "questions": {
    "billing": {
      "type": "noul",
      "instructions": "这条消息是否与账单或退款有关？"
    }
  }
})
});

if (!response.ok) throw new Error(await response.text());
console.log(await response.json());
```

## 超时与错误处理

官方要求客户端分别设置连接超时和请求超时，没有给出具体秒数。各客户端设置超时的写法，以及遇到非 2xx 响应和超时时的表现，见 [[references/errors-and-limits.md]]。

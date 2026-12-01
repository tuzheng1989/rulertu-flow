#!/usr/bin/env python3
"""
工作总结数据采集脚本 —— 采集原始数据，输出结构化 JSON 到 stdout。
合并、去重、改写、成稿由 Agent（work-summary 技能）完成。

数据来源：
  1. Claude Code 会话记录 (~/.claude/history.jsonl)
  2. Codex 会话记录 (~/.codex/sessions/**/rollout-*.jsonl，history.jsonl 补其缺)
  3. ZCode 会话记录 (~/.zcode/cli/rollout/model-io-sess_*.jsonl)
  4. Git 提交记录 (--repos 指定的目录树，默认 D:/runspace)
  5. 统计信息（条数、项目列表）

Hermes 会话（session_search）无法脚本化，由 Agent 侧补充。

用法：
  python collect.py                          # 默认周期（上周一12:00~本周一12:00），默认 D:/runspace
  python collect.py --repos D:/work          # 指定仓库根目录
  python collect.py --days 7                 # 最近 7 个 24 小时
  python collect.py --start 2026-01-01 --end 2026-02-01  # 左闭右开，本地时间
  python collect.py -o report-data.json      # 写文件而非 stdout

输出：JSON 到 stdout（--output-file 指定时写文件），日志到 stderr。
"""

import argparse
import glob
import json
import re
import subprocess
import sys
from datetime import datetime, timedelta
from pathlib import Path

# ============================================================
# 配置
# ============================================================

CLAUDE_HISTORY = Path.home() / ".claude" / "history.jsonl"
CODEX_HISTORY = Path.home() / ".codex" / "history.jsonl"
CODEX_SESSION_INDEX = Path.home() / ".codex" / "session_index.jsonl"
CODEX_PROJECTS = Path.home() / ".codex" / "sessions"
# rollout 的 role=user 记录里，content_item_kinds 以 "user." 开头才是用户输入，
# 其余是 AGENTS.md、环境上下文、技能说明等注入
CODEX_USER_KIND_PREFIX = "user."
# 宿主续聊时注入的历史摘要，标记仍是 user.*，按正文前缀排除
CODEX_INJECTED_PREFIXES = ("<claudian_recovery_history",)
ZCODE_ROLLOUT = Path.home() / ".zcode" / "cli" / "rollout"
ZCODE_CWD_RE = re.compile(r"Primary working directory: (.+)")
DEFAULT_REPOS_ROOT = Path("D:/runspace")

CONTENT_MAX_CHARS = 300   # 会话输入截断长度，足够 Agent 理解意图
COMMIT_MSG_MAX = 200

# 工作台型项目：每个会话对应独立一件事，按会话拆分输出（按需增删）
WORKBENCH_PROJECTS = {"evoCenter"}
TITLE_MAX_CHARS = 80       # 工作台会话标题：首条有效输入截断

# --summarize 深度摘要的预算（每会话，字符）
DEEP_HEAD_CHARS = 400     # T1 首条 assistant 复述（天然 recap）
DEEP_TAIL_CHARS = 800     # T1 尾部成果（最终交付陈述）
DEEP_TAIL_COUNT = 3       # 尾部取最后 N 条 assistant 文本，避开"Q1 请定夺"式追问
DEEP_MID_COUNT = 3        # T2 中段里程碑锚点数
DEEP_MID_CHARS = 300      # T2 每条锚点截断
# 成果关键词：中段只采样含里程碑信号的 assistant 块
OUTCOME_KEYWORDS = ("完成", "交付", "通过", "达标", "定稿", "实现", "修复", "验证",
                    "FAIL", "PASS", "全过", "上线", "合入", "迁移", "重构", "发布")

# 无意义的会话输入，过滤掉
TRIVIAL_INPUTS = {
    "可以", "请继续", "继续", "好的", "嗯", "ok", "OK", "Ok",
    "1", "2", "3", "y", "Y", "yes", "Yes", "对", "是",
    "继续吧", "没问题", "行", "好",
}


# ============================================================
# 时间范围
# ============================================================

def week_range():
    """上周一 12:00 — 本周一 12:00。"""
    today = datetime.now()
    weekday = today.weekday()
    last_monday = today - timedelta(days=7 if weekday == 0 else weekday + 7)
    this_monday = last_monday + timedelta(days=7)
    return (
        last_monday.replace(hour=12, minute=0, second=0, microsecond=0),
        this_monday.replace(hour=12, minute=0, second=0, microsecond=0),
    )


def days_range(days: int):
    """最近 N 天：N 天前同时刻 — 现在。"""
    now = datetime.now()
    return now - timedelta(days=days), now


# ============================================================
# 数据源 1：Claude Code 会话
# ============================================================

def collect_claude(start_dt, end_dt):
    """~/.claude/history.jsonl：timestamp(毫秒)/project/display，按项目分组。"""
    if not CLAUDE_HISTORY.exists():
        log(f"Claude Code 历史不存在: {CLAUDE_HISTORY}")
        return {}, {}

    start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
    by_project = {}
    by_project_sessions = {}  # 项目 -> {sessionId: 会话内输入条数}

    with open(CLAUDE_HISTORY, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                continue
            try:
                data = json.loads(line)
                if "timestamp" not in data:
                    continue
                ts = data["timestamp"] / 1000
                if not (start_ts <= ts < end_ts):
                    continue
                proj = data.get("project", "")
                if not proj:
                    continue
                display = (data.get("display") or "").strip()
                if len(display) <= 5 or display in TRIVIAL_INPUTS:
                    continue
                dt = datetime.fromtimestamp(ts)
                pname = Path(proj).name
                entry = {
                    "date": dt.strftime("%Y-%m-%d"),
                    "time": dt.strftime("%H:%M"),
                    "content": display[:CONTENT_MAX_CHARS],
                }
                sid = data.get("sessionId")
                if pname in WORKBENCH_PROJECTS and sid:
                    # 工作台项目：每会话一件事，按会话拆分，保留会话边界
                    by_project.setdefault(pname, {}).setdefault(sid, []).append(entry)
                else:
                    by_project.setdefault(pname, []).append(entry)
                if sid:
                    by_project_sessions.setdefault(pname, {}).setdefault(sid, 0)
                    by_project_sessions[pname][sid] += 1
            except Exception:
                continue
    return by_project, by_project_sessions


# ============================================================
# 数据源 2：Codex 会话
# ============================================================

def _codex_titles():
    """~/.codex/session_index.jsonl：session_id -> thread_name，重命名追加的行取最后一条。"""
    titles = {}
    if CODEX_SESSION_INDEX.exists():
        with open(CODEX_SESSION_INDEX, encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                    if d.get("id") and d.get("thread_name"):
                        titles[d["id"]] = d["thread_name"]
                except Exception:
                    continue
    return titles


def _codex_entry(ts, text):
    dt = datetime.fromtimestamp(ts)
    return {
        "date": dt.strftime("%Y-%m-%d"),
        "time": dt.strftime("%H:%M"),
        "content": text[:CONTENT_MAX_CHARS],
    }


def _is_codex_user_input(pl):
    """role=user 的记录里，只有 content_item_kinds 含 user.* 的是用户输入。

    AGENTS.md、环境上下文、技能说明等注入也以 role=user 落盘，各有自己的标记；
    标记在 internal_chat_message_metadata_passthrough 里。
    """
    pt = pl.get("internal_chat_message_metadata_passthrough") or {}
    return any(isinstance(k, str) and k.startswith(CODEX_USER_KIND_PREFIX)
               for k in pt.get("content_item_kinds") or [])


def collect_codex(start_dt, end_dt):
    """Codex 会话：~/.codex/sessions/**/rollout-*.jsonl 为主，~/.codex/history.jsonl 补缺。

    rollout 首行 session_meta 给出 id、cwd、source。并行子代理与审查线程文件
    （source 为对象）复制了父会话全部历史，整文件跳过。闲置后的 rollout 会被
    压缩成 .jsonl.zst，不读取只计数；history.jsonl 只记命令行/TUI 会话，
    用来补这类已压缩的会话。

    返回 ({session前8位: {items, cwd?, title?}}, {完整sid}, 周期内压缩文件数)。
    """
    if not CODEX_PROJECTS.exists():
        log(f"Codex 会话目录不存在: {CODEX_PROJECTS}")
        return {}, set(), 0

    titles = _codex_titles()
    start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
    groups, key_sids, rollout_sids = {}, {}, set()
    skipped_threads = 0

    for path in sorted(CODEX_PROJECTS.glob("*/*/*/rollout-*.jsonl")):
        try:
            with open(path, encoding="utf-8") as f:
                meta = json.loads(f.readline()).get("payload") or {}
                if not isinstance(meta.get("source"), str):
                    skipped_threads += 1
                    continue
                sid = meta.get("id") or meta.get("session_id") or ""
                rollout_sids.add(sid)
                items = []
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    ts = d.get("timestamp")
                    if not ts:
                        continue
                    ts = datetime.fromisoformat(ts.replace("Z", "+00:00")).timestamp()
                    if not (start_ts <= ts < end_ts):
                        continue
                    pl = d.get("payload") or {}
                    if (d.get("type") != "response_item" or pl.get("type") != "message"
                            or pl.get("role") != "user" or not _is_codex_user_input(pl)):
                        continue
                    text = "\n".join(c.get("text", "") for c in pl.get("content") or []
                                     if isinstance(c, dict) and c.get("type") == "input_text").strip()
                    if len(text) <= 5 or text in TRIVIAL_INPUTS or text.startswith(CODEX_INJECTED_PREFIXES):
                        continue
                    items.append(_codex_entry(ts, text))
                if items:
                    key = sid[:8]
                    groups.setdefault(key, {"items": []})["items"].extend(items)
                    key_sids[key] = sid
                    if meta.get("cwd"):
                        groups[key]["cwd"] = meta["cwd"]
        except Exception as e:
            log(f"读取 Codex rollout {path.name[:40]} 失败: {e}")
            continue

    # 压缩归档读不了，按日期目录落在周期内的数量报告缺口
    skipped_zst = 0
    for path in CODEX_PROJECTS.glob("*/*/*/rollout-*.jsonl.zst"):
        try:
            day = datetime.strptime("/".join(path.parts[-4:-1]), "%Y/%m/%d").date()
        except ValueError:
            continue
        if start_dt.date() <= day <= end_dt.date():
            skipped_zst += 1
    if skipped_threads:
        log(f"Codex 并行子代理/审查线程文件跳过: {skipped_threads} 个")

    if CODEX_HISTORY.exists():
        with open(CODEX_HISTORY, encoding="utf-8") as f:
            for line in f:
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    ts = data.get("ts")
                    if ts is None or not (start_ts <= ts < end_ts):
                        continue
                    sid = data.get("session_id", "")
                    if sid in rollout_sids:   # rollout 已采集
                        continue
                    text = (data.get("text") or "").strip()
                    if len(text) <= 5 or text in TRIVIAL_INPUTS:
                        continue
                    key = sid[:8] if sid else f"codex-{len(groups)}"
                    groups.setdefault(key, {"items": []})["items"].append(_codex_entry(ts, text))
                    if sid:
                        key_sids[key] = sid
                except Exception:
                    continue
    else:
        log(f"Codex 历史不存在: {CODEX_HISTORY}")

    for key in groups:
        if key_sids.get(key) and titles.get(key_sids[key]):
            groups[key]["title"] = titles[key_sids[key]]
    result = {k: g for k, g in groups.items() if g["items"]}
    return result, {key_sids[k] for k in result}, skipped_zst


# ============================================================
# 数据源 2b：ZCode 会话
# ============================================================

def collect_zcode(start_dt, end_dt, summarize=False):
    """~/.zcode/cli/rollout/model-io-sess_*.jsonl：宿主模型 IO 诊断文件。

    每行一次模型请求：request.messages 是该轮增量消息（role=user 含用户
    输入与 <system-reminder> 注入），response.text 是 assistant 输出，
    response.usage 是该轮 token 用量。只取 querySource=main_turn；
    attempt 重试会重复携带增量消息，同会话按内容去重。
    项目归属取用户消息里的 "Primary working directory:"（会话内首个命中，
    取不到归入 zcode 组）。

    返回 {项目名: {items, session_summaries}}，与 Claude 普通项目同构。
    assistant 文本随行即可得，摘要直接在此组装，不走 attach_deep_summaries。
    """
    if not ZCODE_ROLLOUT.exists():
        log(f"ZCode 会话目录不存在: {ZCODE_ROLLOUT}")
        return {}

    start_ts, end_ts = start_dt.timestamp(), end_dt.timestamp()
    sessions = {}  # "sess_xxx" -> {inputs: [(dt, text)], texts, cwd, tokens, turns}
    for path in sorted(ZCODE_ROLLOUT.glob("model-io-sess_*.jsonl")):
        sid = path.stem.removeprefix("model-io-")
        try:
            sess = sessions.setdefault(sid, {"inputs": [], "texts": [], "cwd": None,
                                             "tokens": 0, "turns": 0})
            seen_inputs = set()
            with open(path, encoding="utf-8") as f:
                for line in f:
                    if not line.strip():
                        continue
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    if d.get("querySource") != "main_turn":
                        continue
                    started = d.get("startedAt")
                    if not started:
                        continue
                    ts = datetime.fromisoformat(started.replace("Z", "+00:00")).timestamp()
                    if not (start_ts <= ts < end_ts):
                        continue
                    dt = datetime.fromtimestamp(ts)
                    for m in d.get("request", {}).get("messages") or []:
                        c = m.get("content")
                        if isinstance(c, list):
                            c = "\n".join(b.get("text", "") for b in c
                                          if isinstance(b, dict) and b.get("type") == "text")
                        text = (c or "").strip()
                        if not text:
                            continue
                        # cwd 也在 role=system 的 Environment 注入里，故不分角色搜索
                        if sess["cwd"] is None:
                            m2 = ZCODE_CWD_RE.search(text)
                            if m2:
                                sess["cwd"] = m2.group(1).strip()
                        if m.get("role") != "user":
                            continue
                        if text.startswith("<system-reminder>"):
                            continue
                        if len(text) <= 5 or text in TRIVIAL_INPUTS or text in seen_inputs:
                            continue
                        seen_inputs.add(text)
                        sess["inputs"].append((dt, text[:CONTENT_MAX_CHARS]))
                    resp = d.get("response") or {}
                    t = (resp.get("text") or "").strip()
                    if t:
                        sess["texts"].append(t)
                    usage = resp.get("usage") or {}
                    tok = usage.get("inputTokens", 0) + usage.get("outputTokens", 0)
                    if tok:
                        sess["tokens"] += tok
                        sess["turns"] += 1
        except Exception as e:
            log(f"读取 ZCode 会话 {sid[:16]} 失败: {e}")
            sessions.pop(sid, None)
            continue

    result = {}
    for sid, sess in sessions.items():
        pname = Path(sess["cwd"]).name if sess["cwd"] else "zcode"
        group = result.setdefault(pname, {"items": []})
        for dt, text in sess["inputs"]:
            group["items"].append({
                "date": dt.strftime("%Y-%m-%d"),
                "time": dt.strftime("%H:%M"),
                "content": text,
            })
        if summarize and sess["texts"]:
            extra = {"total_tokens": sess["tokens"], "turns": sess["turns"]} if sess["turns"] else None
            summaries = group.setdefault("session_summaries", {})
            summaries[sid.removeprefix("sess_")[:8]] = _make_summary(
                sess["texts"][0], _first_longest(sess["texts"], DEEP_TAIL_COUNT),
                _pick_midstones(sess["texts"], DEEP_MID_COUNT), extra)
    return {k: v for k, v in result.items() if v["items"] or v.get("session_summaries")}


# ============================================================
# 深度摘要：从会话全量文件抽取 recap + 结尾成果 + 中段锚点
# ============================================================

def _first_longest(texts, n, min_len=100):
    """尾部取法：最后 n 条里选最长的一条作为成果陈述。

    会话结尾不一定是成果（可能是"Q1 请定夺"式追问），
    尾部若干条中最长的通常就是交付摘要。
    """
    tail = [t for t in texts[-n:] if t.strip()]
    if not tail:
        return None
    best = max(tail, key=len)
    return best if len(best) >= min_len else tail[-1]


def _pick_midstones(texts, count):
    """中段采样：优先含成果关键词的 assistant 块，不足则等距补齐。"""
    candidates = []
    for i, t in enumerate(texts):
        if any(k in t for k in OUTCOME_KEYWORDS):
            candidates.append((i, t))
    if len(candidates) > count:
        # 关键词命中过多时等距抽 count 条，避免全挤在前半段
        step = len(candidates) / count
        candidates = [candidates[int(i * step)] for i in range(count)]
    picked = {i: t[:DEEP_MID_CHARS] for i, t in candidates[:count]}
    # 等距补齐到 count 条
    if len(picked) < count and texts:
        rest = [(i, t) for i, t in enumerate(texts) if i not in picked]
        need = count - len(picked)
        if rest:
            step = len(rest) / need
            for j in range(need):
                i, t = rest[int(j * step)]
                picked[i] = t[:DEEP_MID_CHARS]
    return [picked[i] for i in sorted(picked)]


def _make_summary(head, tail, midstones, extra=None):
    """组装深度摘要对象。head/tail/midstones 均为纯文本或 None。"""
    out = {}
    if head:
        out["recap"] = head[:DEEP_HEAD_CHARS]   # 会话开头的任务复述（天然 recap）
    if midstones:
        out["milestones"] = midstones           # 中段里程碑锚点
    if tail:
        out["outcome"] = tail[:DEEP_TAIL_CHARS] # 会话结尾的最终成果陈述
    if extra:
        out.update(extra)
    return out


def summarize_claude_session(session_id):
    """读 ~/.claude/projects/*/<sessionId>.jsonl，抽取 assistant 纯文本块。

    只提取 type:"text" 块——工具调用 JSON、附件、api-request 等体积大头
    全部天然排除，这是控制上下文规模的关键。
    """
    pattern = str(Path.home() / ".claude" / "projects" / "*" / f"{session_id}.jsonl")
    matches = glob.glob(pattern)
    if not matches:
        return None
    texts = []
    try:
        with open(matches[0], encoding="utf-8") as f:
            for line in f:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get("type") != "assistant":
                    continue
                content = d.get("message", {}).get("content", [])
                if isinstance(content, list):
                    for blk in content:
                        if isinstance(blk, dict) and blk.get("type") == "text":
                            t = (blk.get("text") or "").strip()
                            if t:
                                texts.append(t)
    except Exception as e:
        log(f"读取 Claude 会话 {session_id[:8]} 失败: {e}")
        return None
    if not texts:
        return None
    return _make_summary(texts[0], _first_longest(texts, DEEP_TAIL_COUNT),
                         _pick_midstones(texts, DEEP_MID_COUNT))


def summarize_codex_session(session_id):
    """读 ~/.codex/sessions/**/rollout-*.jsonl（文件名含 session_id）。

    同一 session 的 rollout 文件可能跨多天存在（会话恢复），全部合并处理。
    顺带汇总 token_usage_record 作为工作量指标。
    """
    pattern = str(CODEX_PROJECTS / "**" / f"rollout-*{session_id}*.jsonl")
    matches = sorted(glob.glob(pattern, recursive=True))
    if not matches:
        return None
    texts, total_tokens, turn_count = [], 0, 0
    for path in matches:
        try:
            with open(path, encoding="utf-8") as f:
                for line in f:
                    try:
                        d = json.loads(line)
                    except Exception:
                        continue
                    p = d.get("payload", {})
                    ptype = p.get("type")
                    if d.get("type") == "event_msg" and ptype == "agent_message":
                        t = (p.get("message") or "").strip()
                        if t:
                            texts.append(t)
                    elif (d.get("type") == "response_item" and ptype == "message"
                          and p.get("role") == "assistant"):
                        # 部分版本 rollout 不写 event_msg/agent_message，正文在此
                        for c in p.get("content", []):
                            if isinstance(c, dict) and c.get("text"):
                                t = (c["text"] or "").strip()
                                if t:
                                    texts.append(t)
                    elif d.get("type") == "token_usage_record":
                        usage = p.get("usage") or {}
                        total_tokens += (usage.get("input_tokens", 0)
                                         + usage.get("output_tokens", 0))
                        turn_count += 1
        except Exception as e:
            log(f"读取 Codex 会话 {session_id[:8]} 失败: {e}")
            continue
    if not texts:
        return None
    extra = {"total_tokens": total_tokens, "turns": turn_count} if turn_count else None
    return _make_summary(texts[0], _first_longest(texts, DEEP_TAIL_COUNT),
                         _pick_midstones(texts, DEEP_MID_COUNT), extra)


# ============================================================
# 数据源 3：Git 提交
# ============================================================

def collect_git(start_dt, end_dt, repos_root):
    """遍历 repos_root 下的 git 仓库，按仓库收集提交。"""
    commits_by_project = {}
    if not repos_root.exists():
        log(f"仓库根目录不存在: {repos_root}")
        return commits_by_project

    for proj_dir in sorted(repos_root.iterdir()):
        if not proj_dir.is_dir() or not (proj_dir / ".git").exists():
            continue
        try:
            result = subprocess.run(
                ["git", "-C", str(proj_dir),
                 "log", "--pretty=format:%h|%at|%ad|%s",
                 "--date=format:%Y-%m-%d %H:%M"],
                capture_output=True, text=True, timeout=15,
            )
            if result.returncode == 0 and result.stdout.strip():
                commits = []
                for line in result.stdout.strip().split("\n"):
                    parts = line.split("|", 3)
                    if len(parts) == 4 and start_dt.timestamp() <= int(parts[1]) < end_dt.timestamp():
                        commits.append({
                            "hash": parts[0],
                            "date": parts[2],
                            "message": parts[3][:COMMIT_MSG_MAX],
                        })
                if commits:
                    commits_by_project[proj_dir.name] = commits
        except Exception as e:
            log(f"提取 {proj_dir.name} 提交失败: {e}")
            continue
    return commits_by_project


# ============================================================
# 主流程
# ============================================================

def log(msg):
    print(msg, file=sys.stderr)


def attach_deep_summaries(claude, claude_sessions, codex, codex_full_sids):
    """--summarize 模式：按 sessionId join 到全量会话文件，挂载深度摘要。

    未匹配到全量文件的会话保持现状（轻量层），不报错。
    """
    for pname, sids in claude_sessions.items():
        proj = claude.get(pname)
        if isinstance(proj, dict) and "items" in proj:
            # 已是摘要结构，摘要补充进 session_summaries
            summaries = proj.setdefault("session_summaries", {})
            for sid in sids:
                if sid[:8] not in summaries:
                    s = summarize_claude_session(sid)
                    if s:
                        summaries[sid[:8]] = s
            continue
        summaries = {}
        for sid in sids:
            s = summarize_claude_session(sid)
            if s:
                summaries[sid[:8]] = s
        if summaries:
            if isinstance(proj, list):
                # 普通项目：条目列表 + 摘要
                claude[pname] = {"items": proj, "session_summaries": summaries}
            elif isinstance(proj, dict):
                # 工作台项目：{完整sid: [entries]} 摘要挂进对应会话组（键长不同，前缀匹配）
                for sid in sids:
                    s = summaries.get(sid[:8])
                    if s and sid in proj:
                        proj[sid] = {"items": proj[sid], "summary": s}
            elif proj is None:
                claude[pname] = {"items": [], "session_summaries": summaries}

    # Codex：摘要挂到会话组级
    for sid in codex_full_sids:
        s = summarize_codex_session(sid)
        if s:
            codex[sid[:8]]["summary"] = s


def group_len(v):
    """摘要/工作台模式下组结构为 dict，统一计条数。"""
    if isinstance(v, dict):
        if "items" in v:
            return len(v["items"])
        # 工作台 {sid: entries 或 {items, summary}}
        return sum(len(x["items"]) if isinstance(x, dict) else len(x)
                   for x in v.values())
    return len(v)


def count_totals(claude, codex, zcode, git):
    """stats 口径：各来源窗口内的输入条数或提交数，不是会话数。"""
    return {
        "total_claude_sessions": sum(group_len(v) for v in claude.values()),
        "total_codex_sessions": sum(group_len(v) for v in codex.values()),
        "total_zcode_sessions": sum(group_len(v) for v in zcode.values()),
        "total_git_commits": sum(len(v) for v in git.values()),
    }


def main():
    parser = argparse.ArgumentParser(description="工作总结数据采集")
    parser.add_argument("--repos", type=Path, default=DEFAULT_REPOS_ROOT,
                        help="Git 仓库根目录（默认 D:/runspace）")
    parser.add_argument("--days", type=int, default=None,
                        help="最近 N 个 24 小时；不指定则用默认周窗口")
    parser.add_argument("--start", help="起点（本地时间 ISO 日期或日期时间，含）")
    parser.add_argument("--end", help="终点（本地时间 ISO 日期或日期时间，不含）")
    parser.add_argument("--summarize", action="store_true",
                        help="深度摘要：按 sessionId 关联全量会话文件，抽取 recap/成果/里程碑（默认关闭）")
    parser.add_argument("-o", "--output-file", type=Path, default=None,
                        help="写入文件（默认输出到 stdout）")
    args = parser.parse_args()

    if bool(args.start) != bool(args.end) or (args.days is not None and args.start):
        parser.error("--start 和 --end 须同时指定，且不能与 --days 一起使用")
    if args.days is not None and args.days <= 0:
        parser.error("--days 必须大于零")
    if args.start:
        try:
            start_dt, end_dt = datetime.fromisoformat(args.start), datetime.fromisoformat(args.end)
            if start_dt.tzinfo is not None or end_dt.tzinfo is not None or start_dt >= end_dt:
                raise ValueError
        except ValueError:
            parser.error("时间须为本地 ISO 日期或日期时间，且 start 早于 end")
    elif args.days is not None:
        start_dt, end_dt = days_range(args.days)
    else:
        start_dt, end_dt = week_range()
    report_date = end_dt.strftime("%Y-%m-%d")

    log(f"周期: {start_dt:%Y-%m-%d %H:%M} — {end_dt:%Y-%m-%d %H:%M}")

    claude, claude_sessions = collect_claude(start_dt, end_dt)
    codex, codex_full_sids, codex_zst_skipped = collect_codex(start_dt, end_dt)
    zcode = collect_zcode(start_dt, end_dt, args.summarize)
    git = collect_git(start_dt, end_dt, args.repos)

    if args.summarize:
        attach_deep_summaries(claude, claude_sessions, codex, codex_full_sids)

    totals = count_totals(claude, codex, zcode, git)
    all_projects = sorted(set(list(claude.keys()) + list(git.keys())))

    log(f"Claude Code 会话: {totals['total_claude_sessions']} 条 / {len(claude)} 项目")
    log(f"Codex 会话: {totals['total_codex_sessions']} 条 / {len(codex)} 个")
    log(f"ZCode 会话: {totals['total_zcode_sessions']} 条 / {len(zcode)} 项目")
    log(f"Git 提交: {totals['total_git_commits']} 条 / {len(git)} 项目")
    if codex_zst_skipped:
        log(f"Codex 周期内有 {codex_zst_skipped} 个 rollout 已压缩为 .jsonl.zst，未读取")

    notes = ("时间窗口左闭右开；深度摘要来自整个会话，可能含窗口外内容，须核验时间；"
             "hermes_sessions 需 Agent 用 session_search 补充；codex 项目归属见会话组 cwd"
             "（取自 rollout 的 session_meta.cwd，history.jsonl 补采的会话无 cwd），"
             "并行子代理与审查线程文件不计入；"
             "zcode 项目归属取会话首个 Primary working directory，取不到归入 zcode 组")
    if codex_zst_skipped:
        notes += f"；周期内 {codex_zst_skipped} 个 codex rollout 已压缩未采集"

    output = {
        "time_range": {
            "start": start_dt.strftime("%Y-%m-%d %H:%M"),
            "end": end_dt.strftime("%Y-%m-%d %H:%M"),
            "report_date": report_date,
        },
        "stats": {**totals, "active_projects": all_projects},
        "claude_code_sessions": claude,
        "codex_sessions": codex,
        "zcode_sessions": zcode,
        "git_commits": git,
        "_notes": notes,
    }

    text = json.dumps(output, ensure_ascii=False, indent=2)
    if args.output_file:
        args.output_file.write_text(text, encoding="utf-8")
        log(f"已写入 {args.output_file}")
    else:
        print(text)


if __name__ == "__main__":
    main()

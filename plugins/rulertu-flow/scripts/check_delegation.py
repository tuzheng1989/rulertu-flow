"""Mechanical pre-dispatch check for one delegation file (按名派发的委派单自检).

主控把委派单落盘 `.flow/delegations/<单元>.md` 后、派发 Agent 前必跑本脚本：
模型生成长 prompt/文件内容偶发转写退化与截断（kyros-observer T4 案例——922 字符
截断、路径被上下文词污染、单元定义与判分整段缺失），executor 拿到残缺委派即偏离
要求；本检查把损坏发现点从「事后 executor 异常」提前到「派发前机械校验」。

Usage:
  python scripts/check_delegation.py <委派文件> --unit <单元编号> --worktree <worktree路径>
      [--profile executor|planner|auditor] [--min-length 800]

任一锚点缺失退出 1(打印缺失清单),全部通过退出 0。
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# 各角色委派模板的固定字段行锚点;带冒号限定字段行——截断处残留的半句
# (如「票正文(目标/边界/验收/判分全文)」)与角色段固定文案骗不过字段级锚点(T4 案例实测)
_PROFILE_ANCHORS = {
    "executor": ("判分命令:", "验收标准:", "文件边界:"),
    "planner": ("定稿方案", "已裁决取舍"),
    "auditor": ("评审对象", "对比基点", "判分命令"),
}


def check(path: Path, unit: str, worktree: str, min_length: int,
          profile: str = "executor") -> list[str]:
    """Return the list of missing anchors; empty list means the delegation is dispatchable."""
    errors: list[str] = []
    try:
        text = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        return [f"委派文件不可读: {exc}"]
    if not text.strip():
        return ["委派文件为空"]
    if len(text) < min_length:
        errors.append(f"委派篇幅仅 {len(text)} 字符(低于下限 {min_length}),疑似截断")
    if unit not in text:
        errors.append(f"未包含单元编号 {unit}")
    if worktree not in text:
        errors.append(f"未包含 worktree 路径 {worktree}")
    for anchor in _PROFILE_ANCHORS[profile]:
        if anchor not in text:
            errors.append(f"未包含「{anchor}」")
    return errors


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", help="落盘的委派单路径")
    parser.add_argument("--unit", required=True, help="单元编号(如 T4)")
    parser.add_argument("--worktree", required=True, help="该单元的 worktree 绝对路径")
    parser.add_argument("--profile", choices=sorted(_PROFILE_ANCHORS), default="executor",
                        help="委派角色档案,决定字段行锚点集,默认 executor")
    parser.add_argument("--min-length", type=int, default=800,
                        help="委派篇幅下限(截断防御),默认 800 字符")
    args = parser.parse_args(argv)
    errors = check(Path(args.file), args.unit, args.worktree, args.min_length, args.profile)
    if errors:
        print("委派自检未通过,禁止派发:", file=sys.stderr)
        for error in errors:
            print(f"- {error}", file=sys.stderr)
        return 1
    print(f"委派自检通过:{args.file}({args.unit}/{args.profile})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))

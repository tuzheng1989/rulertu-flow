"""Repository-local release gate for the dual-host plugin."""
from __future__ import annotations
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins" / "rulertu-flow"

def load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))

def market_entry(market: dict, name: str):
    for entry in market["plugins"]:
        if entry["name"] == name:
            return entry
    return None

def require(condition: bool, message: str, errors: list[str]) -> None:
    if not condition:
        errors.append(message)

def validate() -> list[str]:
    errors: list[str] = []
    codex_manifest = load(PLUGIN / ".codex-plugin" / "plugin.json")
    claude_manifest = load(PLUGIN / ".claude-plugin" / "plugin.json")
    codex_market = load(ROOT / ".agents" / "plugins" / "marketplace.json")
    claude_market = load(ROOT / ".claude-plugin" / "marketplace.json")
    require(codex_manifest["name"] == claude_manifest["name"] == "rulertu-flow", "manifest names differ", errors)
    require(codex_manifest["version"] == claude_manifest["version"], "manifest versions differ", errors)
    codex_flow = market_entry(codex_market, "rulertu-flow")
    claude_flow = market_entry(claude_market, "rulertu-flow")
    require(codex_flow is not None and claude_flow is not None, "rulertu-flow marketplace entry missing", errors)
    if codex_flow is not None and claude_flow is not None:
        require(codex_flow["source"]["path"] == "./plugins/rulertu-flow", "Codex marketplace path differs", errors)
        require(claude_flow["source"] == "./plugins/rulertu-flow", "Claude marketplace path differs", errors)
        require(codex_flow["name"] == claude_flow["name"] == "rulertu-flow", "marketplace names differ", errors)
    require((PLUGIN / codex_manifest["skills"].removeprefix("./")).is_dir(), "skills path is missing", errors)

    require((PLUGIN / "scripts" / "codex_exec.py").is_file(), "shared codex exec layer missing", errors)

    for skill in (PLUGIN / "skills").glob("*/SKILL.md"):
        text = skill.read_text(encoding="utf-8")
        front = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
        require(bool(front), f"missing frontmatter: {skill}", errors)
        if front:
            require("name:" in front.group(1) and "description:" in front.group(1), f"incomplete frontmatter: {skill}", errors)

    plugin_dirs = sorted(d for d in (ROOT / "plugins").iterdir() if d.is_dir())
    require({d.name for d in plugin_dirs} == {e["name"] for e in claude_market["plugins"]}, "Claude marketplace entries and plugin dirs differ", errors)
    require({d.name for d in plugin_dirs} == {e["name"] for e in codex_market["plugins"]}, "Codex marketplace entries and plugin dirs differ", errors)
    for plugin_dir in plugin_dirs:
        claude_manifest_path = plugin_dir / ".claude-plugin" / "plugin.json"
        codex_manifest_path = plugin_dir / ".codex-plugin" / "plugin.json"
        require(claude_manifest_path.is_file() and codex_manifest_path.is_file(), f"manifest missing: {plugin_dir.name}", errors)
        if not (claude_manifest_path.is_file() and codex_manifest_path.is_file()):
            continue
        plugin_claude = load(claude_manifest_path)
        plugin_codex = load(codex_manifest_path)
        require(plugin_claude["name"] == plugin_codex["name"] == plugin_dir.name, f"manifest names differ: {plugin_dir.name}", errors)
        require(plugin_claude["version"] == plugin_codex["version"], f"manifest versions differ: {plugin_dir.name}", errors)
        require((plugin_dir / "skills").is_dir(), f"skills path is missing: {plugin_dir.name}", errors)
        for skill in (plugin_dir / "skills").glob("*/SKILL.md"):
            text = skill.read_text(encoding="utf-8")
            front = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
            require(bool(front), f"missing frontmatter: {skill}", errors)
            if front:
                require("name:" in front.group(1) and "description:" in front.group(1), f"incomplete frontmatter: {skill}", errors)

    subagents = ROOT / "plugins" / "subagents"
    for role in ("planner", "executor", "auditor"):
        wrapper_path = subagents / "agents" / f"{role}.md"
        require(wrapper_path.is_file(), f"subagents wrapper missing: {role}", errors)
        if wrapper_path.is_file():
            wrapper = wrapper_path.read_text(encoding="utf-8")
            require("model:" not in wrapper, f"subagents {role} wrapper must not pin a model", errors)
            require("thoughtLevel:" not in wrapper, f"subagents {role} wrapper must not pin a thought level", errors)
            require(f"references/roles/{role}.md" in wrapper, f"subagents {role} wrapper lacks role pointer", errors)
            require(len(wrapper.splitlines()) <= 10, f"subagents {role} wrapper is not thin", errors)
            if role == "auditor":
                require("tools: [Read, Bash]" in wrapper, "subagents auditor wrapper tools must be Read+Bash", errors)
        require((subagents / "references" / "roles" / f"{role}.md").is_file(), f"subagents role body missing: {role}", errors)

    implement = (PLUGIN / "skills" / "implement-plan" / "SKILL.md").read_text(encoding="utf-8")
    require("收尾时跑一次全量测试" not in implement, "legacy full-suite rule remains", errors)
    require("检查预算" in implement, "implement-plan check budget missing", errors)
    require("机器门禁" in implement, "implement-plan machine gate missing", errors)
    for subagent in ("subagents:planner", "subagents:executor", "subagents:auditor"):
        require(subagent in implement, f"implement-plan must cite {subagent}", errors)
    require("codex_exec.py" in implement, "implement-plan must route Codex via codex_exec.py", errors)
    require("rulertu-flow:executor" not in implement, "implement-plan must not route to rulertu-flow executors", errors)
    for stale in (ROOT / "skills", ROOT / "agents", ROOT / ".codex-plugin"):
        require(not stale.exists(), f"stale root layout remains: {stale.name}", errors)
    return errors

if __name__ == "__main__":
    problems = validate()
    if problems:
        print("\n".join(f"ERROR: {item}" for item in problems), file=sys.stderr)
        raise SystemExit(1)
    print("repository validation passed")

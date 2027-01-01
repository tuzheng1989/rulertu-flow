"""Repository-local release gate for the dual-host plugin."""
from __future__ import annotations
import json
import re
import subprocess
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

def run_hook(command: str, tool_command: str) -> subprocess.CompletedProcess:
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": tool_command}})
    return subprocess.run(command, shell=True, input=payload, text=True, errors="replace", capture_output=True, timeout=30)


def check_knowledge(root: Path, plugins: set[str]) -> list[str]:
    """Check public entry points, leaving archived plans and historical data alone."""
    errors: list[str] = []
    readme = root / "README.md"
    text = readme.read_text(encoding="utf-8")
    documents = [readme]
    for name in sorted(plugins):
        plugin = root / "plugins" / name
        if (plugin / "README.md").is_file():
            documents.append(plugin / "README.md")
        skills = sorted((plugin / "skills").glob("*/SKILL.md"))
        documents.extend(skills)
        if not skills:
            continue
        section = re.search(rf"^## {re.escape(name)}[：:].*?(?=^## |\Z)", text, re.M | re.S)
        if not section:
            errors.append(f"README section missing: {name}")
            continue
        body = section.group()
        for skill in skills:
            key = skill.parent.name
            require(f"`{key}`" in body, f"README skill missing: {name}:{key}", errors)
        overview = next((line for line in text.splitlines() if line.startswith(f"| `{name}` |")), "")
        intro = body.partition("\n\n")[2].partition("\n\n")[0]
        for line in (overview, intro):
            match = re.search(r"(\d+)\s*个[^，。|：\n]{0,12}技能", line)
            if match and int(match[1]) != len(skills):
                errors.append(f"README count for {name}: {match[1]} vs {len(skills)}")
        if name == "rulertu-flow":
            listed = set(re.findall(r"^- `([\w-]+)`[：:]", body, re.M))
            actual = {s.parent.name for s in skills}
            require(listed == actual, f"README flow skill list differs: {sorted(listed ^ actual)}", errors)

    retired = re.compile(r"(?<![.\w-])(plan-iterate|optimization-plan|codex-consult)(?![\w-])", re.ASCII)
    for path in documents:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            where = f"{path.relative_to(root)}:{number}"
            if retired.search(line) and not re.search(r"历史|已退役|已移除|旧版兼容", line):
                errors.append(f"retired skill in active instructions: {where}")
            if path == readme or root / "plugins" / "rulertu-flow" in path.parents:
                for target in re.findall(r"\]\(([^)\s#]+)(?:#[^)]*)?\)", line):
                    if ":" not in target and not (path.parent / target).exists():
                        errors.append(f"broken documentation link: {where} -> {target}")
    return errors


def git_ignored_names(root: Path) -> set[str]:
    """被 .gitignore 忽略的顶层目录不属发布物（本地私有目录如 family-skills），门禁跳过。"""
    dirs = [d.name for d in root.iterdir() if d.is_dir()]
    if not dirs:
        return set()
    prefix = root.relative_to(ROOT).as_posix()
    result = subprocess.run(
        ["git", "check-ignore", "--stdin"],
        cwd=ROOT, input=("\n".join(f"{prefix}/{d}" for d in dirs) + "\n").encode(), capture_output=True,
    )
    if result.returncode not in (0, 1):
        return set()  # git 异常时不过滤，宁可误报不可漏报
    return {line.removeprefix(f"{prefix}/") for line in result.stdout.decode().splitlines() if line}


def check_frontmatter(plugins: Path, ignored_names: set[str]) -> list[str]:
    """Check metadata is a mapping in every shipped SKILL.md, including nested ones the hosts also register."""
    errors: list[str] = []
    for skill in sorted(plugins.glob("*/skills/**/SKILL.md")):
        if skill.relative_to(plugins).parts[0] in ignored_names:
            continue
        front = re.match(r"^---\n(.*?)\n---\n", skill.read_text(encoding="utf-8"), re.DOTALL)
        if front:
            # Codex 把 metadata 反序列化为结构体：字符串或序列会让整份技能被拒载，只放行块状（行内留空）与流式（{ 开头）映射
            require(not re.search(r"^metadata:[ \t]*[^\s{]", front[1], re.M), f"metadata must be a mapping: {skill}", errors)
    return errors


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
    require((PLUGIN / "scripts" / "agent.py").is_file(), "cross-host agent entry missing", errors)
    require((PLUGIN / "scripts" / "check_delegation.py").is_file(),
            "delegation pre-dispatch checker missing", errors)
    require((PLUGIN / "references" / "bindings.toml").is_file(), "cross-host bindings table missing", errors)
    for module in ("contracts", "runner", "state", "auditor", "claude", "codex"):
        require((PLUGIN / "scripts" / "runtime" / f"{module}.py").is_file(),
                f"runtime module missing: {module}", errors)
    require((PLUGIN / "skills" / "implement-plan" / "references" / "native-auditor.md").is_file(),
            "native auditor dispatch reference missing", errors)

    # auditor wrapper 钉住的模型须与绑定表 zcode 行一致:子代理继承会话模型时绑定核对必冲突
    import tomllib
    bindings = tomllib.loads((PLUGIN / "references" / "bindings.toml").read_text(encoding="utf-8"))
    expected_model = bindings["auditor"]["host"]["zcode"]["name"].strip().lower()
    wrapper = (ROOT / "plugins" / "subagents" / "agents" / "auditor.md").read_text(encoding="utf-8")
    wrapper_front = re.match(r"^---\n(.*?)\n---\n", wrapper, re.DOTALL)
    require(wrapper_front is not None, "auditor wrapper frontmatter missing", errors)
    if wrapper_front is not None:
        pinned = re.search(r"^model:\s*(\S+)", wrapper_front[1], re.M)
        require(pinned is not None, "auditor wrapper must pin the bound model", errors)
        if pinned is not None:
            actual_model = pinned.group(1).rsplit("/", 1)[-1].strip().lower()
            require(actual_model == expected_model,
                    f"auditor wrapper model differs from binding: {actual_model} != {expected_model}",
                    errors)

    hooks_path = PLUGIN / "hooks" / "hooks.json"
    require(hooks_path.is_file(), "hooks.json missing", errors)
    if hooks_path.is_file():
        # 宿主只执行 command 字符串（args 被忽略），按宿主方式经 shell 真实执行：普通命令静默放行，git commit 给出提醒
        for groups in load(hooks_path)["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    require(hook["type"] == "command" and "args" not in hook, "hook must be a command string without args", errors)
                    command = hook["command"].replace("${CLAUDE_PLUGIN_ROOT}", PLUGIN.as_posix())
                    plain = run_hook(command, "ls")
                    require(plain.returncode == 0 and not plain.stdout.strip(), f"hook must pass through a plain command: {plain.stderr.strip()[:200]}", errors)
                    commit = run_hook(command, 'git commit -m "x"')
                    require(commit.returncode == 0 and '"additionalContext"' in commit.stdout, "hook must remind on git commit", errors)

    errors.extend(check_knowledge(ROOT, {entry["name"] for entry in codex_market["plugins"]}))
    ignored_names = git_ignored_names(ROOT / "plugins")
    errors.extend(check_frontmatter(ROOT / "plugins", ignored_names))
    require((PLUGIN / "skills/reconcile/scripts/inventory.py").is_file(), "reconcile inventory missing", errors)
    plugin_dirs = sorted(d for d in (ROOT / "plugins").iterdir() if d.is_dir() and d.name not in ignored_names)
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
                if plugin_dir == PLUGIN:
                    require(bool(re.search(rf"^name:\s*{re.escape(skill.parent.name)}\s*$", front[1], re.M)),
                            f"skill directory and name differ: {skill}", errors)

    subagents = ROOT / "plugins" / "subagents"
    for role in ("planner", "executor", "auditor"):
        wrapper_path = subagents / "agents" / f"{role}.md"
        require(wrapper_path.is_file(), f"subagents wrapper missing: {role}", errors)
        if wrapper_path.is_file():
            wrapper = wrapper_path.read_text(encoding="utf-8")
            if role == "auditor":
                # auditor 原生派发必须钉绑定规格(ZCode 实测:子代理继承会话模型,绑定核对必判 conflict),
                # 与上方 auditor wrapper × bindings.toml 一致性断言配合;planner/executor 走 external CLI,保持不钉
                require("model:" in wrapper, "subagents auditor wrapper must pin the bound model", errors)
                require("thoughtLevel:" in wrapper, "subagents auditor wrapper must pin a thought level", errors)
            else:
                require("model:" not in wrapper, f"subagents {role} wrapper must not pin a model", errors)
                require("thoughtLevel:" not in wrapper, f"subagents {role} wrapper must not pin a thought level", errors)
            require(f"references/roles/{role}.md" in wrapper, f"subagents {role} wrapper lacks role pointer", errors)
            if role != "auditor":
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
    require("agent.py" in implement, "implement-plan must route cross-host dispatch via agent.py", errors)
    require("check_delegation.py" in implement,
            "implement-plan must check delegations before dispatch", errors)
    require("委派单先落盘" in implement, "implement-plan must persist delegations before dispatch", errors)
    require("跨宿主模式" in implement, "implement-plan cross-host section missing", errors)
    require("native-auditor.md" in implement, "implement-plan must link native-auditor reference", errors)
    require("../../scripts/read_role.py" in implement and (PLUGIN / "scripts/read_role.py").is_file(),
            "implement-plan role contract reader missing or not linked", errors)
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

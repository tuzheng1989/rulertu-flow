"""Role bindings and role-contract loading for the cross-host adaptation layer.

The binding table ships with the plugin (references/bindings.toml) and is validated
in full at load time: all nine host-by-role pairs must resolve, or loading refuses.
"""
from __future__ import annotations

import tomllib
from pathlib import Path

import read_role

HOSTS = ("zcode", "claude-code", "codex")
ROLES = ("planner", "executor", "auditor")


class BindingError(ValueError):
    """Malformed, incomplete or unknown binding request."""


class ContractError(ValueError):
    """Role contract missing, empty or unreadable."""


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _external_binding(role: str, section: dict) -> dict:
    cli = section.get("cli")
    if not _text(cli):
        raise BindingError(f"bindings role {role}: external requires cli")
    model = section.get("model")
    if not isinstance(model, dict) or not _text(model.get("name")):
        raise BindingError(f"bindings role {role}: external requires model.name")
    profile = model.get("profile")
    reasoning = model.get("reasoning")
    if role == "executor":
        # 草案固定 Executor 三参数,缺一即拒绝,禁止运行时回退
        if not _text(profile):
            raise BindingError("bindings executor: model.profile required")
        if not _text(reasoning):
            raise BindingError("bindings executor: model.reasoning required")
    return {"role": role, "kind": "external", "cli": cli, "profile": profile,
            "model": model["name"], "reasoning": reasoning}


def _native_bindings(role: str, section: dict) -> dict[str, dict]:
    hosts = section.get("host")
    if not isinstance(hosts, dict):
        raise BindingError(f"bindings role {role}: native requires host table")
    table: dict[str, dict] = {}
    for host in HOSTS:
        entry = hosts.get(host)
        if not isinstance(entry, dict) or not _text(entry.get("name")):
            raise BindingError(f"bindings role {role}: host section missing or without name: {host}")
        table[host] = {"role": role, "kind": "native", "cli": None, "profile": None,
                       "model": entry["name"], "reasoning": entry.get("reasoning") or None}
    return table


def load_bindings(path: Path) -> dict[str, dict[str, dict]]:
    """Parse and fully validate the binding table; refuse on any missing field.

    Returns bindings[role][host]; external roles resolve the same binding for every host.
    """
    try:
        with path.open("rb") as handle:
            data = tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise BindingError(f"cannot read bindings: {exc}") from exc
    table: dict[str, dict[str, dict]] = {}
    for role in ROLES:
        section = data.get(role)
        if not isinstance(section, dict):
            raise BindingError(f"bindings missing role section: {role}")
        kind = section.get("kind")
        if kind == "external":
            binding = _external_binding(role, section)
            table[role] = {host: dict(binding) for host in HOSTS}
        elif kind == "native":
            table[role] = _native_bindings(role, section)
        else:
            raise BindingError(f"bindings role {role}: unknown kind {kind!r}")
    return table


def binding_for(bindings: dict[str, dict[str, dict]], host: str, role: str) -> dict:
    """Return the binding for one host-by-role pair; unknown names refuse."""
    if host not in HOSTS:
        raise BindingError(f"unknown host: {host!r}")
    if role not in ROLES:
        raise BindingError(f"unknown role: {role!r}")
    return bindings[role][host]


def load_contract(role: str, *, version: str | None = None) -> str:
    """Load one complete role contract via the read_role layout rules."""
    if role not in ROLES:
        raise ContractError(f"unknown role: {role!r}")
    plugin = Path(__file__).resolve().parents[2]
    try:
        root = read_role.subagents_root(plugin, version)
        path = root / "references" / "roles" / f"{role}.md"
        contract = path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError) as exc:
        raise ContractError(f"cannot load subagents:{role}: {exc}") from exc
    if not contract.strip():
        raise ContractError(f"empty contract: {path}")
    return contract

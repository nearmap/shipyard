"""Which Shipyard agent a hook event or a dispatch names: the one resolver every guard keys on."""

from __future__ import annotations

from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"


def shipyard_agent(raw: object) -> str | None:
    """The bare Shipyard agent name for `sy:<name>`, or bare `<name>` from a project install; None otherwise.

    Another plugin's agent of the same bare name (`patent:trace`) is not Shipyard's and resolves to None.
    """
    namespace, _, name = str(raw or "").strip().rpartition(":")
    if namespace not in ("", "sy"):
        return None
    roster = {p.stem for p in AGENTS_DIR.glob("*.md")}
    if not roster:
        raise RuntimeError(f"no agents found under {AGENTS_DIR}")
    return name if name in roster else None


def event_agent(event: dict) -> str | None:
    """The Shipyard agent a hook event was raised inside, or None for the main session or another plugin's agent."""
    return shipyard_agent(event.get("agent_type") or event.get("agentType"))

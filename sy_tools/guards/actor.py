"""Which Shipyard agent or skill a hook event names: the one resolver every guard keys on."""

from __future__ import annotations

import os
from pathlib import Path

AGENTS_DIR = Path(__file__).resolve().parents[2] / "agents"
SKILLS_DIR = AGENTS_DIR.parent / "skills"


def shipyard_agent(raw: object) -> str | None:
    """The bare Shipyard agent name for `sy:<name>`, or bare `<name>` from a project install; None otherwise.

    Another plugin's agent of the same bare name (`other:trace`) is not Shipyard's and resolves to None.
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


def shipyard_skill(raw: object, cwd: Path) -> str | None:
    """The bare Shipyard skill name a `Skill` call names: `sy:<name>`, or bare `<name>`; None for any other skill.

    A bare name means a skill or command of the repository's or the user's own when `cwd` has one called that.
    """
    called = str(raw or "").strip().removeprefix("/")
    name = called.removeprefix("sy:")
    if not name or "/" in name or not (SKILLS_DIR / name / "SKILL.md").is_file():
        return None
    if called != name:
        return name
    home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
    roots = [home, *(folder / ".claude" for folder in (cwd, *cwd.parents))]
    own = any((r / "skills" / name / "SKILL.md").is_file() or (r / "commands" / f"{name}.md").is_file() for r in roots)
    return None if own else name

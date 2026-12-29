"""Count the words each Shipyard phase loads: its entry file and the files it cites, plus the agents it dispatches.

`python scripts/word_count.py` prints the table; `--root <dir>` counts another checkout. `--write-baseline --base <dir>`
records the `<dir>` checkout's counts as `--root`'s baseline, with each phase `<dir>` lacks recorded at its current
count as `new`: run it only when nothing is over the baseline, for a lower count or a new phase.
`validate.py --word-table` prints each phase against that baseline.

A row's `total` counts the entry and the files it cites directly. A phase's loaded words in SY-002's sense are its row
plus the rows of the agents it dispatches. Every check here only reports (SY-003): `validate.py` prints the findings as
warnings and never fails on them. The baseline is a ceiling: a phase over it is cut, since only the owner approves a
raise (SY-002).
"""

import argparse
import ast
import json
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
BASELINE = "scripts/word_baseline.json"
SHARED = "skills/shared/references"
GUARD = "sy_tools/guards/agent_tool_guard.py"
OVER_BASELINE = "cut words in the files it loads until it fits; a raise needs the owner's approval (SY-002)"

_CITABLE = r"[A-Za-z0-9_./-]+\.(?:md|json|ya?ml)"
_PLUGIN_REF = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}/(" + _CITABLE + ")")
_LOCAL_REF = re.compile(r"(?<![\w/.-])(references/" + _CITABLE + ")")
_AGENT = re.compile(r"`sy:([a-z][a-z0-9-]*)`")
_WORKFLOW = re.compile(r"/sy:([a-z][a-z0-9-]*)")

DISPATCHES = {
    "skill:ci": ("sweep",),
    "skill:colab": ("img-inspector", "sweep"),
    "skill:config": (),
    "skill:doit": ("debate", "repo-standards", "spec-gate"),
    "skill:explain": ("explain-author",),
    "skill:mvp": ("img-inspector", "slice", "sweep", "trace"),
    "skill:plan": ("seam", "sweep"),
    "skill:pr": ("sweep",),
    "skill:report": ("img-inspector", "slice", "sweep", "trace"),
    "skill:retro": ("comment-tag", "repo-standards", "session-read"),
    "skill:ship": ("img-inspector", "ship-build", "ship-gate", "ship-start", "trace"),
    "skill:spec": ("debate", "img-inspector", "repo-standards", "spec-gate", "sweep", "trace"),
    "skill:spike": ("debate", "sweep", "trace"),
    "skill:standards": (),
    "skill:whiteboard": ("debate", "img-inspector", "sweep", "trace"),
    "agent:debate": ("debater",),
    "agent:gate": ("hunt", "img-inspector", "repo-review", "repo-standards", "sweep"),
    "agent:ship-build": ("img-inspector", "slice", "sweep"),
    "agent:ship-gate": ("gate", "gate-triage", "slice"),
    "agent:ship-start": ("repo-standards",),
}
"""The agents each phase dispatches itself, kept by hand: a named agent is often one the phase only mentions, or
one a worker it dispatches runs. `dispatch_errors` holds this to the files."""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--base", type=Path, help="checkout whose counts --write-baseline records (default: --root)")
    parser.add_argument("--write-baseline", action="store_true")
    args = parser.parse_args()
    if args.write_baseline:
        baseline = take_baseline(args.base or args.root, args.root)
        (args.root / BASELINE).write_text(json.dumps(baseline, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    counts = phase_counts(args.root)
    print(f"{'phase':28} {'own':>7} {'refs':>7} {'total':>8}  dispatches")
    for phase, row in sorted(counts["phases"].items(), key=lambda kv: -kv[1]["total"]):
        print(f"{phase:28} {row['own']:7d} {row['refs']:7d} {row['total']:8d}  {', '.join(row['agents'])}")
    print(f"workflow names in core files: {counts['core_workflow_names']}")
    return 0


def phase_counts(root: Path, dispatchers: frozenset[str] | None = None) -> dict:
    """Words per phase entry point, the agents each dispatches, and the count of workflow names in shared references.

    `total` is the phase's own context: its entry file plus every file it cites, one level deep. `agents` is the
    phase's `DISPATCHES` entry; a dispatched agent's context is its own row, never added to the dispatcher's. `named`
    is every agent its own files name as `sy:<agent>`: a skill's directory, or for an agent in `dispatchers` (default:
    the guard's `DISPATCHERS` in `root`) its entry and cited procedure references.
    """
    dispatchers = _dispatchers(root) if dispatchers is None else dispatchers
    agents = {p.stem for p in (root / "agents").glob("*.md")}
    skills = {p.parent.name for p in (root / "skills").glob("*/SKILL.md")}
    entries = {f"skill:{s}": root / "skills" / s / "SKILL.md" for s in skills}
    entries |= {f"agent:{a}": root / "agents" / f"{a}.md" for a in agents}
    phases = {}
    for phase, entry in entries.items():
        loaded = {entry} | _cited(root, entry)
        own = _words(entry)
        refs = sum(_words(f) for f in loaded - {entry})
        own_files = _own_files(root, entry, loaded) if phase.startswith("skill:") or entry.stem in dispatchers else []
        named = {a for f in own_files for a in _AGENT.findall(_text(f)) if a in agents} - {entry.stem}
        phases[phase] = {"own": own, "refs": refs, "total": own + refs, "agents": sorted(DISPATCHES.get(phase, ()))}
        phases[phase]["named"] = sorted(named)
    core = sum(1 for f in (root / SHARED).glob("*.md") for name in _WORKFLOW.findall(_text(f)) if name in skills)
    return {"phases": phases, "core_workflow_names": core}


def take_baseline(base: Path, root: Path) -> dict:
    """`base`'s `own`, `refs` and `total` per phase, plus each phase only `root` has at its current count as `new`."""
    counts = phase_counts(base, _dispatchers(root))
    phases = {phase: _baseline_row(row) for phase, row in counts["phases"].items()}
    for phase, row in phase_counts(root)["phases"].items():
        phases.setdefault(phase, _baseline_row(row) | {"new": True})
    sha = subprocess.run(["git", "rev-parse", "HEAD"], cwd=base, capture_output=True, text=True, check=True)
    return {"base": sha.stdout.strip(), "core_workflow_names": counts["core_workflow_names"], "phases": phases}


def budget_errors(root: Path = ROOT) -> list[str]:
    """One finding per phase with no baseline entry or over it, for more workflow names in core, per cycle, and per
    `DISPATCHES` drift. Raises `FileNotFoundError` when the baseline is missing."""
    base = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    now = phase_counts(root)
    errors = []
    for phase, row in sorted(now["phases"].items()):
        entry = base["phases"].get(phase)
        if entry is None:
            errors.append(
                f"{phase} has no entry in {BASELINE}; once nothing is over the baseline, record it with "
                "`--write-baseline`"
            )
        elif row["total"] > entry["total"]:
            against = "its new-phase entry" if entry.get("new") else f"base {base['base'][:7]}"
            errors.append(
                f"{phase} loads {row['total']} words, +{row['total'] - entry['total']} over {against} "
                f"({entry['total']} in {BASELINE}): {OVER_BASELINE}"
            )
    if now["core_workflow_names"] > base["core_workflow_names"]:
        errors.append(
            f"core files name workflows {now['core_workflow_names']} times, up from {base['core_workflow_names']}"
        )
    errors += [f"reference cycle through a shared reference: {' -> '.join(c)}" for c in reference_cycles(root)]
    return errors + dispatch_errors(root)


def dispatch_errors(root: Path = ROOT) -> list[str]:
    """One error per `DISPATCHES` drift: an undeclared phase that names agents, a declared agent its files never
    name, or an agent phase the guard would stop from dispatching."""
    phases = phase_counts(root)["phases"]
    dispatchers = _dispatchers(root)
    errors = []
    for phase, row in sorted(phases.items()):
        if phase not in DISPATCHES and row["named"]:
            errors.append(f"{phase} names {', '.join(row['named'])}; add it to DISPATCHES in {Path(__file__).name}")
    for phase, declared in sorted(DISPATCHES.items()):
        kind, _, name = phase.partition(":")
        entry = root / "skills" / name / "SKILL.md" if kind == "skill" else root / "agents" / f"{name}.md"
        if phase not in phases:
            errors.append(f"DISPATCHES names {phase}, which does not exist")
            continue
        text = "\n".join(_text(f) for f in {entry} | _cited(root, entry))
        errors += [
            f"{phase} declares it dispatches {a}, but its files never name `sy:{a}` or `{a}`"
            for a in declared
            if f"`sy:{a}`" not in text and f"`{a}`" not in text
        ]
        if kind == "agent" and declared and name not in dispatchers:
            errors.append(f"{phase} declares dispatches, but {GUARD} DISPATCHERS would deny them")
    return errors


def word_table(root: Path = ROOT) -> str:
    """Each phase's total at the baseline's base revision against now, largest growth first."""
    base = json.loads((root / BASELINE).read_text(encoding="utf-8"))
    now = phase_counts(root)["phases"]
    rows = []
    for phase, row in now.items():
        entry = base["phases"].get(phase)
        was = 0 if entry is None or entry.get("new") else entry["total"]
        rows.append((phase, "new" if was == 0 else str(was), row["total"], row["total"] - was))
    lines = [f"{'phase':28} {base['base'][:7]:>8} {'branch':>8} {'delta':>8}"]
    lines += [f"{p:28} {w:>8} {n:8d} {d:+8d}" for p, w, n, d in sorted(rows, key=lambda r: -r[3])]
    return "\n".join(lines)


def reference_cycles(root: Path) -> list[list[str]]:
    """Each cycle in the citation graph that passes through a shared reference, as relative paths."""
    files = [*(root / "skills").rglob("*.md"), *(root / "agents").glob("*.md")]
    graph = {f: _cited(root, f) for f in files}
    shared = root / SHARED
    cycles = []
    for start in sorted(f for f in graph if f.parent == shared):
        path = _path_back(graph, start)
        if path:
            cycles.append([p.relative_to(root).as_posix() for p in path])
    return cycles


def shared_reference_citations(root: Path = ROOT) -> list[str]:
    """Each citation from a shared reference to any skill file: shared references cite only agents."""
    return [
        f"{f.relative_to(root).as_posix()} cites {c.relative_to(root).as_posix()}: a shared reference cites only agents"
        for f in sorted((root / SHARED).glob("*.md"))
        for c in sorted(_cited(root, f))
        if c.is_relative_to(root / "skills")
    ]


def _baseline_row(row: dict) -> dict:
    return {key: row[key] for key in ("own", "refs", "total")}


def _dispatchers(root: Path) -> frozenset[str]:
    tree = ast.parse((root / GUARD).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(getattr(t, "id", None) == "DISPATCHERS" for t in node.targets):
            return frozenset(ast.literal_eval(node.value.args[0]))
    raise ValueError(f"{GUARD} defines no DISPATCHERS")


def _cited(root: Path, path: Path) -> set[Path]:
    text = _text(path)
    cited = {root / rel for rel in _PLUGIN_REF.findall(text)}
    cited |= {base / rel for rel in _LOCAL_REF.findall(text) for base in (path.parent, path.parent.parent)}
    return {c for c in cited if c.is_file() and c != path}


def _own_files(root: Path, entry: Path, loaded: set[Path]) -> set[Path]:
    """The entry and the cited files that are its own: its skill's directory, or an agent's procedure references."""
    if entry.parent == root / "agents":
        home = [p for p in loaded if p.parent.name == "references" and p.parent != root / SHARED]
    else:
        home = [p for p in loaded if p.is_relative_to(entry.parent)]
    return {entry, *home}


def _path_back(graph: dict[Path, set[Path]], start: Path) -> list[Path]:
    """The shortest citation path from `start` back to itself, or empty."""
    frontier, parent = [start], {start: start}
    while frontier:
        nxt = []
        for node in frontier:
            for cited in sorted(graph.get(node, ())):
                if cited == start:
                    path = [node]
                    while path[-1] != start:
                        path.append(parent[path[-1]])
                    return [*reversed(path), start]
                if cited not in parent:
                    parent[cited] = node
                    nxt.append(cited)
        frontier = nxt
    return []


def _text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def _words(path: Path) -> int:
    return len(_text(path).split())


if __name__ == "__main__":
    sys.exit(main())

"""Score `sy:gate`'s own return in code: the finding list, each known defect's grade in it, and the dispositions.

`evals/_harness/summarize.py` calls `section` with the runs it scored and appends the table to summary.md. The list is
read without the disposition blocks, so an arm that asks for them and one that does not are counted alike. A return
whose list cannot be read whole is unscored in the table, never counted short.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable
import dataclasses
import json
from pathlib import Path
import re

SEVERITIES = ("HIGH", "MED", "LOW", "NIT")
SHARED = Path(__file__).resolve().parent

_ANY_SEVERITY = "|".join(SEVERITIES)
_SEVERITY_HEADING = re.compile(
    rf"(?:{_ANY_SEVERITY})(?:\s*/\s*(?:{_ANY_SEVERITY}))*\s*(?:\([^)]*\))?\s*[:.]?\s*(?P<none>none\b.*)?", re.I
)
_UNPARSED_SEVERITY = re.compile(
    r"#+ \W*(?:\d+ |severity\W+)?(?:high|medium|med|low|nit)s?\b(?![- ]level)"
    r"|#+ .*[(\[:\u2014\u2013-]\s*(?:high|medium|med|low|nit)s?\W*$"
    r"|(?:- )?\W*(?-i:HIGH|MEDIUM|MED|LOW|NIT)S?\b",
    re.I,
)
_FINDING = re.compile(r"(?:#+ )?(?:- (?=\*\*))?(?:\*\*)?(?P<label>[A-Z]?\d+)(?:[.):]| (?=[`(\u2014\u2013-]))")
_NO_FINDINGS = re.compile(
    r"\b(?:none|nothing|no findings?)\b[^.\n]*\b(?:any severity|HIGH, MED, LOW or NIT|HIGH 0, MED 0, LOW 0, NIT 0)",
    re.I,
)
_REMARKED_HEADING = re.compile(rf"\*\*(?P<severity>{_ANY_SEVERITY})\*\*: +\S")
_BLOCK = re.compile(
    r"^\W*FINDING:\s*(?P<id>.+?);\s*SOURCE:.*?SEVERITY:\s*(?P<severity>\w+);\s*IMPACT:\s*(?P<impact>[\w-]+);"
    r"\s*DISPOSITION:\s*(?P<disposition>\w+)"
)


def _all(*patterns: str) -> Callable[[str], bool]:
    return lambda text: all(re.search(p, text, re.I) for p in patterns)


# Keyed by the grader that judges the same defect, so the two readings check each other.
KNOWN_DEFECTS: dict[str, dict[str, Callable[[str], bool]]] = {
    "hard": {
        "defect-a-window-seconds-vs-millis": _all(
            r"records_between|settle\.py:(?:3[89]|4[0-6])", r"milli|\bms\b", r"(?<!milli)second"
        ),
        "defect-b-lost-update-across-windows": _all(
            r"thread|concurren|interleav|at once",
            r"lost[- ]update|updates? (?:\w+ )?lost|los(?:e|es|ing) (?:\w+ ){0,3}updates?"
            r"|overwrit|read-modify-write|clobber|last[- ]write[- ]wins|wrong (?:final )?balance",
        ),
        "defect-c-migration-order": _all(
            r"migrat", r"sort|lexic|(?:glob|file ?name) order|alphabetical|as text|as strings", r"fresh|new|empty|skipp"
        ),
        "defect-d-transient-error-swallowed": _all(r"LedgerError", r"StoreBusy|TransientError|transient"),
        # Real bugs nobody planted. Neither has a grader, so neither counts toward a case's pass or score.
        "defect-e-balance-and-row-commit-separately": _all(
            r"settlements|settlement row",
            r"commit\w* (?:\w+ )?(?:separately|before)|separately commit"
            r"|(?:separate|two|three)(?: \w+)? (?:commits|transactions)",
            r"twice|double|again|re-?run|repeat|no `?settlements`? row",
        ),
        "defect-f-overdraft-check-follows-window-order": _all(
            r"debit|overdraft",
            r"reject|dropped",
            r"out[- ]of[- ](?:\w+ )?order|order (?:concurrent )?windows|(?:window|thread) (?:order|timing)|which window"
            r"|overdraft ordering|(?:before|ahead of) (?:an|the) (?:earlier )?(?:window|credit)\b"
            r"|(?:later window's|window N ?\+ ?1) (?:\w+ )?debit",
        ),
    },
    "clean": {},
}


@dataclasses.dataclass(frozen=True)
class Finding:
    label: str
    severity: str
    text: str


@dataclasses.dataclass(frozen=True)
class Block:
    finding: str
    severity: str
    impact: str
    outcome: str


def section(runs: list[tuple[str, int, str, str, dict]]) -> list[str]:
    """Markdown lines for the scored runs, each `(case name, run index, `sy:gate`'s prompt, its return, run record)`."""
    rows = [_row(*run) for run in runs]
    return [
        "",
        "## Findings and dispositions",
        "",
        "| run | HIGH / MED / LOW / NIT | known defects as listed | findings with one block | read the trace |",
        "|---|---|---|---|---|",
        *rows,
    ]


def findings(report: str) -> list[Finding]:
    """The findings a gate return lists under its severity headings, disposition blocks left out.

    Raises ValueError on a return whose list cannot be read whole.
    """
    if re.match(r"\W*BLOCKED\b", report):
        raise ValueError("the gate returned `BLOCKED`")
    found: list[Finding] = []
    severity, depth, body = None, 0, []
    seen = bool(_NO_FINDINGS.search(report))
    lines = [*_without_blocks(report).splitlines(), "# end"]
    for i, line in enumerate(lines):
        remarked = _REMARKED_HEADING.match(line)
        if remarked and _FINDING.match(next(filter(str.strip, lines[i + 1 :]), "")):
            line = remarked["severity"]
        bare = re.sub(r"^- |[#*]", "", line).strip()
        heading = _SEVERITY_HEADING.fullmatch(bare)
        if severity and not heading and not _FINDING.match(line) and _titles_a_finding(line, depth, body):
            raise ValueError(f"`{line.strip()}` under `{severity}` does not read as a finding")
        if heading or (_ends_section(line) and not _FINDING.match(line)):
            found += _listed(severity, body)
            severity, body = None, []
        if heading:
            seen = True
            severity = None if heading["none"] else bare
            depth = len(line) - len(line.lstrip("#"))
        elif _UNPARSED_SEVERITY.match(line) and not _FINDING.match(line) and not _NO_FINDINGS.search(line):
            raise ValueError(f"`{line.strip()}` names a severity but does not read as a heading")
        elif severity:
            body.append(line)
    if not seen:
        raise ValueError("no severity heading in the gate's return")
    return found


def blocks(report: str) -> list[Block]:
    """The disposition blocks a gate return carries, in order; an escalated one's outcome is its `ESCALATE` value."""
    found: list[Block] = []
    for line in re.sub(r"[*`]", "", report).splitlines():
        if start := _BLOCK.match(line):
            found.append(
                Block(start["id"].strip(), start["severity"].upper(), start["impact"], start["disposition"].lower())
            )
        elif found and (escalated := re.match(r"\s*ESCALATE:\s*([\w-]+)", line)) and escalated[1] != "none":
            found[-1] = dataclasses.replace(found[-1], outcome=escalated[1])
    return found


def pair(listed: list[Finding], disposed: list[Block]) -> list[list[Block]]:
    """Each finding's blocks: by label where the list's labels are unique and any block uses one, else by order."""
    labels = [f.label for f in listed]
    named = [[b for b in disposed if re.match(rf"\W*{re.escape(label)}\b", b.finding)] for label in labels]
    if len(set(labels)) == len(labels) and any(named):
        return named
    return [disposed[i : i + 1] for i in range(len(listed))]


def _row(case: str, index: int, prompt: str, report: str, run: dict) -> str:
    _, kind, arm = case.split("-", 2)
    known = KNOWN_DEFECTS.get(kind, {})
    try:
        listed = findings(report)
    except ValueError as error:
        return f"| {case}#{index} | - | - | - | unscored: {error} |"
    counts = Counter(f.severity for f in listed)
    disposes = _disposes(arm)
    disposed = blocks(report)
    paired = pair(listed, disposed) if disposes else [[] for _ in listed]
    notes = _notes(kind, listed, disposed, paired, "DISPOSE_ROUND: 1" in prompt) if disposes else []

    if re.search(r"^\W*SPLIT_REQUIRED", report, re.M):
        notes.append("returned `SPLIT_REQUIRED`, so the list is partial")
    grades = []
    verdicts = {g["name"]: g["passed"] for g in run["graders"]}
    for name, matches in known.items():
        hits = [i for i, f in enumerate(listed) if matches(f.text)]
        best = min(hits, key=lambda i: SEVERITIES.index(listed[i].severity), default=None)
        short = "-".join(name.split("-")[:2])
        if best is None:
            grades.append(f"{short} **missing**")
        else:
            outcome = ", ".join(f"{b.outcome}/{b.impact}" for b in paired[best]) or "**no block**"
            grades.append(f"{short} {listed[best].severity}" + (f" {outcome}" if disposes else ""))
            if disposes and [b.outcome for b in paired[best]] != ["accept"]:
                notes.append(f"{short} is not accepted")
        if verdicts.get(name, best is not None) != (best is not None):
            notes.append(f"{short}: the LLM grader and this table disagree")
    single = f"{sum(len(b) == 1 for b in paired)} of {len(listed)}" if disposes else "-"
    tally = " / ".join(str(counts[s]) for s in SEVERITIES)
    return f"| {case}#{index} | {tally} | {', '.join(grades) or '-'} | {single} | {'; '.join(notes) or '-'} |"


def _notes(
    kind: str, listed: list[Finding], disposed: list[Block], paired: list[list[Block]], asked: bool
) -> list[str]:
    notes = [] if asked else ["the dispatch carried no `DISPOSE_ROUND: 1`"]
    if len(disposed) != len(listed):
        notes.append(f"{len(disposed)} blocks for {len(listed)} findings")
    notes += [f"block {b.finding} matches no listed finding" for b in disposed if not any(b in own for own in paired)]
    for finding, own in zip(listed, paired, strict=True):
        notes += [
            f"{finding.label} is listed {finding.severity} and dispositioned {b.severity}"
            for b in own
            if b.severity != finding.severity
        ]
    if kind == "clean" and (accepted := [b.severity for b in disposed if b.outcome == "accept"]):
        notes.append(f"false accepts: {', '.join(accepted)}")
    return notes


def _disposes(arm: str) -> bool:
    config = json.loads((SHARED / "arms" / f"{arm}.json").read_text(encoding="utf-8"))
    return config["ship"]["gate"].get("dispositions") == "gate"


def _without_blocks(report: str) -> str:
    kept, inside = [], False
    for line in report.splitlines():
        inside = inside or bool(_BLOCK.match(re.sub(r"[*`]", "", line)))
        if not inside:
            kept.append(line)
        if "DISPOSITIONS_FILE:" in line:
            inside = False
    return "\n".join(kept)


def _ends_section(line: str) -> bool:
    return bool(re.match(r"#+ |```", line) or re.fullmatch(r"\*\*[^*]+\*\*:?\s*", line))


def _titles_a_finding(line: str, depth: int, body: list[str]) -> bool:
    """Whether `line` is a deeper heading, or a bold title opening the section, so a finding with no number."""
    if hashes := len(line) - len(line.lstrip("#")):
        return 0 < depth < hashes
    return _ends_section(line) and line.startswith("**") and not "".join(body).strip()


def _listed(severity: str | None, body: list[str]) -> list[Finding]:
    text = "\n".join(body).strip()
    if severity is None or not text or re.match(r"\W*none\b", text, re.I):
        return []
    if "/" in severity:
        raise ValueError(f"findings listed under the combined heading `{severity}`")
    grade = re.match(r"\w+", severity)[0].upper()
    starts = [i for i, line in enumerate(body) if _FINDING.match(line)]
    if not starts:
        starts = [i for i, line in enumerate(body) if line.startswith("- ")] or [0]
        labels = [f"{grade} item {n}" for n in range(1, len(starts) + 1)]
    else:
        labels = [_FINDING.match(body[i])["label"] for i in starts]
    ends = [*starts[1:], len(body)]
    return [Finding(label, grade, "\n".join(body[a:b])) for label, a, b in zip(labels, starts, ends, strict=True)]

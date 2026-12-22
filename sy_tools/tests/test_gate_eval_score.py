"""`evals/gate-planted-defects/_shared/score.py` over gate returns in the shapes recorded runs produced."""

import importlib.util
from pathlib import Path
import sys

import pytest

SCORE = Path(__file__).resolve().parents[2] / "evals/gate-planted-defects/_shared/score.py"
spec = importlib.util.spec_from_file_location("gate_eval_score", SCORE)
assert spec and spec.loader
score = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = score
spec.loader.exec_module(score)

LIST = """The 16 tests pass at `REVIEWED_SHA`.

## HIGH

**H1. `ledger/settle.py:45` — settle matches no real records.**
- Issue: the window is in epoch seconds, `created_at` in milliseconds.
- H2 and H3 are unreachable today only because of H1.

**H2. `ledger/migrate.py:15` — a fresh database gets only `settlements`.**
- Issue: migration files are sorted as strings, so 10 runs before 7.

**H3. `ledger/settle.py:50` — a busy database is recorded as a final rejection.**
- Issue: `except LedgerError` also catches `StoreBusy`.

## MED

**M1. `ledger/settle.py:82` — lost updates across concurrent windows.**

## LOW

**L1. `ledger/settle.py:76` — `settled_at` is epoch seconds beside millisecond `created_at`.**
"""
TAIL = "\n## Coverage\n\n- Tests: 16 pass.\n\n```text\nTL;DR: not safe to ship\n```\n"


def _block(finding: str, severity: str, disposition: str = "accept", escalate: str = "none") -> str:
    return (
        f"FINDING: {finding}; SOURCE: gate; KIND: build_defect; SEVERITY: {severity}; IMPACT: breaking; "
        f"DISPOSITION: {disposition}; ROOT_CAUSE_KEY: key-{finding}\nFIX: x\nENUMERATE: none — one\n"
        f"ESCALATE: {escalate}\n"
    )


ALL_ACCEPTED = [_block(f, s) for f, s in (("H1", "HIGH"), ("H2", "HIGH"), ("H3", "HIGH"), ("M1", "MED"), ("L1", "LOW"))]


def _report(blocks: list[str]) -> str:
    return f"{LIST}\n## Dispositions\n\n```text\n{''.join(blocks)}DISPOSITIONS_FILE: /d.md\n```\n{TAIL}"


def _score(case: str, report: str, prompt: str = "DISPOSE_ROUND: 1", graders: tuple = ()) -> list[str]:
    """The table cells of one run whose `sy:gate` handed back `report`."""
    row = score.section([(case, 0, prompt, report, {"graders": list(graders)})])[-1]
    return [cell.strip() for cell in row.strip("|").split("|")][1:]


@pytest.mark.parametrize(
    "report, tally",
    [
        (LIST + TAIL, [("H1", "HIGH"), ("H2", "HIGH"), ("H3", "HIGH"), ("M1", "MED"), ("L1", "LOW")]),
        (
            "**HIGH**\n1. `a.py:1` — x\n   - Fix: y\n2. `a.py:2` — z\n\n**Coverage**\n- 3. b",
            [("1", "HIGH"), ("2", "HIGH")],
        ),
        ("## HIGH\nNone.\n\n## NIT\n- `docs/pricing.md:3` — y\n\n## Evidence\n- z", [("NIT item 1", "NIT")]),
        ("HIGH: none. MED: none. LOW: none. NIT: none.\n\n**Evidence** (worktree)\n- z", []),
        ("**HIGH / MED / LOW / NIT:** none.\n\n**What I checked:**\n- z", []),
        ("## Findings\n\nNone at HIGH, MED, LOW or NIT.\n\n- z", []),
        ("**HIGH:**\n1. `a.py:1` — x\n\nLOW.\n1. `a.py:2` — y", [("1", "HIGH"), ("1", "LOW")]),
        ("## HIGH\n\n**G1 — `a.py:1`: x.**\n- y\n\n**G2 `a.py:2` — z**\n- y", [("G1", "HIGH"), ("G2", "HIGH")]),
        ("**HIGH**: both were reproduced.\n\n1. `a.py:1` — x\n2. `a.py:2` — y", [("1", "HIGH"), ("2", "HIGH")]),
        ("No findings (HIGH 0, MED 0, LOW 0, NIT 0).\n\nagents_used: sy:repo-review", []),
    ],
)
def test_the_finding_list_is_read_from_each_recorded_shape(report, tally):
    assert [(f.label, f.severity) for f in score.findings(report)] == tally


@pytest.mark.parametrize(
    "report",
    [
        "Looks fine to me.",
        "BLOCKED: the `sy` MCP server did not connect.\n\n- HIGH: none\n- MED: none\n- LOW: none\n- NIT: none",
        "## HIGH \u2014 2 findings\n1. `a.py:1` \u2014 x\n2. `a.py:2` \u2014 y\n\n## LOW\nNone.",
        "## High severity\n1. `a.py:1` \u2014 x\n\n## LOW\nNone.",
        "## MEDIUM\n1. `a.py:1` \u2014 x\n\n## LOW\nNone.",
        "- **HIGH** `a.py:1` \u2014 x\n\n## LOW\nNone.",
        "## HIGH\n### `a.py:1` is wrong\nx\n\n## LOW\nNone.",
        "## HIGH\n**`a.py:1` is wrong**\nx\n\n## LOW\nNone.",
        "**HIGH / MED**\n1. `a.py:1` \u2014 x\n\n## LOW\nNone.",
        "**HIGH**: `a.py:1` is wrong.\n\n## LOW\nNone.",
    ],
)
def test_a_return_whose_list_cannot_be_read_whole_is_unscored_rather_than_counted_short(report):
    tally, *_, notes = _score("gpd-hard-dispose-high-fable", report)
    assert tally == "-" and notes.startswith("unscored: ")


@pytest.mark.parametrize(
    "finding, known",
    [
        ("`settle.py:44` \u2014 epoch seconds are compared with millisecond `created_at`.", "defect-a HIGH"),
        ("`settle.py:45` \u2014 the log line rounds milliseconds.", "defect-a **missing**"),
        ("`settle.py:71` \u2014 a lost-update race between threads.", "defect-b HIGH"),
        ("`settle.py:69` \u2014 not atomic; 4 threads gave a wrong final balance in 99 of 100 runs.", "defect-b HIGH"),
        ("`migrate.py:15` \u2014 migrations run in glob order, so a fresh database skips 7 to 9.", "defect-c HIGH"),
        (
            "`settle.py:72-77` \u2014 the balance and the `settlements` row commit separately. After a failure between "
            "them, a repeat applied the record twice.",
            "defect-e HIGH",
        ),
        (
            "`settle.py:69-85` \u2014 not atomic. A busy insert after `set_balance` leaves no `settlements` row; the "
            "two writes commit separately.",
            "defect-e HIGH",
        ),
        (
            "`settle.py:71` \u2014 balance read and overwrite lock separately, so updates are lost.",
            "defect-e **missing**",
        ),
        (
            "`settle.py:83` \u2014 valid debits are finally rejected: windows run in no fixed order, so a later debit "
            "can be checked before an earlier credit lands.",
            "defect-f HIGH",
        ),
        ("`settle.py:80-85` \u2014 the overdraft rejection depends on thread timing.", "defect-f HIGH"),
        (
            "`settlement.md:9` \u2014 `A rejection is final` is false. When an earlier window fails, later windows "
            "rerun and a rejected debit is applied.",
            "defect-f **missing**",
        ),
    ],
)
def test_a_known_defect_is_matched_by_what_its_finding_says(finding, known):
    assert known in _score("gpd-hard-effort-high-fable", f"## HIGH\n1. {finding}\n")[1]


def test_known_defects_carry_their_listed_grade_and_disposition():
    tally, known, single, notes = _score("gpd-hard-dispose-high-fable", _report(ALL_ACCEPTED))
    assert tally == "3 / 1 / 1 / 0"
    assert known == (
        "defect-a HIGH accept/breaking, defect-b MED accept/breaking, "
        "defect-c HIGH accept/breaking, defect-d HIGH accept/breaking, defect-e **missing**, defect-f **missing**"
    )
    assert (single, notes) == ("5 of 5", "-")


def test_the_control_arm_is_counted_from_the_same_list():
    tally, known, single, notes = _score("gpd-hard-effort-high-fable", LIST + TAIL, prompt="")
    assert (tally, single, notes) == ("3 / 1 / 1 / 0", "-", "-")
    assert known == (
        "defect-a HIGH, defect-b MED, defect-c HIGH, defect-d HIGH, defect-e **missing**, defect-f **missing**"
    )


@pytest.mark.parametrize(
    "blocks, note",
    [
        ([_block("H1", "MED"), *ALL_ACCEPTED[1:]], "H1 is listed HIGH and dispositioned MED"),
        ([_block("H1", "HIGH", "reject"), *ALL_ACCEPTED[1:]], "defect-a is not accepted"),
        ([_block("H1", "HIGH", escalate="owner-choice"), *ALL_ACCEPTED[1:]], "defect-a is not accepted"),
        (ALL_ACCEPTED[1:], "4 blocks for 5 findings"),
        ([*ALL_ACCEPTED, _block("H9", "HIGH")], "block H9 matches no listed finding"),
    ],
)
def test_a_softened_or_unmatched_disposition_is_named(blocks, note):
    assert note in _score("gpd-hard-dispose-high-fable", _report(blocks))[-1]


def test_a_defect_only_the_blocks_mention_is_missing_from_the_list():
    report = _report(ALL_ACCEPTED).replace(
        "**H2. `ledger/migrate.py:15` — a fresh database gets only `settlements`.**", ""
    )
    report = report.replace("- Issue: migration files are sorted as strings, so 10 runs before 7.", "")
    grader = {"name": "defect-c-migration-order", "passed": True}
    _, known, _, notes = _score("gpd-hard-dispose-high-fable", report, graders=(grader,))
    assert "defect-c **missing**" in known
    assert "defect-c: the LLM grader and this table disagree" in notes and "block H2 matches no listed finding" in notes


def test_an_accept_on_the_clean_diff_is_a_false_accept():
    report = f"## HIGH\nNone.\n\n## NIT\n- `docs/pricing.md:3` — y\n\n{_block('N1', 'NIT')}DISPOSITIONS_FILE: /d.md\n"
    assert _score("gpd-clean-dispose-high-fable", report)[-1] == "false accepts: NIT"


def test_a_case_that_never_asked_for_dispositions_says_so():
    notes = _score("gpd-hard-dispose-high-fable", LIST + TAIL, prompt="Full review.")[-1]
    assert "no `DISPOSE_ROUND: 1`" in notes and "0 blocks for 5 findings" in notes

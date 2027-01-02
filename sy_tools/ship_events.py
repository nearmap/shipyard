"""Event verbs over a `/sy:ship` run's state: one GATE round, and one phase dispatch or return.

Each verb takes the loaded state mapping, returns the fields to write, and logs any transition the
contract forbids into `transition_log` rather than refusing it, so a state file stays readable by a
build that predates these verbs. The derived facts a GATE worker used to work out from prose (budget,
recurrences, whether another review is due, the head it covers) come back from `derive`.
"""

from __future__ import annotations

from collections import Counter
from datetime import UTC, datetime
import re
from typing import Any, NamedTuple

from . import run_state

PHASES = ("START", "BUILD", "GATE")
RULINGS = {
    "accept": "accepted",
    "accepted": "accepted",
    "reject": "rejected",
    "rejected": "rejected",
    "defer": "deferred",
    "deferred": "deferred",
    "escalated": "escalated",
}
"""Each ruling word a caller sends or an older build stored, and the word the log holds for it."""
ACCEPTS = ("accepted", "deferred")  # a tuple: a hand-written log may hold a ruling that has no hash
NOT_GIVEN = "none"
LABELS = ("source", "kind", "severity", "impact", "disposition", "root_cause_key")
"""The labels of a finding that a file of rulings prints as `NOT_GIVEN` when nobody gave them."""
FINISHED = "the round is finished, so leave them as they are"
ISSUE_LIMIT = 300
LOST_SHOWN = 10
RECURRENCE = "recurrence"
"""The `reason` on a row that an older build deferred by itself, when two earlier rounds had accepted its key."""
IMPACTS = ("serious", "wrong-instruction", "non-breaking")
"""What a finding's harm is, which decides how its fix is reviewed. `_impact` reads any other word."""
BREAKING = frozenset({"breaking", "serious", "wrong-instruction"})
"""The words of a finding that is not `non-breaking`, with the one that older builds stored."""
NEXT_ROUND_CAUSES = frozenset({"gate-finding", "ci-fix", "automated-reviewer", "human-thread", "drift", "rebase"})
ROUND_KEYS = ("reviewed_sha", "verdict", "findings")
SOURCES = frozenset({"gate", "repo-review", "automated-reviewer", "human"})
KINDS = frozenset({"spec_gap", "build_defect", "taste"})
FINDING_VOCABULARIES = {"source": SOURCES, "kind": KINDS, "disposition": frozenset(RULINGS.values())}
RULES = {
    "SHIP-S01": "A GATE round entry carries reviewed_sha, verdict, and findings or, beside it, files of rulings.",
    "SHIP-S02": "A GATE round is recorded only while phase_active is GATE, or, for a bounded fix's own pass, while it "
    "is null and the run has a covered_sha that is not the head of the pass.",
    "SHIP-S03": "gate_rounds_total equals the number of logged rounds.",
    "SHIP-S04": "gate_round_log is an append-only list of mappings; no write shrinks or rewrites it.",
    "SHIP-S05": "A logged round is finished once, with next_round_causes from the fixed vocabulary.",
    "SHIP-S06": "Every write to the state file after this seed goes through `ship_state_update` or a state verb",
    "SHIP-S07": "one `ship_state_update` writes `bail` as the whole mapping, never only into `phase_checkpoint`",
    "SHIP-S08": "Late findings join the last logged round only before it is finished.",
    "SHIP-S09": "A change to an event-owned field inside the `fields` of ship_state_update is refused, whatever the "
    "verb.",
    "SHIP-S10": "Each finding names its source, kind and disposition from the fixed vocabularies.",
    "SHIP-P01": "phase_active holds START, BUILD, GATE or null.",
    "SHIP-P02": "A phase is dispatched only once the previous dispatch has returned.",
    "SHIP-P03": "A return clears the phase that was dispatched.",
    "SHIP-P04": "`phase_active` is the parent's own, never a worker's",
    "SHIP-G01": "At `budget.left` `0` the pass does not start: return `needs-decision` tagged "
    "`reason: max_gate_rounds`",
    "SHIP-G02": "A non-empty `breaking_recurrences` while `round_open` — a serious finding "
    "whose key two earlier rounds accepted, whatever triage's disposition — returns `needs-decision` "
    "tagged `reason: breaking_recurrence`",
    "SHIP-G03": "a finding exposing a plan-contract problem, or one the delegate returned tagged "
    "`ESCALATE: plan-contract`, returns `needs-decision` tagged `reason: plan_contract` rather than converging "
    "over it",
    "SHIP-G04": "While `stacked_on_pr` is set, at each new review scope and at least once per fix round, read the "
    "blocker PR's `state`: `CLOSED` → `bail-to-spec`",
    "SHIP-G05": "As soon as `sy:gate`'s verdict and `sy:gate-triage`'s dispositions are in hand, before any fix "
    "dispatch or promote, the pass records itself with one `ship_gate_round` call carrying `entry`",
    "SHIP-G06": "Merge it into the build branch only when the PR's merge state reports `CONFLICTING` or `BEHIND`",
}
PROSE_ONLY = frozenset(
    {"SHIP-S06", "SHIP-S07", "SHIP-P04", "SHIP-G01", "SHIP-G02", "SHIP-G03", "SHIP-G04", "SHIP-G05", "SHIP-G06"}
)
"""Rules no verb can observe from the state it is handed; the skills cite them and the workers keep them."""


class RulingsFile(NamedTuple):
    """A file of rulings as `rulings.read` gives it. `write` is the id of its one save, so a file is counted once."""

    path: str
    write: str
    reviewed_sha: str
    rows: list[dict[str, Any]]


class EventOwnedWrite(ValueError):
    """A `ship_state_update` whose `fields` would change a field that only an event verb or `deviations` writes."""


class MalformedField(ValueError):
    """Input a resume or the round count could not use, refused whole: a `ship_state_update` write whose
    `pending_question` a resume could not re-ask or with `deviations` inside `fields`, a GATE round entry missing one
    of `ROUND_KEYS` or with non-list `findings` or a malformed finding, a deferral of a breaking finding, a `fixed_sha`
    that is no full commit SHA, or a second finish whose `human_thread_fix`, `next_round_causes` or `fixed_sha` is not
    the one that the round holds."""


EVENT_OWNED = {
    "accepted_deviations": "the `deviations` parameter of ship_state_update",
    "gate_round_log": "ship_gate_round",
    "gate_rounds_total": "ship_gate_round",
    "phase_active": "ship_phase",
    "reviewed_sha": "ship_gate_round",
    "transition_log": "ship_gate_round or ship_phase",
    "worker_returns": "ship_phase",
    "worker_runs": "worker_launch, worker_result or ship_phase",
}
"""Fields that `ship_state_update` refuses to change through `fields`, and what writes each."""


def not_given(label: object) -> bool:
    """Whether a label is the word that stands for one nobody gave."""
    return isinstance(label, str) and label.strip().casefold() == NOT_GIVEN


def as_logged(finding: dict[str, Any]) -> dict[str, Any]:
    """`finding` in the form the round log holds: its ruling as one of `RULINGS`' values, its issue on one line.

    A label given as `none` is one that nobody gave, so it is null. A finding with no ruling whose `escalate` names a
    reason is `escalated`. Any other word stays as it is. A reader passes stored findings through here too, because an
    older build logged them as they were sent.
    """
    logged = {k: None if k in LABELS and not_given(v) else v for k, v in finding.items()}
    ruling = logged.get("disposition")
    if not ruling and finding.get("escalate") and not not_given(finding["escalate"]):
        logged["disposition"] = "escalated"
    elif isinstance(ruling, str):
        logged["disposition"] = RULINGS.get(ruling, ruling)
    if finding.get("issue") is not None:
        line = " ".join(str(finding["issue"]).split())
        logged["issue"] = line if len(line) <= ISSUE_LIMIT else line[: ISSUE_LIMIT - 1].rstrip() + "…"
    return logged


def record_round(
    state: dict[str, Any],
    entry: dict[str, Any],
    phase_checkpoint: dict[str, Any] | None,
    standards_reviewed_sha: str | None,
    files: list[RulingsFile] | None = None,
    deferring: bool = False,
) -> dict[str, Any]:
    """Fields for one GATE pass: its log entry appended, `gate_rounds_total` bumped and `reviewed_sha` set to its head
    in the same write.

    When the last round is one `open_round` opened for the same `reviewed_sha` and nothing has finished it,
    the entry fills that round in instead, so the worker's record and the hook's never count one pass twice. Findings
    that came late to that round stay, after the entry's.
    `terminal_pass` is stamped from the log as it stands when the round is opened. An `entry` can only take it back,
    with `terminal_pass: false`, for a pass that something from outside the loop made an ordinary one. The round keeps
    the run's `plan_version`, and one that was opened under another version is an ordinary pass.
    Findings are recorded `as_logged`. A re-send of the last recorded, unfinished round, equal in that form on
    every `ROUND_KEYS` value, returns no fields, unless it takes the terminal stamp back.
    With `files`, the entry has no findings of its own. A file belongs to one round. So the last round is known again by
    its SHA and its files, whatever the verdict says: while it is open, a file it lacks joins it; once it is finished,
    nothing changes. `deferring` says that the rows of `files` carry the caller's deferrals, which replace those in the
    round. A file that another round has raises `MalformedField`.
    An entry missing one of `ROUND_KEYS`, whose `findings` is not a list, or that defers a breaking finding raises
    `MalformedField`.
    A None `phase_checkpoint` or `standards_reviewed_sha` leaves the saved value as it is.
    """
    if misplaced := [k for k in ("rulings", "deferred") if k in entry]:
        raise MalformedField(f"{', '.join(misplaced)}: beside `entry`, not in it. Nothing was written.")
    if files is not None:
        if entry.get("findings"):
            raise MalformedField(
                "SHIP-S01 `entry` has no `findings` beside `rulings`: send them after it, as late `findings`. Nothing "
                "was written."
            )
        entry = {**entry, "findings": []}
    missing = [k for k in ROUND_KEYS if k not in entry]
    if missing:
        raise MalformedField(f"SHIP-S01 round entry missing {', '.join(missing)}. Nothing was written.")
    if not isinstance(entry["findings"], list):
        raise MalformedField("SHIP-S01 round entry findings must be a list. Nothing was written.")
    _check_findings(entry["findings"])
    _check_deferrals([*entry["findings"], *(row for f in files or [] for row in f.rows)])
    log = _log(state)
    given = {"phase_checkpoint": phase_checkpoint, "standards_reviewed_sha": standards_reviewed_sha}
    kept = {k: v for k, v in given.items() if v is not None}
    head = {"reviewed_sha": entry["reviewed_sha"]}
    entry = {**entry, "findings": _for_log(entry["findings"])}
    ordinary = entry.get("terminal_pass") is False

    def stamped(last: dict[str, Any]) -> dict[str, Any]:
        taken_back = ordinary and last.get("terminal_pass") and "human_thread_fix" not in last
        return {**last, "terminal_pass": False} if taken_back else last

    if files is None and _resent(log, entry):
        again = stamped(log[-1])
        return {} if again == log[-1] else {"gate_round_log": [*log[:-1], again], **kept}
    if files is not None:
        resent = _files_resent(log, entry, files)
        _in_no_other(log[:-1] if resent or _opened_for(log, entry["reviewed_sha"]) else log, files)
        if resent:
            again = stamped(_with_files(log[-1], files, deferring=deferring))
            if again == log[-1]:
                return {}
            if "human_thread_fix" in log[-1]:
                raise _rows_stand(FINISHED)
            illegal = _finding_labels(again["findings"][len(log[-1].get("findings") or []) :])
            return _with_log(state, {"gate_round_log": [*log[:-1], again], **kept}, "gate_round", illegal)
    total = int(state.get("gate_rounds_total") or 0)
    illegal: list[str] = []
    plan = state.get("plan_version")
    planned = {} if plan is None else {"plan_version": plan}
    if _opened_for(log, entry.get("reviewed_sha")):
        opened = log[-1]
        if files is not None:
            here = _files_of(opened)
            opened = _with_files(opened, [f for f in files if f.write in here], deferring=deferring)
            entry = _with_files(entry, [f for f in files if f.write not in here])
        illegal += _finding_labels(entry["findings"])
        kept_as_opened = {
            "terminal_pass": bool(opened.get("terminal_pass")) and not ordinary and _of_plan(opened, plan),
            "round": opened.get("round"),
            **planned,
        }
        log[-1] = {**opened, **entry, **_followed(entry, opened), **kept_as_opened, "recorded": True}
        return _with_log(state, {"gate_round_log": log, **head, **kept}, "gate_round", illegal)
    if not isinstance(state.get("gate_round_log") or [], list):
        illegal.append("SHIP-S04 gate_round_log was not a list and is restarted")
    active = state.get("phase_active")
    covered = derive(state, 0)["covered_sha"] if active is None else None
    if active != "GATE" and covered in (None, entry["reviewed_sha"]):
        illegal.append(f"SHIP-S02 GATE round recorded while phase_active is {active!r}")
    if total != len(log):
        illegal.append(f"SHIP-S03 gate_rounds_total {total} disagreed with {len(log)} logged rounds before this one")
    if files is not None:
        entry = _with_files(entry, files)
    illegal += _finding_labels(entry["findings"])
    round_no = max(total, len(log)) + 1
    terminal = _next_review(log, plan) == "terminal" and not ordinary
    fields = {
        "gate_round_log": [*log, {**entry, "terminal_pass": terminal, "round": round_no, **planned}],
        "gate_rounds_total": round_no,
    }
    return _with_log(state, {**fields, **head, **kept}, "gate_round", illegal)


def open_round(state: dict[str, Any], reviewed_sha: str, verdict: str, verdict_file: str) -> dict[str, Any] | None:
    """Fields opening a GATE round for a finished `sy:gate` verdict, or None when the run already counts it.

    The hook calls this when the reviewer stops, so a worker that ends its turn early, or a parent that runs the
    gate itself, still leaves the round in the log; the worker's `record_round` then fills in its findings. A
    second verdict over the same `reviewed_sha` before that round finishes, such as a split partition or a
    fallback re-run, joins it. The top-level `reviewed_sha` stays as it is until the worker's own record lands.
    """
    if state.get("phase_active") != "GATE":
        return None
    log = _log(state)
    if any(isinstance(e, dict) and verdict_file in (e.get("verdict_files") or []) for e in log):
        return None
    last = log[-1] if log and isinstance(log[-1], dict) else {}
    if last.get("reviewed_sha") == reviewed_sha and "human_thread_fix" not in last:
        log[-1] = {**last, "verdict_files": [*(last.get("verdict_files") or []), verdict_file]}
        return _with_log(state, {"gate_round_log": log}, "gate_round_verdict", [])
    entry = {"reviewed_sha": reviewed_sha, "verdict": verdict, "findings": [], "verdict_files": [verdict_file]}
    fields = record_round(state, {**entry, "opened_by": "gate_stop"}, None, None)
    return {k: v for k, v in fields.items() if k != "reviewed_sha"}


def finish_round(
    state: dict[str, Any], human_thread_fix: bool, next_round_causes: list[str], fixed_sha: str | None = None
) -> dict[str, Any]:
    """Fields closing the last logged round: whether it pushed a human-thread fix, why another pass follows, and the
    PR head with every accepted fix in place.

    A null top-level `reviewed_sha`, as an older build left it, takes that of the round, unless only the hook opened
    the round. `fixed_sha` is stored also when it is None, which says that an accepted fix is not in place. Raises
    `MalformedField` when it is no full SHA, or when the round is finished already and holds another value of any of
    the three.
    """
    if fixed_sha is not None and not re.fullmatch(r"[0-9a-f]{40}", fixed_sha):
        raise MalformedField(
            f"fixed_sha {fixed_sha!r} must be the full commit SHA, 40 lower-case hex digits. Nothing was written."
        )
    log = _log(state)
    illegal = [f"SHIP-S05 unknown next_round_cause {c!r}" for c in next_round_causes if c not in NEXT_ROUND_CAUSES]
    if not log or not isinstance(log[-1], dict):
        return _with_log(state, {}, "gate_round_finish", ["SHIP-S05 finish with no round logged", *illegal])
    closed = {"human_thread_fix": human_thread_fix, "next_round_causes": next_round_causes, "fixed_sha": fixed_sha}
    if "human_thread_fix" in log[-1]:
        if stands := [f"{name} {log[-1].get(name)}" for name, value in closed.items() if log[-1].get(name) != value]:
            raise MalformedField(
                f"round {log[-1].get('round')} finished with {', '.join(stands)}, which stands. Commits after it need "
                "a pass of their own. Nothing was written."
            )
        illegal.append(f"SHIP-S05 round {log[-1].get('round')} finished twice")
    log[-1] = {**log[-1], **closed}
    unset = state.get("reviewed_sha") is None and _has_entry(log[-1])
    head = {"reviewed_sha": log[-1].get("reviewed_sha")} if unset else {}
    return _with_log(state, {"gate_round_log": log, **head}, "gate_round_finish", illegal)


def _with_deviations(state: dict[str, Any], given: list[dict[str, Any]]) -> list[Any]:
    """The saved deviations, each as it was, then every one of `given` that is not among them. Raises
    `MalformedField` for a saved value that is no list, or for a deviation that no reader could use."""
    form = "a deviation is {choice, finding, source}, text each, and only `choice` is required. Nothing was written."
    saved = state.get("accepted_deviations")
    if saved is not None and not isinstance(saved, list):
        raise MalformedField(f"accepted_deviations in the state file is not a list, so nothing can join it: {form}")
    rows = list(saved or [])
    # An older build, or a person, saved a key that nobody gave as null.
    there = [{k: v for k, v in r.items() if v is not None} if isinstance(r, dict) else r for r in rows]
    for one in given:
        row = {k: v for k, v in one.items() if v is not None}
        texts = all(isinstance(row.get(k, ""), str) for k in ("choice", "finding", "source"))
        if not texts or not row.get("choice", "").strip():
            raise MalformedField(f"deviations: {form}")
        if row not in there:
            rows.append(row)
            there.append(row)
    return rows


def generic_write(
    state: dict[str, Any], fields: dict[str, Any], deviations: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    """What `ship_state_update` writes: `fields`, and the saved deviations with those of `deviations` appended.

    A change to an event-owned field inside `fields` raises `EventOwnedWrite`, and `deviations` inside it raises
    `MalformedField`.

    A write that leaves such a field as it is, such as a retry or a seed restamp, is accepted. A
    `pending_question` that `run_state.check_questions` refuses raises `MalformedField`. A write of a non-null
    `bail` that does not name `pending_question` clears a saved one.
    """
    changed = [f for f in fields if f in EVENT_OWNED and state.get(f) != fields[f]]
    if changed:
        raise EventOwnedWrite(
            "; ".join(f"SHIP-S09 {f} is written only by {EVENT_OWNED[f]}, not through `fields`" for f in changed)
            + ". Nothing was written."
        )
    if "deviations" in fields:
        raise MalformedField("`deviations` is a parameter beside `fields`, not one of them. Nothing was written.")
    try:
        run_state.check_questions(fields.get("pending_question"))
    except ValueError as exc:
        raise MalformedField(f"{exc}. Nothing was written.") from None
    cleared = _cleared_question(state) if fields.get("bail") is not None else {}
    appended = {"accepted_deviations": _with_deviations(state, deviations)} if deviations else {}
    return {**cleared, **fields, **appended}


def add_findings(state: dict[str, Any], findings: list[dict[str, Any]]) -> dict[str, Any]:
    """Fields appending a late triage's findings to the last logged round, which must not be finished yet.

    They are recorded in the form `record_round` gives them. A whole call sent again returns no fields when each of
    its rows carries a `finding` or an `issue`; without one, equal rows may be two threads, so they are appended.
    An accepted row that comes after the finish takes the round's `fixed_sha` away, since that head lacks its fix.
    Raises `MalformedField` for a deferral of a breaking finding.
    """
    _check_findings(findings)
    _check_deferrals(findings)
    log = _log(state)
    if not log or not isinstance(log[-1], dict):
        return _with_log(state, {}, "gate_round_findings", ["SHIP-S08 findings added with no round logged"])
    last, held = log[-1], list(log[-1].get("findings") or [])
    findings = _for_log(findings)
    calls = last.get("late_calls") or []
    named = bool(findings) and all(f.get("finding") or f.get("issue") for f in findings)
    finished = "human_thread_fix" in last
    if named and any(_as_sent(held[start:end]) == findings for start, end in calls):
        return {}
    illegal = _finding_labels(findings)
    if finished:
        illegal.append(f"SHIP-S08 findings added to round {last.get('round')} after it finished")
    log[-1] = {**last, "findings": [*held, *findings], **_unfixed(last, findings)}
    if named:
        # Where each such call's rows stand: an equal row of the entry, or a part of a call, is no repeat.
        log[-1]["late_calls"] = [*calls, [len(held), len(held) + len(findings)]]
    return _with_log(state, {"gate_round_log": log}, "gate_round_findings", illegal)


def add_rulings(state: dict[str, Any], files: list[RulingsFile], deferring: bool = False) -> dict[str, Any]:
    """Fields appending the rows of a late triage's `files` to the last logged round, which must not be finished yet.

    A file that the round has is skipped. Raises `MalformedField` when no round is logged, since the rows would be lost,
    when another round has a file, and when `deferring` changes a row that the round has: only a call that answers with
    the whole round may, so that its readers see the change. It raises the same for a deferral of a breaking finding,
    and an accepted row after the finish does what it does in `add_findings`.
    """
    _check_deferrals([row for f in files for row in f.rows])
    log = _log(state)
    if not log or not isinstance(log[-1], dict):
        raise MalformedField(
            "SHIP-S08 no round is logged for `rulings` to join: send `entry` too. Nothing was written."
        )
    last = log[-1]
    finished = "human_thread_fix" in last
    _in_no_other(log[:-1], files)
    after = _with_files(last, files, deferring=deferring)
    held = len(last.get("findings") or [])
    fresh = after["findings"][held:]
    if after["findings"][:held] != (last.get("findings") or []):
        raise _rows_stand(
            FINISHED
            if finished
            else "send new files alone, then `entry` again with every file of the round and the whole `deferred`"
        )
    if after == last:
        return {}
    illegal = _finding_labels(fresh)
    if finished:
        illegal.append(f"SHIP-S08 findings added to round {last.get('round')} after it finished")
    return _with_log(
        state, {"gate_round_log": [*log[:-1], after | _unfixed(last, fresh)]}, "gate_round_findings", illegal
    )


def recorded_files(state: dict[str, Any]) -> dict[str, RulingsFile]:
    """Each file of rulings that a logged round has, by its path, with its rows as the log holds them.

    Once a round has a file, the log is its record: whatever became of the file since, the call that names it again is
    the same call. A row that was deferred is `accept` again here, for the caller's `deferred` to say anew.
    """
    words = {"accepted": "accept", "deferred": "accept"}
    found = {}
    for e in _log(state):
        for f in _files_of(e).values() if isinstance(e, dict) else ():
            if not {"file", "rows"} <= f.keys():
                continue
            start, end = f["rows"]
            rows = [
                {k: v for k, v in row.items() if k != "reason"}
                | {"disposition": words.get(row.get("disposition"), row.get("disposition"))}
                for row in (e.get("findings") or [])[start:end]
            ]
            found[f["file"]] = RulingsFile(f["file"], f["write"], str(e.get("reviewed_sha")), rows)
    return found


def lost_rows(state: dict[str, Any]) -> list[str]:
    """A label for each file of rulings with a row that neither its round nor a later one holds.

    Release 1.64.0 leaves such a round: its entry on a round that the hook opened replaces what came late to it. A row
    without an id or without a key stands for any with the same other one, as a caller there may leave either out.
    """
    held: set[tuple[str | None, str | None]] = set()
    labels = []
    for e in reversed([e for e in _log(state) if isinstance(e, dict)]):
        held |= {_id_and_key(row) for row in _findings(e, keyed=False)}
        for file in _files_of(e).values():
            rows = [(name, key) for name, key in file.get("holds") or []]
            lost = [(name, key) for name, key in rows if held.isdisjoint({(name, key), (name, None), (None, key)})]
            if lost:
                named = ", ".join(f"{name} (key {key})" for name, key in lost[:LOST_SHOWN])
                more = f" and {len(lost) - LOST_SHOWN} more" if len(lost) > LOST_SHOWN else ""
                labels.append(
                    f"SHIP-S04 round {e.get('round')} has lost findings of {file.get('file')}: {named}{more}. Send "
                    "them as late `findings`, each with that `finding` and `root_cause_key`"
                )
    return labels[::-1]


def last_reviewed_sha(state: dict[str, Any]) -> str | None:
    """The commit that the last logged round reviewed, or None when no round is logged."""
    log = _log(state)
    return str(log[-1].get("reviewed_sha")) if log and isinstance(log[-1], dict) else None


def recorded(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The labels of each finding that the last logged round holds, late ones last, its `impact` as it counts."""
    log = _log(state)
    last = log[-1] if log and isinstance(log[-1], dict) else {}
    return [
        {
            "finding": f.get("finding"),
            "key": f.get("root_cause_key"),
            **{name: f.get(name) for name in ("source", "kind", "severity")},
            "impact": _impact(f),
            "disposition": f.get("disposition"),
        }
        for f in _findings(last, keyed=False)
    ]


def phase(state: dict[str, Any], action: str, name: str, outcome: str | None = None) -> dict[str, Any]:
    """Fields for stamping `phase_active` before a worker dispatch, or clearing it when its return is processed.

    A dispatch clears a saved `pending_question`. A return appends its `outcome` to `worker_returns`, null when
    nobody knows it, and stamps `returned` on the last `worker_runs` entry when it is that phase's unreturned run.
    """
    current = state.get("phase_active")
    illegal = [] if name in PHASES else [f"SHIP-P01 phase {name!r} outside {PHASES}"]
    if action == "dispatch":
        if current is not None:
            illegal.append(f"SHIP-P02 dispatch {name} while {current} was never returned")
        return _with_log(state, {"phase_active": name, **_cleared_question(state)}, f"dispatch {name}", illegal)
    if current != name:
        illegal.append(f"SHIP-P03 return {name} while phase_active is {current!r}")
    returned = {"at": datetime.now(UTC).isoformat(timespec="seconds"), "phase": name, "outcome": outcome}
    fields = {"phase_active": None, "worker_returns": [*(state.get("worker_returns") or []), returned]}
    return _with_log(state, {**fields, **_returned_run(state, name)}, f"return {name}", illegal)


def derive(state: dict[str, Any], cap: int) -> dict[str, Any]:
    """What the next GATE decision reads: budget, recurring root causes, whether another pass is due, and which head
    the review covers.

    Only substantive rounds count against the cap: one that accepted a breaking finding, pushed a human-thread fix,
    or finished with an accepted fix that is not in place, numbered past `gate_rounds_budget_base` by its own integer
    `round`, else its log position. A round not yet finished counts, so an interrupted round never frees budget. A
    breaking finding still `escalated` counts as accepted there, since its review stays open until the owner rules.

    `next_review` is the pass the last round asks for: `round`, `terminal` or `none`. `covered_sha` is the one head
    that needs no further review, and null until the round that closes the loop is finished. `unreviewed_fixes` is the
    range of the commits in it that no pass reviewed, or null. `round_open` says that the last round has its findings
    and waits for its finish. `breaking_recurrences` leaves out a finding that the owner has ruled on in that round.
    `full_review` says that the next pass is no focused delta: no pass of this plan has its findings recorded, or the
    last one that has them held a serious recurrence, whatever the owner ruled on it.
    """
    raw = _log(state)
    log = [e for e in raw if isinstance(e, dict)]
    base = int(state.get("gate_rounds_budget_base") or 0)
    used = sum(1 for n, e in enumerate(raw, 1) if isinstance(e, dict) and _round_no(e, n) > base and _substantive(e))
    last = log[-1] if log else {}
    earlier = _accept_rounds(log[:-1])
    ruled = {f.get("root_cause_key") for f in _findings(last) if _is_owners(f)}
    breaking_recurrences = sorted(
        {
            f["root_cause_key"]
            for f in _recurring(_standing(last), earlier)
            if not _is_owners(f) and (f.get("finding") or f["root_cause_key"] not in ruled)
        }
    )
    next_review = _next_review(log, state.get("plan_version"))
    finished = "human_thread_fix" in last
    covered, reviewed = None, last.get("reviewed_sha")
    if finished and next_review == "none":
        covered = last.get("fixed_sha") if _accepted(last) else reviewed
    return {
        "rounds_total": int(state.get("gate_rounds_total") or 0),
        "budget": {"used": used, "cap": cap, "left": max(cap - used, 0), "base": base},
        "prior_accepts": dict(_accept_rounds(log).most_common()),
        "breaking_recurrences": breaking_recurrences,
        "next_review": next_review,
        "full_review": _full_review(log, state.get("plan_version")),
        "covered_sha": covered,
        "unreviewed_fixes": f"{reviewed}..{covered}" if covered and covered != reviewed else None,
        "round_open": bool(last) and _has_entry(last) and not finished,
    }


def _next_review(log: list[Any], plan: Any) -> str:
    """Which pass the last round of `log` asks for: an ordinary `round`, a `terminal` one, or `none`.

    A round of another version than `plan` reviewed another build, so it asks for an ordinary one. A round without its
    findings asks for the pass it was opened as. Until the round is finished, only its rows speak. A terminal pass is
    never followed by another one.
    """
    rounds = [e for e in log if isinstance(e, dict)]
    last = rounds[-1] if rounds else {}
    if not last or not _of_plan(last, plan) or last.get("human_thread_fix") is True:
        return "round"
    given = last.get("next_round_causes") or []
    causes = given if isinstance(given, list) else [given]
    if any(c not in ("gate-finding", "automated-reviewer") for c in causes):
        return "round"
    if not _has_entry(last):
        return "terminal" if last.get("terminal_pass") else "round"
    accepted = _accepted(last)
    deferred = [f for f in _standing(last) if f.get("disposition") == "deferred"]
    if any(_impact(f) == "serious" for f in accepted) or any(_breaking(f) for f in deferred):
        return "round"
    if "human_thread_fix" in last and (_unruled(last) or (accepted and not last.get("fixed_sha"))):
        return "round"
    if not last.get("terminal_pass") and any(_impact(f) == "wrong-instruction" for f in accepted):
        return "terminal"
    return "round" if "automated-reviewer" in causes else "none"


def _full_review(log: list[dict[str, Any]], plan: Any) -> bool:
    """Whether the next pass reviews the whole change, as `derive` says."""
    done = [e for e in log if _has_entry(e)]
    if not done or not _of_plan(done[-1], plan):
        return True
    return bool(_recurring(_findings(done[-1]), _accept_rounds(done[:-1])))


def _recurring(findings: list[dict[str, Any]], earlier: Counter[str]) -> list[dict[str, Any]]:
    """Each serious one of `findings` whose key two rounds of `earlier` accepted."""
    return [f for f in findings if _impact(f) == "serious" and earlier[f.get("root_cause_key") or ""] >= 2]


def _has_entry(entry: dict[str, Any]) -> bool:
    """Whether a pass recorded its findings in a round: one that only the hook opened has none yet."""
    return entry.get("opened_by") != "gate_stop" or "recorded" in entry


def _of_plan(entry: dict[str, Any], plan: Any) -> bool:
    """Whether a round ran under `plan`, the run's plan version. One that does not say so counts as one that did."""
    return None in (entry.get("plan_version"), plan) or str(entry["plan_version"]) == str(plan)


def _is_owners(finding: dict[str, Any]) -> bool:
    """Whether a row is the owner's ruling on the finding whose id and key it has."""
    ruling = finding.get("disposition")
    return finding.get("owner_ruling") is True and ruling in ("accepted", "rejected") and bool(finding.get("finding"))


def _standing(entry: dict[str, Any]) -> list[dict[str, Any]]:
    """A round's findings without each one that a later ruling of the owner replaces."""
    ruled: set[tuple[str | None, str | None]] = set()
    kept = []
    for f in reversed(_findings(entry, keyed=False)):
        if _id_and_key(f) not in ruled:
            kept.append(f)
        if _is_owners(f):
            ruled.add(_id_and_key(f))
    return kept[::-1]


def _accepted(entry: dict[str, Any]) -> list[dict[str, Any]]:
    return [f for f in _standing(entry) if f.get("disposition") == "accepted"]


def _unruled(entry: dict[str, Any]) -> bool:
    """Whether a finding of a round still waits for a ruling: none given, or `escalated` and the owner gave none."""
    return any(f.get("disposition") not in ("accepted", "rejected", "deferred") for f in _standing(entry))


def _unfixed(entry: dict[str, Any], late: list[Any]) -> dict[str, Any]:
    """The `fixed_sha` that a finished round loses when one of its `late` rows is accepted."""
    accepted = any(isinstance(f, dict) and f.get("disposition") == "accepted" for f in late)
    return {"fixed_sha": None} if accepted and "human_thread_fix" in entry else {}


def _cleared_question(state: dict[str, Any]) -> dict[str, Any]:
    return {"pending_question": None} if state.get("pending_question") is not None else {}


def _returned_run(state: dict[str, Any], name: str) -> dict[str, Any]:
    """`worker_runs` with its last entry stamped `returned`, when that entry is an unreturned run of `name`."""
    runs = list(state.get("worker_runs") or [])
    if not runs or not isinstance(runs[-1], dict) or runs[-1].get("phase") != name or "returned" in runs[-1]:
        return {}
    runs[-1] = {**runs[-1], "returned": True}
    return {"worker_runs": runs}


def _substantive(entry: dict[str, Any]) -> bool:
    if entry.get("human_thread_fix", True):
        return True
    if entry.get("fixed_sha", "") is None and _accepted(entry):
        return True
    return any(_accepting(f) and _breaking(f) and f["disposition"] != "deferred" for f in _standing(entry))


def _impact(finding: dict[str, Any]) -> str:
    """A finding's impact as one of `IMPACTS`: a missing one and an unknown word are `serious`, so that none goes
    unseen."""
    impact = finding.get("impact")
    return impact if impact in IMPACTS else "serious"


def _breaking(finding: dict[str, Any]) -> bool:
    return _impact(finding) in BREAKING


def _accepting(finding: dict[str, Any]) -> bool:
    """Whether a finding in the log's form counts as accepted: ruled so, or breaking and waiting for the owner."""
    ruling = finding.get("disposition")
    return ruling in ACCEPTS or (ruling == "escalated" and _breaking(finding))


def _accept_rounds(log: list[Any]) -> Counter[str]:
    """How many rounds recorded each root cause with a finding that counts as accepted."""
    counts: Counter[str] = Counter()
    for e in log:
        if isinstance(e, dict):
            counts.update({f["root_cause_key"] for f in _standing(e) if f.get("root_cause_key") and _accepting(f)})
    return counts


def _for_log(findings: list[Any]) -> list[Any]:
    """`findings` as a round holds them; what is no mapping stays as it is."""
    return [as_logged(f) if isinstance(f, dict) else f for f in findings]


def _as_sent(rows: list[Any]) -> list[Any]:
    """A round's rows as their caller sent them: one that an older build deferred for recurrence was accepted."""
    return [
        {k: v for k, v in f.items() if k != "reason"} | {"disposition": "accepted"}
        if isinstance(f, dict) and f.get("disposition") == "deferred" and f.get("reason") == RECURRENCE
        else f
        for f in _for_log(rows)
    ]


def _check_findings(findings: list[Any]) -> None:
    keys = ("root_cause_key", "disposition", "impact", "source", "kind", "reason")
    for f in findings:
        if not isinstance(f, dict) or any(f.get(k) is not None and not isinstance(f[k], str) for k in keys):
            raise MalformedField("SHIP-S01 each finding must be a dict with string key fields. Nothing was written.")


def _check_deferrals(findings: list[dict[str, Any]]) -> None:
    held = [f for f in map(as_logged, findings) if f.get("disposition") == "deferred" and _breaking(f)]
    if held:
        named = ", ".join(str(f.get("finding") or f.get("root_cause_key")) for f in held)
        raise MalformedField(
            f"{named}: only a `non-breaking` finding can be deferred. Fix it, or send it `escalated` for the "
            "owner. Nothing was written."
        )


def _log(state: dict[str, Any]) -> list[Any]:
    log = state.get("gate_round_log") or []
    return list(log) if isinstance(log, list) else []


def _opened_for(log: list[Any], reviewed_sha: Any) -> bool:
    last = log[-1] if log and isinstance(log[-1], dict) else {}
    return (
        last.get("opened_by") == "gate_stop"
        and last.get("reviewed_sha") == reviewed_sha
        and not any(k in last for k in ("human_thread_fix", "recorded"))
    )


def _resent(log: list[Any], entry: dict[str, Any]) -> bool:
    """Whether `entry`, its findings already `_for_log`, repeats the last round, recorded and not finished: the same
    `reviewed_sha` and `verdict`, and its findings the head of the round's, which late `add_findings` only extend."""
    last = log[-1] if log and isinstance(log[-1], dict) else {}
    sent, held = entry["findings"], last.get("findings")
    if isinstance(held, list):
        held = _as_sent(held[: len(sent)])
    return (
        bool(last)
        and _has_entry(last)
        and "human_thread_fix" not in last
        and all(last.get(k) == entry[k] for k in ("reviewed_sha", "verdict"))
        and held == sent
    )


def _files_of(entry: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The files of rulings that a round names, by the id of their save."""
    return {f["write"]: f for f in entry.get("rulings") or [] if isinstance(f, dict) and "write" in f}


def _files_resent(log: list[Any], entry: dict[str, Any], files: list[RulingsFile]) -> bool:
    """Whether `entry` with `files` is the last round, already recorded or finished, once more: the same `reviewed_sha`,
    and a file that the round has, or, once it is finished, no file that it lacks. Neither the verdict nor a row is
    compared."""
    last = log[-1] if log and isinstance(log[-1], dict) else {}
    here, sent = _files_of(last), {f.write for f in files}
    return (
        not _opened_for(log, entry["reviewed_sha"])
        and last.get("reviewed_sha") == entry["reviewed_sha"]
        and (sent <= here.keys() if "human_thread_fix" in last else not sent.isdisjoint(here))
    )


def _id_and_key(row: dict[str, Any]) -> tuple[str | None, str | None]:
    name, key = (str(value) if value else None for value in (row.get("finding"), row.get("root_cause_key")))
    return name, key


def _in_no_other(log: list[Any], files: list[RulingsFile]) -> None:
    """Refuse a file that a round of `log` has, since its findings would count twice."""
    rounds = {write: e.get("round") for e in log if isinstance(e, dict) for write in _files_of(e)}
    if again := [f"{f.path} is in round {rounds[f.write]}" for f in files if f.write in rounds]:
        raise MalformedField(
            f"`rulings`: {'; '.join(again)}, so its findings are recorded: do not send it again. A new pass has files "
            "of its own. Nothing was written."
        )


def _rows_stand(then: str) -> MalformedField:
    return MalformedField(f"`deferred` would change rows that the round has: {then}. Nothing was written.")


def _with_files(
    entry: dict[str, Any],
    files: list[RulingsFile],
    *,
    deferring: bool = False,
) -> dict[str, Any]:
    """`entry` with the rows of each file it lacks at its end, and with `deferring` those of the others as given now.

    `rulings` names each file once, with the `rows` it stands on and what those hold, for `lost_rows`.
    """
    rows, named = list(entry.get("findings") or []), list(entry.get("rulings") or [])
    here = _files_of(entry)
    for file in files:
        given = _for_log(file.rows)
        if file.write not in here:
            at = [len(rows), len(rows) + len(given)]
            ids = [list(_id_and_key(row)) for row in given]
            here[file.write] = {"file": file.path, "write": file.write, "rows": at, "holds": ids}
            named.append(here[file.write])
            rows += given
        elif deferring:
            start, end = here[file.write]["rows"]
            rows[start:end] = given
    return {**entry, "findings": rows, "rulings": named} if named else entry


def _followed(entry: dict[str, Any], opened: dict[str, Any]) -> dict[str, Any]:
    """The `findings` of an entry with the late ones of the round it fills in after them, and where each now stands.

    A late call whose rows each have a `finding` is not held twice when the entry brings the same rows in one piece.
    """
    own, late = entry["findings"], opened.get("findings") or []
    calls = opened.get("late_calls") or []
    again: dict[int, int] = {}  # where each such call's rows start in the round, and where in the entry
    for start, end in calls:
        rows = _as_sent(late[start:end])
        at = next((n for n in range(len(own)) if own[n : n + len(rows)] == rows), None)
        if at is not None and all(row.get("finding") for row in rows):
            again[start] = at
    dropped = {n for start, end in calls if start in again for n in range(start, end)}

    def moved(rows: list[int]) -> list[int]:
        start, end = rows
        now = again.get(start, len(own) + start - sum(n < start for n in dropped))
        return [now, now + end - start]

    files = [{**f, "rows": moved(f["rows"])} for f in _files_of(opened).values()]
    after: dict[str, Any] = {"findings": [*own, *(row for n, row in enumerate(late) if n not in dropped)]}
    if calls:
        after["late_calls"] = [moved(rows) for rows in calls]
    if named := [*(entry.get("rulings") or []), *files]:
        after["rulings"] = named
    return after


def _round_no(entry: dict[str, Any], position: int) -> int:
    n = entry.get("round")
    return n if isinstance(n, int) and not isinstance(n, bool) else position


def _findings(entry: dict[str, Any], keyed: bool = True) -> list[dict[str, Any]]:
    """An entry's findings `as_logged`, by default only the keyed ones a recurrence can match; older hand-written
    logs vary."""
    held = [as_logged(f) for f in entry.get("findings") or [] if isinstance(f, dict)]
    return [f for f in held if f.get("root_cause_key") or not keyed]


def _with_log(state: dict[str, Any], fields: dict[str, Any], event: str, illegal: list[str]) -> dict[str, Any]:
    if not illegal:
        return fields
    at = datetime.now(UTC).isoformat(timespec="seconds")
    entry = {"at": at, "event": event, "illegal": illegal}
    return {**fields, "transition_log": [*(state.get("transition_log") or []), entry]}


def _finding_labels(findings: object) -> list[str]:
    """SHIP-S10 entries for findings whose source, kind or ruling is missing or outside its vocabulary."""
    out = []
    for i, f in enumerate(findings if isinstance(findings, list) else []):
        if not isinstance(f, dict):
            continue
        for field, vocab in FINDING_VOCABULARIES.items():
            if f.get(field) not in vocab:
                out.append(
                    f"SHIP-S10 finding {f.get('root_cause_key') or i} {field} {f.get(field)!r} not in {sorted(vocab)}"
                )
    return out

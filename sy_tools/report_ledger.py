"""The `shipyard.report_ledger.v1` snapshot in each `# Report ledger` entry, and the moves an analysis run may make.

`sy_tools/server.py`'s `report-ledger` tool is the one writer. The newest entry on the tracker is the only copy of
the state, so a session on another machine resumes from it. The record beside a snapshot says only which entries it was
made from: release 1.64.0 reads a snapshot too, and refuses one with a key it does not know.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from functools import lru_cache
import json
import re
from typing import Annotated, Any, Literal, NamedTuple, cast

from pydantic import Field, NonNegativeInt, StrictInt, ValidationError

from . import records
from .records import Comment, Strict, Text, as_json, blocks

SCHEMA_ID = "shipyard.report_ledger.v1"
"""The `schema` value that makes a fenced JSON block a snapshot of this shape."""

HEADING = "# Report ledger"
KIND = "report"
"""The kind of the record beside a snapshot."""


class Decision(Strict, frozen=True):
    decision: Text
    why: Text


class Assumption(Strict):
    assumption: Text
    question: Text | None
    answer: Text | None


class Artifact(Strict):
    name: Text
    url: Text
    version: Text | None = None


class Dataset(Strict):
    path: Text
    rows: NonNegativeInt | None = None
    sha256: Annotated[Text, Field(pattern=r"^[0-9a-f]{64}$")]


class Check(Strict):
    check: Text
    verdict: Text


Phase = Literal["INTAKE", "PLAN", "BUILD", "REVIEW", "HANDOVER"]


class ReportLedgerV1(Strict):
    """One analysis run's whole state. Every field is required, so an entry never drops one silently."""

    schema_id: Literal["shipyard.report_ledger.v1"] = Field(alias="schema")
    version: StrictInt
    rigour: Literal["quick", "production"]
    phase: Phase
    sign_off: Literal["awaited", "none"]
    comment_mode: Literal["live", "collect"]
    layers: dict[Text, Literal[1, 2, 3, "dropped"]]
    brief: Text | None
    style_contract: Text | None
    record_extras: list[Text]
    decisions: list[Decision]
    assumptions: list[Assumption]
    artifacts: list[Artifact]
    data: list[Dataset]
    checks: list[Check]
    head: Text | None


WORDS = json.dumps(ReportLedgerV1.model_json_schema())
"""Holds every key and fixed value of a snapshot. One that equals a credential has to stay, or nothing reads it."""


def snapshot(body: str, clean: Callable[[str], str] | None = None) -> ReportLedgerV1 | None:
    """The snapshot in a ledger entry, its text through `clean` if given, or None when it holds no valid one."""
    # Last first: the tool writes its block at the end, and `human` may quote an earlier one.
    for block in reversed(blocks(body)):
        parsed = as_json(block)
        if isinstance(parsed, dict) and parsed.get("schema") == SCHEMA_ID:
            try:
                return ReportLedgerV1.model_validate(parsed, context=clean)
            except ValidationError:
                return None
    return None


class Base(NamedTuple):
    """What the next entry is built on."""

    newest: Comment | None
    stored: ReportLedgerV1 | None = None
    """The newest entry's state, then each decision that it surely never saw; None when it holds no snapshot."""
    missed: Sequence[Comment] = ()
    """The entries that the newest one was built without."""
    doubtful: Sequence[tuple[Comment, Decision]] = ()
    """Each decision that the newest entry lacks and may have lost on purpose, with the last entry that has it."""
    cut: Sequence[Comment] = ()
    """The entries that have a decision of the newest one with a value redacted: `stored` has it so too."""
    unread: Sequence[Comment] = ()
    """The entries that the newest one was built without and whose own data cannot be read."""
    also_seen: Sequence[str] = ()
    """The ids for `also_seen` in the record of the next entry."""
    last_whole: Comment | None = None
    """The last entry that holds a snapshot."""


def base(comments: Iterable[Comment], clean: Callable[[str], str], before: str | None = None) -> Base:
    """What an entry made now is built on, or was that stands as the comment `before`.

    Decisions are compared as `clean` leaves them.

    Two sessions can build on one entry, a person can take a decision out, and the last release does not say which
    entry it built on. So of each decision that the newest entry lacks, one of these holds:

    - an entry that led to the newest one was compared with it then, and is not asked again;
    - it stands there with a value redacted: nothing. The other way about, the redacted one takes its place;
    - it was surely never seen, as decisions only append and nobody took it out: it is taken over;
    - else it is only named, once, for the person to settle: also where it only may be the redacted one, or where an
      entry on the way is gone.
    """
    entries, place = records.entries(comments, KIND)
    entries = entries[: place.get(before)] if before else entries
    place = {name: at for name, at in place.items() if at < len(entries)}
    if not entries:
        return Base(None)
    thread = _Thread([_Read(entry, clean, place) for entry in entries])
    read, last, known = thread.read, thread.last, thread.read[-1].decisions
    stored = snapshot(str(entries[last]["body"]))

    taken: dict[Decision, None] = {}
    cut: list[int] = []
    doubtful: dict[int, list[Decision]] = defaultdict(list)
    for at in thread.open:
        for decision in read[at].decisions.each:
            if known.has(decision):
                continue
            if known.may_have(decision):
                doubtful[at].append(decision)
                continue
            plain = known.plain_form_of(decision)
            if stored and plain is not None and known.each[plain] not in read[at].decisions.each:
                stored.decisions[plain] = decision
                cut.append(at)
            elif stored and thread.surely_missed(at, decision):
                taken[decision] = None
            else:
                doubtful[at].append(decision)
    for at in thread.compared_again(unread=stored is None):
        doubtful[at] += [one for one in read[at].decisions.each if not known.has(one)]

    if stored:
        redacted = dict.fromkeys(decision for one in read for decision in one.decisions.marked)
        for one in [one for one in taken if any(_may_be(cut, one) for cut in redacted)]:
            doubtful[max(at for at in thread.open if one in read[at].decisions.each)].append(one)
            del taken[one]
        safe = (next((cut for cut in redacted if _redacted(cut, one)), one) for one in taken)
        stored.decisions += dict.fromkeys(safe)
    # With a record, the newest entry says what it did not see. Without one, only a decision that it lacks shows that.
    says = stored is not None and thread.top == last
    missed = [at for at in thread.open if says and at > thread.lost and not read[at].damaged]
    missed += [
        at for at in (thread.open if says else range(last)) if not taken.keys().isdisjoint(read[at].decisions.each)
    ]
    unsettled: dict[Decision, int] = {}
    for at in sorted(doubtful):
        unsettled |= {decision: at for decision in doubtful[at] if decision not in taken}
    return Base(
        entries[last],
        stored,
        [entries[at] for at in sorted(set(missed))],
        [(entries[at], decision) for decision, at in sorted(unsettled.items(), key=lambda one: one[1])],
        [entries[at] for at in sorted(set(cut))],
        [entries[at] for at in thread.open if read[at].damaged],
        [str(entries[at]["id"]) for at in thread.open],
        next((entry for entry, one in zip(reversed(entries), reversed(read), strict=True) if one.state), None),
    )


class _Decisions:
    """What one entry decided."""

    def __init__(self, each: Sequence[Decision]) -> None:
        self.each, self.marked = each, [one for one in each if _marked(one)]
        self._all = frozenset(each)

    def has(self, decision: Decision) -> bool:
        """Whether `decision` is among them, as it is or with a value taken out."""
        return decision in self._all or any(_redacted(one, decision) for one in self.marked)

    def may_have(self, decision: Decision) -> bool:
        """Whether `decision` and one of them may be the same but for a value taken out, and nothing shows that."""
        return any(_may_be(one, decision) for one in self.marked) or (
            _marked(decision) and any(_may_be(decision, one) for one in self.each)
        )

    def knows(self, decision: Decision) -> bool:
        """As `has`, also where `decision` is the one with a value taken out, and where nothing shows that it is."""
        return self.has(decision) or self.plain_form_of(decision) is not None or self.may_have(decision)

    def plain_form_of(self, decision: Decision) -> int | None:
        """The place of the one that `decision` is with a value taken out."""
        # Asked for each decision of each entry, and nearly none has a marker.
        found = enumerate(self.each) if _marked(decision) else ()
        return next((at for at, one in found if _redacted(decision, one)), None)


class _Read:
    """One entry, as `base` compares it. The entries that it names are places in the thread."""

    def __init__(self, entry: Comment, clean: Callable[[str], str], place: Mapping[str, int]) -> None:
        body = str(entry["body"])
        self.state = snapshot(body, clean)
        self.decisions = _Decisions(self.state.decisions if self.state else [])
        self.edited = entry.get("edited")
        found = records.parse(body)
        # Also of an edited entry: a person who takes a decision out leaves its record as it was.
        self.record = found.record if found else None
        self.damaged = self.state is None and (self.record is not None or SCHEMA_ID in body)
        """Whether it held a state that nothing reads now. A text without one never did."""
        data = cast(records.ReportBody, self.record.body) if self.record else None
        self.below = place.get(data.follows) if data and data.follows else None
        named = [place.get(one) for one in (data.follows, *data.also_seen) if one] if data else []
        self.built_on = [at for at in named if at is not None]
        self.lost = bool(data and data.follows) and self.below is None
        """Whether the entry that it follows is not on the ticket."""
        self.gone = len(self.built_on) < len(named)
        """Whether any entry that it names is not on the ticket: nothing shows what that one led to."""
        self.unsure = data is None or self.gone
        """Whether it can have a decision from an entry that nothing here names."""


class _Thread:
    """The entries of one ledger, oldest first, and which of them the newest one has dealt with."""

    def __init__(self, read: Sequence[_Read]) -> None:
        self.read, self.last = read, len(read) - 1
        self.top = next((at for at in range(self.last, -1, -1) if read[at].record), None)
        """The newest entry that says what it was built on. One of the last release stands on that, or beside it."""
        self.lost = -1
        """The last entry whose own way back is lost: nobody can tell what it saw of those before it."""
        self.unsure = -1
        """The last entry on the way that names one which is gone: that one may have led to any before it."""
        self.settled = self._settled()
        """Each entry that led to the one at `top`. What it decided was compared then."""
        self.open = [at for at in range(self.last) if at not in self.settled]
        """Each entry that no such way leads to."""
        led = (one for at in self.settled - {self.top} for one in read[at].decisions.each)
        self._led = _Decisions(list(dict.fromkeys(led)))
        self._lost_on_purpose: dict[Decision, bool] = {}
        """Of each decision once: a long thread repeats all of them in each entry."""

    def _settled(self) -> set[int]:
        """See `settled`. The one at `top` is among them only when it is the newest.

        Where such a way crosses an entry without a record, it goes on below the last one with a record: the entry
        above it has in `also_seen` whatever that leaves out.
        """
        found: set[int] = set()
        at, whole = self.top, self.top == self.last
        while at is not None:
            one = self.read[at]
            if whole:
                found.add(at)
            if one.record is None:
                at, whole = next((below for below in range(at - 1, -1, -1) if self.read[below].record), None), False
                continue
            found.update(one.built_on)
            if one.gone:
                self.unsure = max(self.unsure, at)
            if one.lost:
                self.lost = at
                break
            at, whole = one.below, True
        return found

    def surely_missed(self, at: int, decision: Decision) -> bool:
        """Whether the newest entry lacks `decision`, of the one at `at`, only because it never saw that."""
        if decision not in self._lost_on_purpose:
            dropped = self._led.knows(decision) and not (
                self.top is not None and self.read[self.top].decisions.knows(decision)
            )
            self._lost_on_purpose[decision] = dropped or self._may_be_taken_out(decision)
        if at < self.unsure or self._lost_on_purpose[decision]:
            return False
        return self.top == self.last or all(one.edited is False and one.state for one in self.read[at:])

    def _may_be_taken_out(self, decision: Decision) -> bool:
        """Whether an edited entry lacks `decision`, and the one it was built on, or one built on it, has that."""

        def on(above: int, below: int) -> bool:
            one = self.read[above]
            return below in one.built_on or (below < above and one.unsure)

        has = [at for at, one in enumerate(self.read) if one.decisions.knows(decision)]
        # One that only may be `decision` does not show that the entry still has it.
        edited = [
            at
            for at, one in enumerate(self.read)
            if one.edited is not False
            and not (one.decisions.has(decision) or one.decisions.plain_form_of(decision) is not None)
        ]
        return any(on(max(at, near), min(at, near)) for at in edited for near in has)

    def compared_again(self, *, unread: bool) -> list[int]:
        """What the one at `top` was built on, when an edit or a state given anew can have lost what it had from there.

        Below one of them that was edited too, what that was built on. Where it is not known whether the one at `top`
        was edited, only the one it follows: else what it leaves out on purpose would be named for ever.
        """
        if self.top is None:
            return []
        one, found = self.read[self.top], list[int]()
        unread = unread and self.top == self.last
        if one.edited is None and not unread:
            return [] if one.below is None else [one.below]
        ahead = list(one.built_on) if one.edited or unread else []
        while ahead:
            below = ahead.pop()
            if below not in found:
                found.append(below)
                ahead += self.read[below].built_on if self.read[below].edited else []
        return found


_MARKER = re.compile(r"<REDACTED:[^>]*>")


def _marked(decision: Decision) -> bool:
    return _MARKER.search(f"{decision.decision}\n{decision.why}") is not None


@lru_cache(maxsize=2048)
def _whole_of(cut: str) -> re.Pattern[str]:
    """What fits each text that `cut` can be, with a value in the place of each marker."""
    return re.compile("(.+)".join(map(re.escape, _MARKER.split(cut))), re.DOTALL)


_PLAIN = re.compile(r".{1,5}|.*\s.*|[^\W\d_]+(?:[._-][^\W\d_]+)*", re.DOTALL)
"""What stands in a marker's place and need not be a credential: words, or less than `secrets` ever takes out."""


def _values(now: Decision, was: Decision) -> list[str] | None:
    """What stands in `was` in the place of each marker of `now`, or None when `now` cannot come from `was`.

    A text that is a marker and nothing else says too little.
    """
    # Asked for each pair of a long thread, and nearly none fits.
    if (said := _whole_of(now.decision).fullmatch(was.decision)) is None or now == was or not _marked(now):
        return None
    why = _whole_of(now.why).fullmatch(was.why)
    return [*said.groups(), *why.groups()] if why and re.search(r"\w", _MARKER.sub("", now.decision)) else None


def _redacted(now: Decision, was: Decision) -> bool:
    """Whether `now` is `was` with a value taken out."""
    values = _values(now, was)
    return values is not None and not any(map(_PLAIN.fullmatch, values))


def _may_be(now: Decision, was: Decision) -> bool:
    """Whether `now` can be `was` with a value taken out, or another decision: "use (a marker)", "use only site 4"."""
    values = _values(now, was)
    return values is not None and any(map(_PLAIN.fullmatch, values))


def lacking(decided: Base, entry: ReportLedgerV1) -> list[Comment]:
    """Each entry that has a `doubtful` decision which `entry` lacks: its caller may have given it again."""
    has = _Decisions(entry.decisions).has
    found = [comment for comment, decision in decided.doubtful if not has(decision)]
    return [one for i, one in enumerate(found) if i == 0 or one is not found[i - 1]]


_NEXT_PHASES: dict[Phase, tuple[Phase, ...]] = {
    "INTAKE": ("INTAKE", "PLAN"),
    "PLAN": ("PLAN", "BUILD"),
    "BUILD": ("PLAN", "BUILD", "REVIEW", "HANDOVER"),
    "REVIEW": ("PLAN", "BUILD", "REVIEW", "HANDOVER"),
    "HANDOVER": ("PLAN", "BUILD", "HANDOVER"),
}


def next_entry(
    stored: ReportLedgerV1 | None, fields: dict[str, Any], clean: Callable[[str], str], *, unread: bool = False
) -> ReportLedgerV1:
    """`fields` merged over `stored`, with every free-text value passed through `clean`.

    `decisions` only appends, and an entry already recorded is skipped; every other field given replaces the stored
    one whole. A new version starts with `sign_off` at `none`. `stored` is None for a run's first entry, or, with
    `unread`, when an entry exists but holds no snapshot: then any state is taken, since there is none to compare.
    Raises `ValueError` naming every refused field, with the stored value and the values it may take.
    """
    # Through `clean` before the moves are compared: a name in it can hold a credential that is only known now.
    stored = _checked(stored.model_dump(by_alias=True), clean) if stored else None
    merged: dict[str, Any] = stored.model_dump(by_alias=True) if stored else {"schema": SCHEMA_ID}
    if stored and fields.get("version", stored.version) != stored.version:
        merged["sign_off"] = "none"
    given = fields.get("decisions")
    if stored and isinstance(given, list):
        fields = {**fields, "decisions": [*merged["decisions"], *given]}
    entry = _checked({**merged, **fields}, clean)
    entry.decisions = [d for i, d in enumerate(entry.decisions) if d not in entry.decisions[:i]]
    refused = _state_refusals(entry) + ([] if unread else _move_refusals(stored, entry))
    if refused:
        raise ValueError("; ".join(refused))
    return entry


def _checked(state: dict[str, Any], clean: Callable[[str], str]) -> ReportLedgerV1:
    try:
        return ReportLedgerV1.model_validate(state, context=clean)
    except ValidationError as exc:
        raise ValueError(
            "; ".join(f"{'.'.join(records.shown(part) for part in e['loc'])}: {e['msg']}" for e in exc.errors())
        ) from None


def _state_refusals(entry: ReportLedgerV1) -> list[str]:
    """What no single entry may say, whatever came before it."""
    refused = []
    if entry.sign_off == "awaited" and entry.phase != "HANDOVER":
        refused.append(f"sign_off: 'awaited' is allowed only in phase HANDOVER, and the phase is {entry.phase}")
    if entry.brief is None and entry.phase != "INTAKE":
        refused.append(f"brief: null is allowed only in phase INTAKE, and the phase is {entry.phase}")
    return refused


def _move_refusals(stored: ReportLedgerV1 | None, entry: ReportLedgerV1) -> list[str]:
    """Each field of `entry` that cannot follow `stored`, or that cannot open a run when `stored` is None."""
    refused = []

    def check(field: str, was: object, now: object, allowed: tuple[object, ...], when: str = "") -> None:
        if now not in allowed:
            values = " or ".join(repr(value) for value in allowed)
            refused.append(f"{field}: stored {was!r}, got {now!r}, allowed {values}{when}")

    if stored is None:
        check("phase", None, entry.phase, ("INTAKE", "PLAN"), " in a first entry")
        check("version", None, entry.version, (1,), " in a first entry")
        layers: dict[str, Any] = {}
    else:
        layers = stored.layers
        awaited = stored.sign_off == "awaited"
        phases = _NEXT_PHASES[stored.phase]
        if awaited:
            phases = ("PLAN", "HANDOVER")
        elif stored.phase == "PLAN" and any(layer != "dropped" for layer in layers.values()):
            # Sections sit at different layers: replanning one leaves the others to review or release.
            phases = ("PLAN", "BUILD", "REVIEW", "HANDOVER")
        check("phase", stored.phase, entry.phase, phases)
        may_rise = stored.phase == "HANDOVER" and entry.phase == "PLAN"
        versions = (stored.version, stored.version + 1) if may_rise else (stored.version,)
        when = "" if may_rise else "; it rises by one from phase HANDOVER into PLAN"
        if awaited and entry.phase == "PLAN":
            versions, when = (stored.version + 1,), ", since a released version changes only as the next one"
        check("version", stored.version, entry.version, versions, when)
        if entry.version == stored.version:
            check("rigour", stored.rigour, entry.rigour, (stored.rigour,), "; it changes only with a new version")
        for section in layers.keys() - entry.layers.keys():
            name = records.shown(section)
            refused.append(f"layers.{name}: stored {layers[section]!r}, got nothing; a removed section is 'dropped'")
    for section, layer in entry.layers.items():
        was, name = layers.get(section), records.shown(section)
        if was is None or was == "dropped":
            check(f"layers.{name}", was, layer, (1, "dropped"))
        elif entry.phase != "PLAN":
            check(f"layers.{name}", was, layer, (*range(was, 4), "dropped"), "; it goes down only in phase PLAN")
    return refused

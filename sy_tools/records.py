"""The `shipyard.record.v1` record at the end of a handover comment: its shape, how it is written, how it is read.

A handover is one comment. Its first line is a heading that code writes, then comes text for a person, then
the collapsed half for the next step, and last one fenced JSON block that holds the same facts as data. This module
owns the record's shape and nothing around it: no tracker, no configuration and no file. `rulings` and
`room_answers` keep a record in a file: there `on` can name something else, and an answers file's `write` is a sum.

Writing is strict: `draft` and `new_record` raise one `ValueError` that names every fault. Reading never raises on
what a comment holds: `parse` and `index` answer with a state, and a reader that cannot use the data has the text.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
import json
import re
from typing import Annotated, Any, Literal, NamedTuple, cast
import unicodedata

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetJsonSchemaHandler,
    SerializeAsAny,
    StrictInt,
    StringConstraints,
    ValidationError,
    ValidationInfo,
)
from pydantic_core import CoreSchema, PydanticCustomError, core_schema
import yaml

from . import plan_page

SCHEMA_ID = "shipyard.record.v1"
"""The `schema` value that makes a fenced JSON block a record of this shape."""


# --- Fenced blocks in a comment -------------------------------------------------------------------------------------

SWALLOWS_BELOW = re.compile(
    r"^[ \t]*(?:<(?:!|\?|pre\b|script\b|style\b|textarea\b)|(?:(?:[-*+]|\d+[.)])[ \t]+)+(?:`{3}|~{3})|~{3}.*`)",
    re.MULTILINE | re.IGNORECASE,
)
"""A line that opens unending HTML, a fence behind a list marker, or a `~~~` fence holding a backtick."""

_FENCE = re.compile(r"( {0,3})(`{3,}(?=[^`]*$)|~{3,})(.*)")
"""A code fence line as Markdown reads it: its indent, marker, then the rest."""


class _Block(NamedTuple):
    first: int
    """The index of the opening fence's line."""
    last: int
    """The index of the closing fence's line, or of the text's last line when nothing closes the block."""
    text: str
    closed: bool


def _lf(text: str) -> str:
    # A comment edited in a browser comes back with CRLF line ends.
    return text.replace("\r\n", "\n")


def _blocks(lines: list[str]) -> list[_Block]:
    found: list[_Block] = []
    indent = marker = ""
    first = 0
    for at, line in enumerate(lines):
        fence = _FENCE.fullmatch(line)
        if not fence:
            continue
        if not marker:
            indent, marker, first = fence[1], fence[2], at
        elif fence[1] >= indent and fence[2].startswith(marker) and not fence[3].strip():
            found.append(_Block(first, at, "\n".join(lines[first + 1 : at]), True))
            marker = ""
    if marker:
        found.append(_Block(first, len(lines) - 1, "\n".join(lines[first + 1 :]), False))
    return found


def blocks(body: str) -> list[str]:
    """What each closed fenced block of `body` holds, in order. A fence shown inside a longer one opens none."""
    return [block.text for block in _blocks(_lf(body).split("\n")) if block.closed]


_HTML_BLOCKS = tuple(
    (re.compile(rf" {{0,3}}{opens}", re.IGNORECASE), re.compile(ends, re.IGNORECASE))
    for opens, ends in (
        (r"<(?:pre|script|style|textarea)(?:[\s>]|$)", r"</(?:pre|script|style|textarea)>"),
        (r"<!--", r"-->"),
        (r"<\?", r"\?>"),
        (r"<![a-z]", r">"),
        (r"<!\[CDATA\[", r"\]\]>"),
    )
)
"""How each HTML block that runs on over empty lines opens and ends, by Markdown's rules."""


def left_open(text: str) -> str | None:
    """The first line outside a fence that opens HTML which nothing ends, so that a page shows nothing below it."""
    lines = _lf(text).split("\n")
    past = {at for block in _blocks(lines) for at in range(block.first, block.last + 1)}
    for at, line in enumerate(lines):
        ends = None if at in past else next((ends for opens, ends in _HTML_BLOCKS if opens.match(line)), None)
        if ends is None:
            continue
        last = next((below for below in range(at, len(lines)) if ends.search(lines[below])), None)
        if last is None:
            return line.strip()
        past |= set(range(at, last + 1))
    return None


def as_json(text: str) -> object:
    """`text` parsed as JSON, or None when it is not JSON at all (a shell sample, prose)."""
    try:
        return json.loads(text)
    # `json.loads` fails three ways and only one is a `JSONDecodeError` (itself a `ValueError`): an integer
    # literal past `sys.int_info.str_digits_check_threshold` raises a bare `ValueError`, and nesting deeper
    # than the decoder's recursive descent raises `RecursionError`. Catching only the decode error let a
    # body pick which uncaught exception escaped the tool.
    except (ValueError, RecursionError):
        return None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    made = dict(pairs)
    if len(made) != len(pairs):
        raise ValueError("a key stands twice")
    return made


def _no_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _exact_json(text: str) -> object:
    """As `as_json`, and None also for a repeated key or `NaN`, which no record holds and a parser would hide."""
    try:
        return json.loads(text, object_pairs_hook=_unique, parse_constant=_no_constant)
    except (ValueError, RecursionError):
        return None


# --- The types a field may have -------------------------------------------------------------------------------------


def _cleaned(value: str, info: ValidationInfo) -> str:
    return info.context(value) if info.context else value


Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1), AfterValidator(_cleaned)]
"""Free text, passed through the validation context when that is set: a writer's `clean`."""


class Strict(BaseModel):
    """A model that refuses a field it does not know."""

    model_config = ConfigDict(extra="forbid")


@dataclass(frozen=True)
class _Shape:
    """What a text value must look like: `fits` checks it, and `says` names it in a fault."""

    fits: Callable[[str], object]
    says: str
    short: str
    """The type as the form names it."""

    def _check(self, value: str) -> str:
        if not self.fits(value):
            raise PydanticCustomError("shape", "must be {says}", {"says": self.says})
        return value

    def __get_pydantic_core_schema__(self, source: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
        return core_schema.no_info_after_validator_function(self._check, handler(source))

    def __get_pydantic_json_schema__(self, schema: CoreSchema, handler: GetJsonSchemaHandler) -> dict[str, Any]:
        return {**handler(schema), "format": self.short}


def _name_like(value: str) -> bool:
    kinds = [unicodedata.category(char)[0] for char in value]
    return "L" in kinds and all(kind in "LMN" or char in " .,'-" for char, kind in zip(value, kinds, strict=True))


Line = Annotated[
    Text, _Shape(re.compile(r"[^\x00-\x08\x0a-\x1f\x7f-\x9f\u2028\u2029]+").fullmatch, "one line of text", "text")
]
Ref = Annotated[
    Text,
    _Shape(
        re.compile(r"(?:comment )?#?[^\s`#\x00-\x1f\x7f-\x9f][^\s`\x00-\x1f\x7f-\x9f]*").fullmatch,
        "one comment, by its id or link and no other word",
        "id",
    ),
]
"""One comment of the ticket, as a person or a read names it."""
Token = Annotated[
    Text, _Shape(re.compile(r"[^\s`\x00-\x1f\x7f-\x9f]+").fullmatch, "one word without a back-tick", "word")
]
Id = Annotated[
    Text,
    _Shape(
        re.compile(r"#?[^\W_](?:[\w./:#-]*[^\W_])?").fullmatch,
        "an id of letters, digits and `._/:#-` that ends in a letter or digit",
        "id",
    ),
]
Approach = Annotated[
    Text, _Shape(re.compile(r"[\w.:-]+").fullmatch, "an approach id of letters, digits and `._:-`", "id")
]
Sha = Annotated[
    Text, _Shape(re.compile(r"[0-9a-f]{40}").fullmatch, "a full commit SHA of 40 lower-case hex digits", "full SHA")
]
Person = Annotated[Text, _Shape(_name_like, "one person's name of letters, digits, spaces and `.,'-`", "name")]
SourceRef = Annotated[
    Line,
    _Shape(re.compile(r"(?i:https?)://\w[\w.-]*(?::\d+)?(?:[/?#]\S*)?").fullmatch, "a URL with http or https", "URL"),
]
Version = Annotated[StrictInt, Field(ge=1)]


# --- The record -----------------------------------------------------------------------------------------------------


class Replaced(Strict):
    version: Version
    comment: Line


class Approved(Strict):
    by: Person
    at: Line


class Source(Strict):
    what: Line
    ref: Line


class Record(Strict):
    """One record. `body` holds its kind's own fields, as that kind's model."""

    schema_id: Literal["shipyard.record.v1"] = Field(alias="schema")
    kind: Line
    form: Version
    on: Line
    """What it was written for, as the tracker names it: a ticket or a pull request."""
    name: Id | None
    """Which one it is, for a kind that one ticket holds several of."""
    version: Version | None
    replaces: list[Replaced]
    program: Line
    """The Shipyard version that wrote it."""
    for_: Line | None = Field(alias="for")
    """The person it was written for."""
    approved: Approved | None
    """Who approved it, as the agent reports. It is no permission."""
    sources: list[Source]
    write: Id
    """An id for this one save, so that one save posted twice is one record."""
    body: SerializeAsAny[BaseModel]


_SPAN = re.compile(r"(?<!`)(`+)(?!`)(.+?)(?<!`)\1(?!`)")
"""A code span as Markdown reads it: its marker, then what it holds."""

_WORD = re.compile(rf"(?:{_SPAN.pattern}|\S)+")
"""Text up to the next space outside a code span."""


def _inline(text: str) -> str:
    """`text` with each word that Markdown would change as one code span; a word that is one already stays."""
    return _WORD.sub(lambda match: _word(match[0]), text)


def _word(word: str) -> str:
    if not re.search(r"[`_*<>\[\]\\~]", _SPAN.sub("", word)):
        return word
    start = len(word) - len(word.lstrip("(\"'"))
    end = len(word.rstrip(")\"',;:.!?"))
    # A code span inside it gives up its marks: two spans that touch would run into one.
    return word[:start] + _code(_SPAN.sub(_held, word[start:end])) + word[end:]


def _held(span: re.Match[str]) -> str:
    """What a code span shows: Markdown takes one space off each end, unless there are only spaces."""
    text = span[2]
    return text[1:-1] if text[0] == text[-1] == " " and text.strip(" ") else text


def _code(text: str) -> str:
    """`text` as a code span, which a rich-text tracker gives back unchanged."""
    marker = "`" * (max((len(run) for run in re.findall(r"`+", text)), default=0) + 1)
    pad = " " if text.startswith("`") or text.endswith("`") else ""
    return f"{marker}{pad}{text}{pad}{marker}"


def _bullet(label: str, value: str) -> str:
    return f"- {label}: {value}"


def _titled(title: str, bullets: list[str]) -> str:
    return f"{title}:\n\n" + "\n".join(bullets) if bullets else f"{title}: none"


# --- Execution plan -------------------------------------------------------------------------------------------------


class Reference(Strict):
    branch: Token
    sha: Sha


class Check(Strict):
    id: Id = Field(description="Such as `AC1`; each once")
    kind: Literal["scenario", "metric", "reference", "pipeline", "obligation"] = Field(
        description="`obligation` for a verification obligation, else how the criterion is judged"
    )
    lens: Line | None = Field(default=None, description="The risk lens, for an `obligation` alone")
    check: Line = Field(description="The claim that must hold")
    evidence: Line = Field(description="The test, command or comparison that will show it, by name")


class Profile(Strict):
    start: Token
    build: Token
    gate: Token
    effort: Token


class ReviewAnswer(Strict):
    """What became of one finding of a spec review."""

    review: Ref = Field(description="The id of the comment that holds the review, not the review's own id")
    finding: Id | None = Field(description="null only for a review whose data does not count: one answer for the whole")
    result: Literal["changed", "kept"]
    how: Line = Field(description="What changed, or why it stays")
    by: Literal["person", "agent"]


ReviewAnswers = Annotated[
    list[ReviewAnswer],
    # Left out of the data while it is empty, so that a record without one is as it was before there were reviews.
    Field(
        exclude_if=lambda answers: not answers,
        description="One for each open finding of the task's `# Spec review` comments",
    ),
]


def _given_list(fields: Mapping[str, Any], name: str) -> list[tuple[int, Mapping[str, Any]]]:
    """The entries of a list in the raw fields that are objects, each with its place."""
    given = fields.get(name)
    return [(at, one) for at, one in enumerate(given if isinstance(given, list) else []) if isinstance(one, Mapping)]


def _answer_faults(fields: Mapping[str, Any]) -> list[str]:
    """Each answer to a finding that an earlier answer has, from the raw fields as `_same_ids`."""
    faults: list[str] = []
    seen: set[tuple[str, str | None]] = set()
    for at, answer in _given_list(fields, "answers"):
        review, finding = answer.get("review"), answer.get("finding")
        if not isinstance(review, str) or not isinstance(finding, str | None):
            continue
        one = (review.strip(), finding.strip() if finding else None)
        if one in seen:
            faults.append(f"answers.{at}.finding: an earlier answer has `{shown(one[1])}` of `{shown(one[0])}`")
        seen.add(one)
    return faults


def _answers_printed(answers: list[ReviewAnswer]) -> list[str]:
    """The answers as one part of the half, and no part when there are none."""
    lines = [
        _bullet(
            f"comment {_inline(one.review.removeprefix('comment '))}, {_inline(one.finding or 'the whole review')} "
            f"({one.result}, by {'a person' if one.by == 'person' else 'the agent'})",
            _inline(one.how),
        )
        for one in answers
    ]
    return [_titled("review answers", lines)] if lines else []


class SpecBody(Strict):
    """The parts of an execution plan that a later step acts on; the rest of the plan is text."""

    plan_base_sha: Sha = Field(description="The inspected base commit")
    resolves_bail: Id | None = Field(description="The bail this version answers")
    carried_fixes: list[Line] = Field(description="Finding ids from that bail's parked dispositions")
    standards_exceptions: list[Line] = Field(
        description="Each shape the plan mandates that a standards rule would reject: rule, shape, and the reason "
        "the rule's own exception terms accept"
    )
    docs: list[Line] = Field(description="Docs that must change with the code")
    visual_debug: list[Line] = Field(description="What must be looked at, and how")
    pre_gate_checkpoint: Literal["none", "draft PR", "running preview"] = Field(
        description="Where a person looks before GATE"
    )
    reviewer_orientation: Line | None = Field(
        description="For the repository's own reviewer: what this is really about"
    )
    reference: Reference | None = Field(description="The MVP commit the Task ports from by hand")
    checks: Annotated[list[Check], Field(min_length=1)] = Field(
        description="Every verification obligation and acceptance criterion"
    )
    answers: ReviewAnswers = []
    approach: Approach = "spec"
    profile: Profile = Field(description="Each phase's model, and the effort tier")


def _same_ids(fields: Mapping[str, Any]) -> list[str]:
    """Each check whose id an earlier one has. It takes the raw fields, so that is named beside a field's own fault."""
    faults: list[str] = []
    seen: set[str] = set()
    for at, check in _given_list(fields, "checks"):
        name = check.get("id")
        if isinstance(name, str) and name.strip():
            if name.strip() in seen:
                faults.append(f"checks.{at}.id: `{shown(name.strip())}` stands on an earlier check")
            seen.add(name.strip())
    return faults


def _spec_faults(fields: Mapping[str, Any]) -> list[str]:
    """What is wrong between checks and between answers, from the raw fields as `_same_ids`."""
    faults = _same_ids(fields) + _answer_faults(fields)
    for at, check in _given_list(fields, "checks"):
        obligation = check.get("kind") == "obligation"
        if obligation and check.get("lens") is None:
            faults.append(f"checks.{at}.lens: an obligation names its lens")
        elif check.get("lens") is not None and isinstance(check.get("kind"), str) and not obligation:
            faults.append(f"checks.{at}.lens: only an obligation has a lens")
    return faults


def _spec_printed(body: SpecBody) -> str:
    def listed(values: list[str], separator: str) -> str:
        return separator.join(map(_inline, values)) or "none"

    top = [
        _bullet("plan base", f"`PLAN_BASE_SHA` {_code(body.plan_base_sha)}"),
        # First of all text that could hold the same words: ship greps the file for the first line that has them.
        _bullet("resolves bail", _code(body.resolves_bail) if body.resolves_bail else "none"),
        _bullet("carried fixes", listed(body.carried_fixes, ", ")),
        _bullet("standards exceptions", listed(body.standards_exceptions, "; ")),
        _bullet("docs requiring updates", listed(body.docs, "; ")),
        _bullet("visual-debug obligations", listed(body.visual_debug, "; ")),
        _bullet("pre-gate checkpoint", body.pre_gate_checkpoint),
    ]
    if body.reviewer_orientation:
        top.append(_bullet("reviewer orientation", _inline(body.reviewer_orientation)))
    if body.reference:
        top.append(_bullet("reference", _code(f"{body.reference.branch}@{body.reference.sha}")))

    def flow(*values: str | None) -> str:
        return " → ".join(_inline(value) for value in values if value)

    obligations = [
        f"- {_inline(c.id)}: {flow(c.lens, c.check, c.evidence)}" for c in body.checks if c.kind == "obligation"
    ]
    criteria = [
        f"- {_inline(c.id)} ({c.kind}): {flow(c.check, c.evidence)}" for c in body.checks if c.kind != "obligation"
    ]
    return "\n\n".join(
        [
            "\n".join(top),
            _titled("verification obligations", obligations),
            _titled("tests and acceptance criteria", criteria),
            *_answers_printed(body.answers),
        ]
    )


def _spec_lines(record: Record) -> list[str]:
    return [f"Approach: {cast(SpecBody, record.body).approach}"]


def _spec_closing(record: Record) -> list[str]:
    profile = cast(SpecBody, record.body).profile
    # The approach again: the builder writes it into the PR and sees only this half.
    return [
        *_spec_lines(record),
        f"/sy:ship {_inline(record.on)}",
        f"START {_inline(profile.start)} / BUILD {_inline(profile.build)} / GATE {_inline(profile.gate)}"
        f" / effort {_inline(profile.effort)}",
    ]


# --- Bail to spec ---------------------------------------------------------------------------------------------------


class BailFinding(Strict):
    id: Line
    root_cause_key: Line


class BailBody(Strict):
    """Why a run stopped and what the next plan version must decide. Every field is given: `[]` or null for nothing."""

    id: Id = Field(description="`<task>-v<plan_version>-<phase>-r<gate round, or 0>`")
    kind: Literal[
        "plan-contract", "false-premise", "owner-respec", "recurrence", "blocker-closed", "threshold", "pregate-respec"
    ]
    phase: Literal["START", "BUILD", "GATE", "parent"]
    plan_version: Version = Field(description="The one invalidated")
    reason: Line = Field(description="One sentence: what is wrong with the plan, not what the run did")
    invalidates: list[Line] = Field(
        description="Plan steps, invariants or acceptance criteria, by the plan's own labels"
    )
    findings: list[BailFinding]
    owner_options: list[Line] = Field(
        description="The options the worker or triage listed, with the owner's steer if given"
    )
    anchors: list[Line] = Field(description="The return's ANCHORS")
    pending_fixes: list[Line] = Field(
        description="The bailing round's dispositions files, whose accepted fixes were not applied"
    )
    verdict: list[Line] = Field(description="Verdict files")
    branch: Token | None
    pr: Version | None
    head_sha: Sha | None = Field(
        description="`git rev-parse HEAD` in the recorded build worktree, pushed first; null only without a branch"
    )


def _bail_faults(fields: Mapping[str, Any]) -> list[str]:
    """What is wrong between a bail's fields, where each of them is given."""
    name, version, phase = (fields.get(key) for key in ("id", "plan_version", "phase"))
    faults = []
    if isinstance(name, str) and isinstance(phase, str) and type(version) is int:
        ends = f"-v{version}-{phase}-r"
        if not re.fullmatch(rf".+{re.escape(ends)}[0-9]+", name.strip()):
            faults.append(f"id: must end in `{shown(ends)}<gate round, or 0>`, as `plan_version` and `phase` say")
    if {"branch", "head_sha"} <= fields.keys() and (fields["branch"] is None) != (fields["head_sha"] is None):
        faults.append("head_sha: is null when `branch` is, and only then")
    return faults


def _bail_printed(body: BailBody) -> str:
    # The last release wrote and reads one line of text for these three.
    printed = body.model_dump()
    printed["findings"] = [f"{finding.id} {finding.root_cause_key}" for finding in body.findings]
    printed |= {key: ", ".join(printed[key]) or None for key in ("pending_fixes", "verdict")}
    # One endless line for each value: YAML would fold a long one over lines that no fence is safe from.
    text = yaml.safe_dump({"bail": printed}, sort_keys=False, allow_unicode=True, width=10**9, default_flow_style=None)
    return f"```yaml\n{text.strip()}\n```"


# --- Spec review ----------------------------------------------------------------------------------------------------


class ReviewFinding(Strict):
    id: Id = Field(description="Such as `F1`; each once")
    kind: Literal["gap", "choice"] = Field(
        description="`gap` when evidence shows it, `choice` when only a person can settle it"
    )
    what: Line
    evidence: Line | None = Field(description="The code, data or rule that shows it; null only for a `choice`")


class Reviewed(Strict):
    kind: Literal["spec"]
    version: Version
    comment: Ref


class ReviewBody(Strict):
    """What a colleague found in one posted version of a spec."""

    id: Id = Field(description="As `colab_start` gives it in `review_id`")
    of: Reviewed = Field(description="The version that was reviewed, and its comment")
    agrees: Line | None = Field(
        description="The words this person typed that this version can be built; null when they typed none"
    )
    findings: list[ReviewFinding]


def _review_faults(fields: Mapping[str, Any]) -> list[str]:
    """What is wrong between a review's fields, from the raw fields."""
    faults: list[str] = []
    seen: set[str] = set()
    for at, finding in _given_list(fields, "findings"):
        name = finding.get("id")
        if isinstance(name, str) and name.strip():
            if name.strip() in seen:
                faults.append(f"findings.{at}.id: `{shown(name.strip())}` stands on an earlier finding")
            seen.add(name.strip())
        if finding.get("kind") == "gap" and "evidence" in finding and finding["evidence"] is None:
            faults.append(f"findings.{at}.evidence: a gap names what shows it; without that it is a `choice`")
    name, of = fields.get("id"), fields.get("of")
    version = of.get("version") if isinstance(of, Mapping) else None
    if isinstance(name, str) and type(version) is int:
        ends = f"-v{version}-r"
        if not re.fullmatch(rf".+{re.escape(ends)}[0-9]+", name.strip()):
            faults.append(f"id: must end in `{shown(ends)}<n>`, as `of.version` says")
    return faults


def _review_printed(body: ReviewBody) -> str:
    def evidence(one: ReviewFinding) -> str:
        return f" Evidence: {_inline(one.evidence)}" if one.evidence else ""

    findings = [f"- {_inline(one.id)} ({one.kind}): {_inline(one.what)}{evidence(one)}" for one in body.findings]
    return "\n".join(findings) or "No findings."


def _review_lines(record: Record) -> list[str]:
    of = cast(ReviewBody, record.body).of
    return [
        f"Review of Execution Plan v{of.version}, comment {_inline(of.comment.removeprefix('comment '))}",
        "It is a report for the author: it changes and approves nothing.",
    ]


# --- Working context -------------------------------------------------------------------------------------------------


class Decision(Strict):
    decision: Text
    why: Text | None
    by: Literal["person", "agent"] | None = Field(description="Who settled it; null when that was not recorded")
    from_: Line = Field(alias="from", description="The workflow that recorded it")


class Done(Strict):
    item: Text
    evidence: Text | None


class Option(Strict):
    label: Text
    description: Text | None


class Question(Strict):
    question: Text
    options: list[Option]
    context: Text | None = Field(description="What is needed to act on the answer")
    owner: Line | None = Field(description="Who has to answer it, or null when that is not known")


class RuledOut(Strict):
    option: Text
    why: Text | None


class Finding(Strict):
    text: Text
    link: Line | None


class ShipRun(Strict):
    """Where a `/sy:ship` run stood. In a measured field, null means that it could not be measured."""

    plan_version: Version | None
    plan_comment: Line | None
    branch: Token | None
    pushed_head: Sha | None = Field(description="Measured: the branch's head as this machine last saw it on origin")
    pr: Version | None = Field(description="The PR's number")
    running: Literal["START", "BUILD", "GATE"] | None = Field(description="The phase that ran at the time, or null")
    unpushed_commits: Annotated[StrictInt, Field(ge=0)] | None = Field(description="Measured")
    uncommitted: Literal["yes", "no"] | None = Field(
        description="Measured: a changed or new file in the worktrees the state names"
    )
    unmerged_slices: list[Text] | None = Field(description="Measured: slices with a commit that the branch lacks")
    unfinished_slices: list[Text] | None = Field(
        default=None, description="Every slice that the state does not call integrated, one not begun included"
    )
    bail: Line | None = Field(description="The id of the bail that no plan has resolved yet")


class ContextDraft(Strict):
    id: Line
    filename: Line


class ContextBody(Strict):
    """What a run knew when a person shared it. Code makes it from the run's state; null means "not recorded"."""

    workflow: Token | None
    state_at: Line = Field(description="When the state was last written")
    resume: Line | None = Field(description="The command that resumed the run on its own machine")
    goal: Text | None
    next: Text | None
    decisions: list[Decision]
    done: list[Done]
    open_threads: list[Text]
    questions: list[Question]
    ruled_out: list[RuledOut]
    findings: list[Finding]
    ship: ShipRun | None
    draft: ContextDraft | None = Field(description="The attached copy of the plan's draft")


NOT_RECORDED = "not recorded"
_NOT_KNOWN = "not known"
_BLOCK_START = re.compile(r"(?:#{1,6}|[-+]|\d+[.)]|[-=_]{2,}|\|)(?=\s|$)|<[^\s`]*(?=`)")
"""What would make the start of a line a heading, a list, a rule, a table, or HTML that `_inline` leaves as it is."""


def _items(text: str, label: str = "", depth: int = 0) -> list[str]:
    """Free text as list items: its first line after `label`, and each further line as an item below that one.

    One item a line keeps the lines apart in a rich-text tracker, and no line can open a block of its own there.
    """
    lines = [line.strip() for line in text.splitlines() if line.strip()] or [""]
    shown = []
    for at, line in enumerate(lines):
        start = None if label and at == 0 else _BLOCK_START.match(line)
        rest = line[start.end() :] if start else line
        gap = " " if start and rest and not rest[0].isspace() else ""
        safe = (_code(start[0]) + gap if start else "") + _inline(rest)
        lead = f"{label}: " if label and at == 0 else ""
        shown.append(f"{'  ' * (depth + (at > 0))}- {lead}{safe}")
    return shown


def _item(line: str) -> str:
    """One line of text as a list item that no first word of it can turn into another block."""
    return _items(line)[0]


def _part(title: str, items: Iterable[list[str]]) -> str:
    """One labelled part of the half, each item given as its lines."""
    lines = [line for item in items for line in item]
    return f"{title}:\n\n" + "\n".join(lines) if lines else f"{title}: none recorded"


_SETTLED = {"person": "settled by a person", "agent": "settled by the agent", None: "who settled it is not recorded"}


def _settled(decision: Decision) -> str:
    # A ship marks each decision that a person took, so an unmarked one says something too.
    unmarked = decision.by is None and decision.from_ == "ship"
    return "not marked as a person's decision" if unmarked else _SETTLED[decision.by]


def _slices(names: list[str] | None) -> str:
    return _NOT_KNOWN if names is None else "; ".join(_inline(" ".join(name.split())) for name in names) or "none"


def _ship_items(ship: ShipRun) -> list[str]:
    comment = f", comment {_inline(ship.plan_comment)}" if ship.plan_comment else ""
    return [
        _bullet("plan", f"v{ship.plan_version}{comment}" if ship.plan_version else NOT_RECORDED),
        _bullet("branch", _code(ship.branch) if ship.branch else NOT_RECORDED),
        _bullet("pushed head", _code(ship.pushed_head) if ship.pushed_head else _NOT_KNOWN),
        _bullet("PR", str(ship.pr) if ship.pr else NOT_RECORDED),
        _bullet("running at the time", ship.running or "nothing"),
        _bullet("unpushed commits", _NOT_KNOWN if ship.unpushed_commits is None else str(ship.unpushed_commits)),
        _bullet("uncommitted changes", ship.uncommitted or _NOT_KNOWN),
        _bullet("slices not finished", _slices(ship.unfinished_slices)),
        _bullet("commits of slices not merged", _slices(ship.unmerged_slices)),
        _bullet("unresolved bail", _inline(ship.bail) if ship.bail else "none"),
    ]


def _context_printed(body: ContextBody) -> str:
    def more(text: str | None, label: str) -> list[str]:
        return _items(text or NOT_RECORDED, label, 1)

    top = [
        _bullet("workflow", body.workflow or NOT_RECORDED),
        _bullet("state as of", _inline(body.state_at)),
        _bullet("resumed there with", _code(body.resume) if body.resume else NOT_RECORDED),
        _bullet("draft", f"{_code(body.draft.filename)}, attachment {_code(body.draft.id)}" if body.draft else "none"),
        *_items(body.goal or NOT_RECORDED, "goal"),
        *_items(body.next or NOT_RECORDED, "next"),
    ]
    decisions = (
        [*_items(d.decision), *more(d.why, "why"), f"  - {_settled(d)}, from {_inline(d.from_)}"]
        for d in body.decisions
    )
    questions = (
        [
            *_items(q.question),
            *(
                line
                for option in q.options
                for line in _items(
                    f"{option.label}: {option.description}" if option.description else option.label, "option", 1
                )
            ),
            *more(q.context, "context"),
            *more(q.owner, "owner"),
        ]
        for q in body.questions
    )
    parts = [
        "\n".join(top),
        *([_part("ship", [_ship_items(body.ship)])] if body.ship else []),
        _part("decisions", decisions),
        _part("open questions", questions),
        _part("open threads", map(_items, body.open_threads)),
        _part("done", ([*_items(d.item), *more(d.evidence, "evidence")] for d in body.done)),
        _part("ruled out", ([*_items(r.option), *more(r.why, "why")] for r in body.ruled_out)),
        _part("findings", ([*_items(f.text), *more(f.link, "link")] for f in body.findings)),
    ]
    return "\n\n".join(parts)


def _context_lines(record: Record) -> list[str]:
    at = cast(ContextBody, record.body).state_at
    whose = f"{_inline(record.for_)}'s" if record.for_ else "this"
    return [f"What {whose} run knew at {_inline(at)}", "It is a report, not a decision for you."]


def context_human(body: ContextBody) -> str:
    """The `human` to save a context with: its goal and next step. The lines above them come from the record."""
    return "\n".join([*_items(body.goal or NOT_RECORDED, "Goal"), *_items(body.next or NOT_RECORDED, "Next")])


# --- What a build, a spike and a report leave behind ------------------------------------------------------------------

Url = Annotated[Line, _Shape(re.compile(r"https?://\S+").fullmatch, "a URL", "URL")]


class RoomFinding(Strict):
    answer: Id
    what: Line


RoomFindings = Annotated[
    list[RoomFinding],
    Field(description="What goes against the task's room; `answer`: `<task>/<answer>`"),
]


def _room_findings(found: list[RoomFinding]) -> str:
    return _titled("room findings", [_bullet(_code(one.answer), _inline(one.what)) for one in found])


class RunDecision(Strict):
    decision: Line
    why: Line
    by: Literal["person", "agent"] | None


class RunBody(Strict):
    """What a later plan and the trail take from a finished build; the lessons are text."""

    approach: Approach = Field(description="The plan's, or `unknown`")
    pr: Url | None
    reviewed_sha: Sha | None
    room_findings: RoomFindings
    decisions: list[RunDecision] = Field(
        description="Each accepted deviation, `needs-decision` you resolved, memory refutation and pre-gate-checkpoint "
        "outcome; `by` null when not recorded"
    )
    answers: ReviewAnswers = []


def _run_printed(body: RunBody) -> str:
    top = [
        _bullet("PR", _inline(body.pr) if body.pr else "none"),
        _bullet("reviewed SHA", _code(body.reviewed_sha) if body.reviewed_sha else "none"),
    ]
    decisions = [f"{_item(one.decision)}: {_inline(one.why)} ({_SETTLED[one.by]})" for one in body.decisions]
    return "\n\n".join(
        [
            "\n".join(top),
            _room_findings(body.room_findings),
            _titled("decisions", decisions),
            *_answers_printed(body.answers),
        ]
    )


def _run_lines(record: Record) -> list[str]:
    return [f"Approach: {cast(RunBody, record.body).approach}"]


class PrCheck(Strict):
    id: Id
    result: Literal["passed", "failed", "not run"]
    evidence: Line


class PrBody(Strict):
    """What the review covered and how each check of the plan came out, on the PR itself."""

    reviewed_sha: Sha
    checks: list[PrCheck] = Field(description="Each check of the plan, by its id there")


def _pr_printed(body: PrBody) -> str:
    checks = [_bullet(f"{_inline(one.id)} ({one.result})", _inline(one.evidence)) for one in body.checks]
    return f"{_bullet('REVIEWED_SHA', _code(body.reviewed_sha))}\n\n{_titled('checks', checks)}"


class SpikeBody(Strict):
    """Where a spike's proof is, and what it found against a room; the verdict itself is text."""

    artifact: Line | None = Field(description="Its path or link")
    room_findings: RoomFindings


def _spike_printed(body: SpikeBody) -> str:
    artifact = _bullet("artifact", _inline(body.artifact) if body.artifact else "none")
    return f"{artifact}\n\n{_room_findings(body.room_findings)}"


class ReportBody(Strict):
    """Beside a report ledger's own block, which holds the state: only what that block cannot say."""

    follows: Line | None
    also_seen: list[Line] = Field(
        default=[],
        description="Each other entry that stood when it was made and that no chain of `follows` leads to: what it "
        "decided was taken over then, or named",
    )


# --- An MVP ----------------------------------------------------------------------------------------------------------


class NoFields(Strict):
    """The body of a kind that is text, and that only who approved it and what it came from make a record."""


def _nothing(body: BaseModel) -> str:
    return ""


class OwnerDecision(Strict):
    decision: Line
    why: Line


class Hold(Strict):
    target: Line
    since: Line
    side_effect: Line


class Bug(Strict):
    ticket: Id
    symptom: Line


class Deploy(Strict):
    target: Line
    sha: Sha
    version_check: Line
    smoke: Line


IN_DATA = "in the data below"
"""What an MVP ledger's text says of its lists."""


class MvpLedgerBody(Strict):
    """The whole state of an MVP at one entry. The lists stand in this data alone, and not in the text."""

    follows: Ref | None = Field(description="The id of the entry you build on")
    also_seen: list[Ref] = Field(
        default=[],
        description="The id of each other entry you carried over or left out on purpose, else reads go on naming it",
    )
    change: Literal["rule", "decision", "deploy", "hold", "bug", "harvest"]
    rules: list[Line] = Field(description="Every live rule, verbatim, the brief's included")
    decisions: list[OwnerDecision] = Field(description="Every one so far")
    deploys: list[Deploy] = Field(
        description="Every one so far; `version_check`: what it answered; `smoke`: pass or fail, with numbers"
    )
    hold: Hold | None
    bugs: list[Bug]
    harvest: Sha | None = Field(description="The reference SHA")
    read_on_resume: list[Line] = Field(description="Files with this MVP's rules, beyond the ticket")


def _ledger_printed(body: MvpLedgerBody) -> str:
    held = "none"
    if (hold := body.hold) is not None:
        held = f"{_inline(hold.target)}; since: {_inline(hold.since)}; side_effect: {_inline(hold.side_effect)}"
    return "\n".join(
        [
            _bullet("change", body.change),
            _bullet("hold", held),
            _bullet("harvest", _code(body.harvest) if body.harvest else "none"),
            _bullet("rules, decisions, deploys, bugs, `read_on_resume`", IN_DATA),
        ]
    )


class Shortcut(Strict):
    commits: Annotated[list[Token], Field(min_length=1)]
    what: Line


class MvpReferenceBody(Strict):
    """What a Task cut from an MVP is ported from."""

    branch: Token
    sha: Sha
    shortcuts: list[Shortcut] = Field(description="Those this Task owns")
    mvp: Id = Field(description="The MVP ticket")


def _reference_printed(body: MvpReferenceBody) -> str:
    shortcuts = [f"{_item(one.what)} ({', '.join(map(_code, one.commits))})" for one in body.shortcuts]
    top = [
        _bullet("branch", _code(body.branch)),
        _bullet("reference SHA", _code(body.sha)),
        _bullet("MVP", _inline(body.mvp)),
    ]
    return "\n".join(top) + f"\n\n{_titled('shortcuts', shortcuts)}"


def _reference_lines(record: Record) -> list[str]:
    return ["Approach: mvp"]


class MvpManifestBody(Strict):
    """Which Tasks and groups own an MVP's surface; the rows are text."""

    reference_sha: Sha
    tasks: list[Id] = Field(description="Every Task that owns a row")
    groups: list[Line] = Field(description="Every named group that owns a row")


def _manifest_printed(body: MvpManifestBody) -> str:
    return "\n".join(
        [
            _bullet("reference SHA", _code(body.reference_sha)),
            _bullet("tasks", ", ".join(map(_inline, body.tasks)) or "none"),
            _bullet("groups", "; ".join(map(_inline, body.groups)) or "none"),
        ]
    )


# --- An epic's plan -------------------------------------------------------------------------------------------------

FileName = Annotated[
    Line,
    _Shape(re.compile(r"[^\s/\\]+").fullmatch, "a file's name without its folder and without a space", "file name"),
]


class PlanDecision(Strict):
    decision: Line
    why: Line
    by: Literal["person", "agent"] | None
    ref: Url | None


class RoomAnswers(Strict):
    file: FileName
    state: Literal["saved", "missing", "out of date"]


class _PlanParts(Strict):
    """What a plan's comment holds beside the plan file."""

    decisions: list[PlanDecision] = Field(
        description="Each one still in force; `by` is null when not recorded, and `ref` links to where it was settled"
    )
    not_in_room: list[Line] = Field(default=[], description="`<id>: <what is true>` for each finding the room lacks")
    answers: RoomAnswers | None = Field(default=None, description="The room's saved answers; null only without a room")


class PlanFields(_PlanParts):
    """What a caller gives for a plan. `plan_record.with_plan` reads the file."""

    plan_file: Line = Field(description="The plan file's whole path; `plan-page --help` names what it holds")


class _ReadTask(BaseModel):
    title: str
    state: str
    url: str | None = None


class _ReadPlan(BaseModel):
    """The part of a stored plan that a reader needs. The rest may be of a newer form of the plan file."""

    checkpoint: Version
    tasks: list[_ReadTask]


def _readable(plan: dict[str, Any], info: ValidationInfo) -> dict[str, Any]:
    # A writer has a context, and `plan_record.checked` holds it to all of the plan page's own rules.
    if not info.context:
        _, faults = _validated(_ReadPlan, plan, reading=True)
        if faults:
            raise PydanticCustomError("plan", "{says}", {"says": "; ".join(faults)})
    return plan


class PlanBody(_PlanParts):
    """An epic's whole current plan: the plan file as it was when it was posted, and what stands beside it."""

    plan: Annotated[dict[str, Any], AfterValidator(_readable)]


def _checkpoint_number(fields: Mapping[str, Any]) -> int | None:
    """The number that a plan gives itself, from fields that may be wrong in any way."""
    plan = fields.get("plan")
    number = plan.get("checkpoint") if isinstance(plan, Mapping) else None
    return number if type(number) is int and number > 0 else None


def _plan_printed(body: PlanBody) -> str:
    def settled(one: PlanDecision) -> str:
        return f"{_SETTLED[one.by]}, see {_inline(one.ref)}" if one.ref else _SETTLED[one.by]

    done = [_inline(task["id"]) for task in body.plan["tasks"] if task["state"] == plan_page.DONE]
    decisions = [f"- {_inline(one.decision)}: {_inline(one.why)} ({settled(one)})" for one in body.decisions]
    # The last release looks for these words. Each its own paragraph, as a rich-text tracker joins plain lines.
    parts = [
        f"Plan checkpoint: {body.plan['checkpoint']}",
        f"Done and read: {', '.join(done) or 'none'}",
        _titled("Decisions in force", decisions),
        "\n".join(f"- Not in the room yet: {_inline(one)}" for one in body.not_in_room),
        f"Room answers: {_code(body.answers.file)}, {body.answers.state}" if body.answers else "",
    ]
    return "\n\n".join(part for part in parts if part)


# --- The kinds ------------------------------------------------------------------------------------------------------


class Mark(NamedTuple):
    """What a heading says of its record: the version, or the name, or neither."""

    version: int | None = None
    name: str | None = None

    def __str__(self) -> str:
        parts = [f"v{self.version}" if self.version is not None else "", shown(self.name) if self.name else ""]
        return " ".join(part for part in parts if part)


def _no_lines(record: Record) -> list[str]:
    return []


def _no_faults(fields: Mapping[str, Any]) -> list[str]:
    return []


@dataclass(frozen=True)
class Kind:
    """One kind of record: the fields it holds, the heading it stands under, and the text code prints from it."""

    name: str
    model: type[BaseModel]
    title: str
    """The heading, with `{version}` or `{name}` where they stand."""
    strict: re.Pattern[str]
    """The whole heading line. Its groups are `version` and `name`, where the kind has them."""
    loose: re.Pattern[str]
    """How any heading of this kind opens, at any level and with anything after, such as `v3 (continued)`."""
    printed: Callable[[Any], str]
    """The body as the readable text that opens the collapsed half."""
    lines: Callable[[Record], list[str]] = _no_lines
    """The record's own paragraphs in the open part, under the heading."""
    closing: Callable[[Record], list[str]] = _no_lines
    """The paragraphs after the agent's own text."""
    faults: Callable[[Mapping[str, Any]], list[str]] = _no_faults
    """What is wrong between fields, from the raw fields."""
    name_field: str | None = None
    """The field that holds the record's name."""
    form: int = 1
    """The newest form this Shipyard knows. It rises when an older one could no longer read the body right."""
    by_hand: str | None = "each on a labelled line of its own"
    """How the fields stand in `agent_detail` when the comment is posted without a record; None when it never is."""
    versioned: bool = False
    approvable: bool = False
    tool: str = "post-comment"
    """The tool that saves it."""
    needs_detail: bool = False
    """Whether the fields alone are too little for the next step, so that the agent writes a half of its own."""
    added: Mapping[str, Any] = field(default_factory=dict)
    """Each required field that the form got later, with what a record saved before that is read to say."""
    in_data_only: str | None = None
    """What stands in the data and not in the text, so that a reader of the text has to look there too."""
    own_block: bool = False
    """Whether its state stands in a block of its own, so that an entry counts without a record."""
    carries: str | None = None
    """For a ledger, whose entry says in `follows` which one it was built on: what that one hands to the next."""
    asked: type[BaseModel] | None = None
    """The fields as a caller gives them, where code makes the body from those."""
    numbered: Callable[[Mapping[str, Any]], int | None] | None = None
    """For a kind whose body says its version: that version, from the raw body."""
    speaks: Callable[[Any], str] | None = None
    """For a kind whose open part code prints from the body, its heading first. Then `human` may be empty."""
    large: str | None = None
    """For a kind whose data can fill a comment: how to shorten it. The data has no indent, and may stay out at need."""
    sources: tuple[str, ...] = ()
    """What one of this kind mostly comes from: the words that its form offers. A save takes each of `SOURCES`."""

    @property
    def single(self) -> bool:
        """Whether nothing tells two of this kind on one ticket apart, so that the newest is the current one."""
        return not self.versioned and self.name_field is None

    @property
    def fallback(self) -> str:
        """What a reader does when the data does not count."""
        if self.in_data_only is None:
            return "read its text"
        return f"its {self.in_data_only} stand only in its data: read them there and confirm them with the person"

    def named(self, body: Any) -> str | None:
        """The record's name as its body gives it, or None for a kind without one."""
        return getattr(body, self.name_field) if self.name_field else None

    def heading(self, version: int | None = None, name: str | None = None) -> str:
        """The first line of this kind's comment. The kind says which of the two it needs."""
        return self.title.format(version=version, name=name)

    def match(self, line: str) -> Mark | None:
        """What `line` says when it is this kind's whole heading, else None."""
        return self._mark(self.strict.fullmatch(_heading(line)))

    def opens(self, line: str) -> Mark | None:
        """As `match`, for any heading that only opens like this kind's."""
        return self._mark(self.loose.match(_heading(line)))

    def _mark(self, found: re.Match[str] | None) -> Mark | None:
        if found is None:
            return None
        groups = found.groupdict()
        try:
            return Mark(int(groups["version"]) if groups.get("version") else None, groups.get("name"))
        except ValueError:  # more digits than `int` takes: no version that anybody wrote
            return None


def _single(name: str, title: str, model: type[BaseModel], printed: Callable[[Any], str], **more: Any) -> Kind:
    """A kind whose heading is its title alone. A deeper heading is a person's own, and never opens one.

    One space and no more stands in it, as for `tracker.latest_comment` and the last release: else two readers would
    take two entries for the newest.
    """
    return Kind(
        name=name,
        model=model,
        title=f"# {title}",
        strict=re.compile(rf"# {title}[ \t]*"),
        loose=re.compile(rf"# {title}\b"),
        printed=printed,
        **more,
    )


KINDS: dict[str, Kind] = {
    kind.name: kind
    for kind in (
        Kind(
            name="spec",
            model=SpecBody,
            title="# Execution Plan v{version}",
            strict=re.compile(r"#[ \t]+Execution Plan v(?P<version>\d+)[ \t]*"),
            loose=re.compile(r"#{1,6}[ \t]+Execution Plan v(?P<version>\d+)"),
            printed=_spec_printed,
            lines=_spec_lines,
            closing=_spec_closing,
            faults=_spec_faults,
            by_hand="one bullet for each of `plan base: PLAN_BASE_SHA <sha>`, `resolves bail`, `carried fixes`, "
            "`standards exceptions`, `docs requiring updates`, `visual-debug obligations`, `pre-gate checkpoint` and, "
            "where they apply, `reviewer orientation` and `reference`; then the `verification obligations` and `tests "
            "and acceptance criteria`; last, each its own paragraph, `Approach: <approach>`, `/sy:ship <task>` and "
            "`START <model> / BUILD <model> / GATE <model> / effort <tier>`",
            versioned=True,
            approvable=True,
            needs_detail=True,
            sources=("room answers", "roadmap", "spike verdict", "bail", "mvp reference"),
        ),
        Kind(
            name="bail",
            model=BailBody,
            title="# Bail to spec — {name}",
            strict=re.compile(r"#[ \t]+Bail to spec[ \t]+[—\u2013-][ \t]+`?(?P<name>[^\s`]+)`?[ \t]*"),
            loose=re.compile(r"#{1,6}[ \t]+Bail to spec\b"),
            printed=_bail_printed,
            faults=_bail_faults,
            by_hand="a fenced YAML block, `bail:` with every field of the form under its own name",
            name_field="id",
            sources=("spec", "pr", "findings"),
        ),
        Kind(
            name="review",
            model=ReviewBody,
            title="# Spec review — {name}",
            strict=re.compile(r"#[ \t]+Spec review[ \t]+[—\u2013-][ \t]+`?(?P<name>[^\s`]+)`?[ \t]*"),
            loose=re.compile(r"#{1,6}[ \t]+Spec review\b", re.IGNORECASE),
            printed=_review_printed,
            lines=_review_lines,
            faults=_review_faults,
            by_hand=None,
            name_field="id",
            sources=("spec", "working context"),
        ),
        Kind(
            name="context",
            model=ContextBody,
            title="# Working context v{version}",
            strict=re.compile(r"#[ \t]+Working context v(?P<version>\d+)[ \t]*"),
            loose=re.compile(r"#{1,6}[ \t]+Working context v(?P<version>\d+)"),
            printed=_context_printed,
            lines=_context_lines,
            by_hand=None,
            versioned=True,
            tool="share_context",
        ),
        _single(
            "run",
            "Ship retrospective",
            RunBody,
            _run_printed,
            lines=_run_lines,
            faults=_answer_faults,
            sources=("spec", "bail", "pr record", "usage log", "metrics log"),
        ),
        _single("spike", "Spike verdict", SpikeBody, _spike_printed, sources=("room answers", "roadmap")),
        _single("mvp-brief", "MVP brief", NoFields, _nothing, by_hand=None, approvable=True),
        _single(
            "mvp-ledger",
            "MVP ledger",
            MvpLedgerBody,
            _ledger_printed,
            added={"deploys": []},
            in_data_only="rules, decisions, deploys, bugs and `read_on_resume`",
            carries="rules, decisions, deploys, hold, bugs, harvest and `read_on_resume`",
            sources=("mvp brief",),
        ),
        _single(
            "mvp-reference",
            "MVP reference",
            MvpReferenceBody,
            _reference_printed,
            lines=_reference_lines,
            sources=("mvp brief",),
        ),
        _single(
            "mvp-manifest",
            "MVP coverage manifest",
            MvpManifestBody,
            _manifest_printed,
            approvable=True,
            needs_detail=True,
            sources=("mvp ledger", "mvp reference"),
        ),
        _single(
            "report",
            "Report ledger",
            ReportBody,
            _nothing,
            by_hand=None,
            tool="report-ledger",
            own_block=True,
            carries="state",
        ),
        Kind(
            name="pr",
            model=PrBody,
            title="# Review and acceptance — {name}",
            strict=re.compile(r"#[ \t]+Review and acceptance[ \t]+[—\u2013-][ \t]+`?(?P<name>[^\s`]+)`?[ \t]*"),
            loose=re.compile(r"#[ \t]+Review and acceptance\b"),
            printed=_pr_printed,
            faults=_same_ids,
            sources=("spec", "findings"),
            name_field="reviewed_sha",
            by_hand=None,
            tool="pr_comment",
        ),
        Kind(
            name="plan",
            model=PlanBody,
            title="# Current plan (checkpoint {version}, <date>)",
            strict=re.compile(r"#[ \t]+Current plan \(checkpoint (?P<version>\d+)(?:, [^()]*)?\)[ \t]*"),
            loose=re.compile(r"#{1,6}[ \t]+Current plan \(checkpoint (?P<version>\d+)"),
            printed=_plan_printed,
            by_hand="`Plan checkpoint: <n>`, `Done and read: <every done child so far>`, each decision in force with "
            "its reason, `Not in the room yet: <id>: <what is true>`, and the answers file's name or that it is "
            "missing or out of date, each on a line of its own; `human` is `checkpoint.md`, unchanged",
            versioned=True,
            approvable=True,
            asked=PlanFields,
            numbered=_checkpoint_number,
            speaks=lambda body: plan_page.checkpoint(body.plan),
            large="Shorten the texts in the plan file, `human` or `agent_detail`, and never split the plan.",
            sources=("room answers", "run record", "spike verdict", "bail", "report ledger"),
        ),
    )
}


POSTED = tuple(name for name, kind in KINDS.items() if kind.tool == "post-comment")
"""The kinds that a caller of `post-comment` can ask for."""


def unescaped(text: str) -> str:
    """`text` without the back-slashes that a rich-text tracker adds."""
    return re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", text)


def _heading(line: str) -> str:
    # An escaped `#` stays, as it is no heading.
    return unescaped(line) if line.startswith("#") else line


def _first_line(body: str) -> str:
    return body.lstrip().split("\n", 1)[0].rstrip("\r")


LONG = 2_500
"""How much `shown` keeps of a url or of a tracker's own message, which are of no use when cut as short as a name."""


def shown(value: object, most: int = 80) -> str:
    """A value from outside, safe to put in a message: one line of `most` characters, with anything odd escaped."""
    text = str(value)
    clipped = text[:most] + "…" if len(text) > most else text
    return clipped if clipped.isprintable() else ascii(clipped)


# --- Writing --------------------------------------------------------------------------------------------------------


class Faults(ValueError):
    """All that is wrong with what a writer was given: `each` as a list, and in one message."""

    def __init__(self, each: list[str]) -> None:
        super().__init__("; ".join(each))
        self.each = each


SOURCES = (
    "room answers",
    "roadmap",
    "spec",
    "bail",
    "working context",
    "pr",
    "pr record",
    "run record",
    "findings",
    "usage log",
    "metrics log",
    "artifact",
    "spike verdict",
    "report ledger",
    "mvp brief",
    "mvp ledger",
    "mvp reference",
    "mvp manifest",
    "other",
)
"""What a record can come from. A `roadmap` is an epic's plan, and a `spec` a Task's execution plan."""

SourceWord = Annotated[
    Line,
    # `share_context` names the last tracker record of a run so: its state does not say what that is.
    _Shape({*SOURCES, "tracker record"}.__contains__, f"one of {', '.join(SOURCES)}", "text"),
]


class GivenSource(Strict):
    """A `Source` as a writer gives it. What stands on a ticket already is held to less, so that it stays readable."""

    what: SourceWord
    ref: SourceRef


class Draft(Strict):
    """What a caller gives to save a record, checked: the `record` argument."""

    kind: str
    fields: SerializeAsAny[BaseModel]
    base_version: Version | None = Field(
        default=None, description="The version you read and build on, when the ticket has one"
    )
    approved_by: Person | None = Field(default=None, description="The person who approved it in this session")
    sources: list[GivenSource] = Field(default=[], description="What it came from")

    @property
    def version(self) -> int | None:
        """The version this save makes, or None for a kind without one."""
        numbered = KINDS[self.kind].numbered
        if numbered and self.base_version is None:
            return numbered(self.fields.model_dump())
        return (self.base_version or 0) + 1 if KINDS[self.kind].versioned else None

    @property
    def name(self) -> str | None:
        """The name this save goes by, or None for a kind without one."""
        return KINDS[self.kind].named(self.fields)


class _Unread(BaseModel):
    """Stands in for a body with faults of its own, so that the fields around it are checked too."""


def _validated[M: BaseModel](
    model: type[M], data: object, *, at: str = "", clean: Callable[[str], str] | None = None, reading: bool = False
) -> tuple[M | None, list[str]]:
    """`data` as `model`, or None and every fault, each under its path below `at`."""
    try:
        return model.model_validate(data, context=clean, extra="ignore" if reading else "forbid", by_alias=True), []
    except ValidationError as exc:
        plain = {"missing": "is missing", "extra_forbidden": "is not a field of this form"}
        return None, [
            f"{at}{'.'.join(shown(part) for part in error['loc'])}".rstrip(".")
            + f": {plain.get(error['type'], error['msg'])}"
            for error in exc.errors(include_url=False, include_input=False, include_context=False)
        ]


def _body(
    kind: Kind, fields: object, *, at: str, clean: Callable[[str], str] | None = None, reading: bool = False
) -> tuple[BaseModel | None, list[str]]:
    body, faults = _validated(kind.model, fields, at=at, clean=clean, reading=reading)
    if isinstance(fields, Mapping):
        faults += [at + fault for fault in kind.faults(fields)]
    return (None if faults else body), faults


def _known(kind: object) -> Kind:
    if not isinstance(kind, str) or kind not in KINDS:
        raise ValueError(f"kind: must be one of {', '.join(POSTED)}")
    return KINDS[kind]


def draft(given: object, clean: Callable[[str], str]) -> Draft:
    """The caller's `{kind, fields, base_version, approved_by, sources}`, with `clean` applied to each text value.

    Raises one `Faults` that names every fault, each with the path of its field.
    """
    if not isinstance(given, Mapping):
        raise ValueError("record: must be an object with `kind` and `fields`")
    name = given.get("kind")
    kind = KINDS.get(name) if isinstance(name, str) else None
    faults = [] if kind else [f"kind: must be one of {', '.join(POSTED)}"]
    body: BaseModel | None = None
    if kind:
        body, faults = _body(kind, given.get("fields", {}), at="fields.", clean=clean)
        if not kind.versioned and given.get("base_version") is not None:
            faults.append(f"base_version: a {kind.name} has no version, so leave it out")
        if not kind.approvable and given.get("approved_by") is not None:
            faults.append(f"approved_by: a {kind.name} is not approved by anybody, so leave it out")
    around = {**given, "kind": kind.name if kind else "", "fields": body or _Unread()}
    made, more = _validated(Draft, around, clean=clean)
    if made is None or faults:
        raise Faults(faults + more)
    return made


def mark_of(given: object) -> Mark | None:
    """What the heading says of the record that `given` asks for, read before anything is checked, else None."""
    name = given.get("kind") if isinstance(given, Mapping) else None
    kind = KINDS.get(name) if isinstance(name, str) else None
    if kind is None or not isinstance(given, Mapping):
        return None
    if kind.versioned:
        base, body = given.get("base_version"), given.get("fields")
        if kind.numbered and base is None:
            return Mark(version=kind.numbered(body) if isinstance(body, Mapping) else None)
        return Mark(version=(base or 0) + 1) if base is None or type(base) is int else None
    if kind.single:
        return Mark()
    fields = given.get("fields")
    named = fields.get(kind.name_field) if isinstance(fields, Mapping) else None
    return Mark(name=named.strip()) if isinstance(named, str) else None


def advice(checked: Draft) -> list[str]:
    """What fits the form and is likely to be missed later, for the one who saves it."""
    if checked.kind == "run" and all(source.what != "spec" for source in checked.sources):
        return ["`sources` names no `spec`, so nobody gets from this run to the plan it built."]
    if isinstance(checked.fields, PrBody) and not checked.fields.checks:
        return ["`checks` is empty: when the plan has checks, save this again with the result of each."]
    return _plan_advice(checked) if checked.kind == "plan" else []


def _plan_advice(checked: Draft) -> list[str]:
    body, said = cast(PlanBody, checked.fields), []
    if checked.base_version is None and checked.version != 1:
        said.append(
            f"No `base_version`: the Epic's record starts at the plan's own number, {checked.version}. Nothing to do."
        )
    if body.plan.get("room") and body.answers is None:
        said.append(
            "The plan has a `room` and `answers` is null, so a spec cannot tell whether the saved answers are good: "
            "name their file and its state."
        )
    return said


def new_record(
    checked: Draft,
    *,
    on: str,
    write: str,
    program: str,
    for_: str | None,
    approved_at: str,
    replaces: Iterable[Mapping[str, Any]] = (),
) -> Record:
    """The record that `checked` becomes, with what only the writer knows.

    `on` is the tracker's own reference, `write` an id no other save has, and `replaces` one `{version, comment}` for
    each comment at the base version. Raises `Faults`.
    """
    data = {
        "schema": SCHEMA_ID,
        "kind": checked.kind,
        "form": KINDS[checked.kind].form,
        "on": on,
        "name": checked.name,
        "version": checked.version,
        "replaces": list(replaces),
        "program": program,
        "for": for_,
        "approved": {"by": checked.approved_by, "at": approved_at} if checked.approved_by else None,
        "sources": [source.model_dump() for source in checked.sources],
        "write": write,
        "body": checked.fields,
    }
    record, faults = _validated(Record, data)
    if record is None:
        raise Faults(faults)
    return record


def without_heading(human: str, kind: str, version: int | None = None, name: str | None = None) -> str:
    """`human` without a first line that repeats the heading code writes for this record.

    Raises `ValueError` when it opens with another heading of the kind: the text was written for another record.
    """
    owner = _known(kind)
    text = human.strip()
    line, _, rest = text.partition("\n")
    if owner.match(line.rstrip("\r")) == Mark(version, name):
        return rest.strip()
    if owner.opens(line) is not None:
        own = shown(owner.heading(version, name))
        raise ValueError(
            f"human: opens with {shown(line.strip())}, and this record's heading is {own}. "
            "Code writes the heading: take that line out, and check that the text is this record's"
        )
    return text


class Halves(NamedTuple):
    """A comment's two parts, for the caller that writes the boundary between them."""

    human: str
    agent_detail: str


OWN_WORDS = "In the agent's own words:"
"""Stands above the agent's half where that opens with a list, which would join the last list that code printed."""
_LIST_ITEM = re.compile(r"(?:[-*+]|\d{1,9}[.)])(?:\s|$)")


def compose(record: Record, human: str, agent_detail: str) -> Halves:
    """The whole comment's text around the caller's own: the heading and its lines, the printed fields, the data block.

    `agent_detail` may be empty, and `human` where the kind `speaks`. The data block ends the second half. Raises
    `ValueError` when another kind's `human` is empty, and when it opens with another heading of the kind.
    """
    kind = KINDS[record.kind]
    text = without_heading(human, record.kind, record.version, record.name)
    heading, _, said = kind.speaks(record.body).partition("\n") if kind.speaks else ("", "", "")
    if not text and not said:
        raise ValueError("human: is empty, and a person reads this part")
    # Each its own paragraph: a rich-text tracker joins plain lines that follow each other.
    top = [heading or kind.heading(record.version, record.name)]
    replaced = sorted({entry.version for entry in record.replaces})
    if replaced:
        top.append(f"Supersedes: {', '.join(f'v{version}' for version in replaced)}")
    top += kind.lines(record)
    if record.approved:
        top.append(f"Approved by {record.approved.by}, as the agent reports.")
    printed, own = kind.printed(record.body), agent_detail.strip()
    if printed and _LIST_ITEM.match(own):
        own = f"{OWN_WORDS}\n\n{own}"
    half = [printed, own, *kind.closing(record), block(record)]
    # What code prints comes last: it ends in lists under headings of their own, which the caller's text is no part of.
    open_part = [*top, text, said.strip()]
    return Halves(*("\n\n".join(part for part in parts if part) for parts in (open_part, half)))


def block(record: Record) -> str:
    """`record` as the fenced JSON block that a comment ends with."""
    # A record that is no comment has no entry in `KINDS`.
    kind = KINDS.get(record.kind)
    shape: dict[str, Any] = {"separators": (",", ":")} if kind and kind.large else {"indent": 2}
    data = json.dumps(record.model_dump(by_alias=True), ensure_ascii=False, **shape)
    # In JSON a `<` stands only inside a string, and there no tag of the comment may be opened or closed.
    return f"```json\n{data.replace('<', r'\u003c')}\n```"


def form_text(kind: str) -> str:
    """A kind's form for the agent that fills it: the heading code writes, then each field of `record`.

    Raises `ValueError` for a kind that does not exist.
    """
    owner = _known(kind)
    around = Draft.model_json_schema()
    unused = {"kind", "fields"}
    if not owner.versioned:
        unused.add("base_version")
    if not owner.approvable:
        unused.add("approved_by")
    around["properties"] = {name: prop for name, prop in around["properties"].items() if name not in unused}
    fields = (owner.asked or owner.model).model_json_schema()
    lines = _form_lines(fields, fields.get("$defs", {}))
    words = f"one of {', '.join(owner.sources)}, other" if owner.sources else "`other`"
    around["properties"]["sources"]["description"] += f"; `what` is {words}"
    spoken = ", and the text for a person below it: `human` may be empty" if owner.speaks else ""
    but = " but those with a default" if any("; default " in line for line in lines) else ""
    return "\n".join(
        [
            f"Heading, which code writes: {owner.title.format(version='<N>', name='<id>')}{spoken}",
            f"`fields`, all required{but}; one line for each text; [] or null for none:" if lines else "`fields`: none",
            *lines,
            "Beside `kind` and `fields`:",
            *_form_lines(around, around.get("$defs", {})),
        ]
    )


def _form_lines(schema: Mapping[str, Any], defs: Mapping[str, Any], depth: int = 0) -> list[str]:
    lines = []
    for name, prop in schema["properties"].items():
        nested: list[str] = []
        says = _form_type(prop, defs, nested)
        if name not in schema.get("required", []):
            says += f"; default {json.dumps(prop.get('default'))}"
        described = f": {prop['description']}" if "description" in prop else ""
        lines.append(f"{'  ' * depth}- `{name}` ({says}){described}")
        for ref in nested:
            lines += _form_lines(defs[ref], defs, depth + 1)
    return lines


def _form_type(prop: Mapping[str, Any], defs: Mapping[str, Any], nested: list[str]) -> str:
    """How a field's type reads. A model with a field that needs words goes to `nested`; another reads in place."""
    if "$ref" in prop:
        name = prop["$ref"].rsplit("/", 1)[1]
        inner = defs[name]["properties"]
        if any("description" in field for field in inner.values()):
            nested.append(name)
            return "object"
        return "{" + ", ".join(f"`{key}`: {_form_type(field, defs, nested)}" for key, field in inner.items()) + "}"
    if "anyOf" in prop:
        return " or ".join(_form_type(option, defs, nested) for option in prop["anyOf"])
    if "const" in prop:
        return json.dumps(prop["const"])
    if "enum" in prop:
        return ", ".join(json.dumps(value) for value in prop["enum"])
    if prop["type"] == "array":
        of = _form_type(prop["items"], defs, nested)
        return "list" if of == "text" else f"list of {of}"
    return prop.get("format") or {"string": "text", "integer": "number"}.get(prop["type"], prop["type"])


# --- Reading --------------------------------------------------------------------------------------------------------

State = Literal["checked", "old", "copied", "broken", "newer", "clash"]


@dataclass(frozen=True)
class Found:
    """A comment that stands under a known heading, and what its data is worth. Ask `usable` before using `record`."""

    kind: str
    version: int | None
    name: str | None
    """The version and the name as the heading gives them."""
    state: State
    """`checked`: the data fits. `old`: no data, the form before records. `copied`: the data is another record's.
    `broken`: the data does not fit. `newer`: from a newer Shipyard. `clash`: the version stands more than once."""
    warning: str | None = None
    record: Record | None = field(default=None, repr=False)
    """The data, when it fits its form, in whatever state."""
    write: str | None = None
    """The save that the data names, also when the rest of it could not be read."""
    edited: bool | None = None
    """Whether the comment was changed after it was posted; None when the tracker does not say."""
    comment: str = ""
    author: str = ""
    created: str = ""


def usable(found: Found) -> bool:
    """Whether the record's data counts. In every other case the reader works from the comment's text."""
    return found.state == "checked" and found.edited is not True


def parse(body: str) -> Found | None:
    """What the comment `body` is by itself, or None when it does not open with a known heading.

    Its data is the last fenced block that names this schema, so an older record quoted above it does not count.
    A review is one under any heading, another kind's included: every reader asks here whether a comment is a review.
    """
    line, body = _first_line(body), _lf(body)
    under = next(((kind, mark) for kind in KINDS.values() if (mark := kind.match(line)) is not None), None)
    if (under is None or under[0].name != "review") and (review := _review_with_another_heading(line, body)):
        return review
    return _read(*under, body) if under else None


_REVIEW_DATA = re.compile(r'"kind"\s*:\s*"review"')
"""In a data block that cannot be read: it is a review's. Inside a JSON string the quotes would be escaped."""


def _review_with_another_heading(line: str, body: str) -> Found | None:
    """A review that its first line, or its data, still shows as one: its findings are open until a person answers."""
    review = KINDS["review"]
    named = [(block, data) for block in _blocks(body.split("\n")) if (data := _named(block)) is not None]
    block, data = named[-1] if named else (None, {})
    headed = review.opens(line) is not None
    held = data.get("kind") == review.name or bool(block and not data and _REVIEW_DATA.search(block.text))
    if not headed and not held:
        return None
    read = _read(review, Mark(), body)
    if read.state == "old":  # without the heading too, its data is an example that some other text shows
        return read if headed else None
    return replace(read, state="broken", warning="its heading was changed")


_GONE = "its data is gone: read the entry before it, and confirm that with the person"
_HAD_DATA = re.compile(rf"\bread_on_resume\W*: {IN_DATA}\s*$", re.MULTILINE)
"""The line in an MVP ledger's text that says so. Only code writes it, so an entry that has it had data."""


def _read(kind: Kind, mark: Mark, body: str) -> Found:
    lines, old = body.split("\n"), Found(kind.name, *mark, state="old")
    named = [(block, data) for block in _blocks(lines) if (data := _named(block)) is not None]
    if not named:
        gone = kind.in_data_only is not None and _HAD_DATA.search(body)
        return replace(old, state="broken", warning=_GONE) if gone else old
    block, data = named[-1]
    # Every save has its `write`. A block without one that has text below it is an example that the text shows.
    below = "\n".join(lines[block.last + 1 :]).replace("</details>", "").strip()
    return old if below and '"write"' not in block.text else _judged(kind, mark, data)


def _judged(kind: Kind, mark: Mark, data: dict[str, Any]) -> Found:
    """What `data` is worth under a heading that says `mark`."""
    write = data.get("write")
    found = Found(kind.name, *mark, state="broken", write=write if isinstance(write, str) and write else None)
    form, owner = data.get("form"), data.get("kind")
    if not data:
        return replace(found, warning=f"its data block is damaged or cut: {kind.fallback}")
    if isinstance(owner, str) and owner != kind.name:
        return replace(found, state="copied", warning=f"its data is a {shown(owner)}'s, under this heading")
    if type(form) is int and form > kind.form:
        return replace(
            found,
            state="newer",
            warning=f"written in form {shown(form)}, and this Shipyard knows form {kind.form}: {kind.fallback}, and "
            "update Shipyard",
        )
    record, faults = _fitting(kind, data)
    if record is None:
        named = "; ".join(faults[:3]) + (f"; and {len(faults) - 3} more" if len(faults) > 3 else "")
        then = kind.fallback[:1].upper() + kind.fallback[1:]
        return replace(found, warning=f"its data does not fit the form of a {kind.name}: {named}. {then}")
    written = Mark(record.version, record.name)
    if written != mark:
        return replace(
            found, state="copied", record=record, warning=f"its data is that of {written}, under the heading of {mark}"
        )
    return replace(found, state="checked", record=record)


def _named(block: _Block) -> dict[str, Any] | None:
    """The record data in a block: empty when it names the schema but cannot be read, None when it does not name it."""
    parsed = _exact_json(block.text) if block.closed else None
    if isinstance(parsed, dict):
        return parsed if parsed.get("schema") == SCHEMA_ID else None
    # A JSON object only: a longer fence that shows a whole comment names the schema too, and is no damaged block.
    return {} if block.text.lstrip().startswith("{") and SCHEMA_ID in block.text else None


def _fitting(kind: Kind, data: Mapping[str, Any]) -> tuple[Record | None, list[str]]:
    """The record that `data` holds, or None and every fault."""
    given = data.get("body")
    given = {**kind.added, **given} if isinstance(given, Mapping) else given
    body, faults = _body(kind, given, at="body.", reading=True)
    record, more = _validated(Record, {**data, "body": body or _Unread()}, reading=True)
    faults += more
    if record and body:
        if (record.version is not None) != kind.versioned:
            faults.append(f"version: a {kind.name} has {'a' if kind.versioned else 'no'} version")
        if record.name != kind.named(body):
            faults.append("name: is not the one in the body")
        if kind.numbered and record.version != kind.numbered(body.model_dump()):
            faults.append("version: is not the one in the body")
        if record.approved and not kind.approvable:
            faults.append(f"approved: a {kind.name} is not approved by anybody")
    return (None if faults else record), faults


def _last_record(lines: list[str]) -> _Block | None:
    """The last closed fenced block of a text, when that is a record that fits its form."""
    closed = [block for block in _blocks(lines) if block.closed]
    data = _named(closed[-1]) if closed else None
    kind = KINDS.get(data["kind"]) if data and isinstance(data.get("kind"), str) else None
    return closed[-1] if data and kind and _fitting(kind, data)[0] else None


def ends_in_record(half: str) -> bool:
    """Whether a whole record is the last thing in `half`. Code writes it last, so then nothing below it was cut."""
    lines = _lf(half).rstrip().split("\n")
    last = _last_record(lines)
    return last is not None and last.last == len(lines) - 1


def without_block(half: str) -> str:
    """`half` without its last fenced block, when that block is a record that fits; else `half` as it came.

    It does not ask whose record it is: call it for a comment whose state you know.
    """
    lines = _lf(half).split("\n")
    own = _last_record(lines)
    if own is None:
        return half
    parts = ("\n".join(lines[: own.first]).rstrip(), "\n".join(lines[own.last + 1 :]).lstrip("\n"))
    return "\n\n".join(part for part in parts if part.strip())


Comment = Mapping[str, Any]
"""A comment as a tracker adapter gives it: `id`, `author`, `created`, `body`, and `edited` where it is known."""


def _text(comment: Comment, key: str) -> str:
    value = comment.get(key)
    return "" if value is None else str(value)


_LINK_NUMBER = re.compile(r"\d{1,18}\Z", re.ASCII)


def _ordered(comments: Iterable[Comment]) -> list[Comment]:
    """Oldest first, each id once."""

    def age(comment: Comment) -> tuple[bool, float, str, int, int, str]:
        created, name = _text(comment, "created"), _text(comment, "id")
        # Two of one second: the number that a comment's link ends with grows on each tracker, and an id need not.
        link = _LINK_NUMBER.search(_text(comment, "url"))
        # The length before the id, so that the number 9 comes before 10.
        last = (int(link[0]) if link else 0, len(name), name)
        try:
            when = datetime.fromisoformat(created)
            # Compared as moments: one tracker gives one thread's times in more than one offset.
            seconds = (when if when.tzinfo else when.replace(tzinfo=UTC)).timestamp()
        except (ValueError, OverflowError):
            return True, 0.0, created, *last
        return False, seconds, "", *last

    kept: list[Comment] = []
    seen: set[str] = set()
    for comment in sorted((c for c in comments if isinstance(c, Mapping)), key=age):
        name = _text(comment, "id")
        if name and name in seen:
            continue
        seen.add(name)
        kept.append(comment)
    return kept


@dataclass(frozen=True)
class Standing:
    """The highest version of a kind on a ticket, and every comment that opens with it, oldest first."""

    version: int
    comments: list[Comment]


def highest(comments: Iterable[Comment], kind: str) -> Standing | None:
    """The highest version in any heading that opens like the kind's, a stub such as `v5 (continued)` included.

    None when no comment has one. It asks the heading alone, whatever the data says.
    """
    owner = _known(kind)
    at: dict[int, list[Comment]] = defaultdict(list)
    for comment in _ordered(comments):
        mark = owner.opens(_first_line(_text(comment, "body")))
        if mark and mark.version is not None:
            at[mark.version].append(comment)
    return Standing(max(at), at[max(at)]) if at else None


class Entries(NamedTuple):
    """Every comment that opens with a kind's heading, oldest first. One save that was posted twice counts once."""

    kept: list[Comment]
    place: dict[str, int]
    """Where the entry of each comment stands in `kept`; both ids of a save that was posted twice are here."""


def entries(comments: Iterable[Comment], kind: str) -> Entries:
    owner = _known(kind)
    found = Entries([], {})
    saves: dict[tuple[str, str], int] = {}
    for comment in _ordered(comments):
        body = _text(comment, "body")
        if owner.opens(_first_line(body)) is None:
            continue
        read, at = parse(body), len(found.kept)
        if read and read.kind != kind:  # a review under this kind's heading: as an entry it would hide the real newest
            continue
        if read and read.write:
            at = saves.setdefault((read.write, _lf(body).strip()), at)
        if at == len(found.kept):
            found.kept.append(comment)
        found.place[_text(comment, "id")] = at
    return found


def newest(comments: Iterable[Comment], kind: str) -> Comment | None:
    """The current comment of a kind without version and name: the last one under its heading, whatever its form.

    The last release writes no data, and `# MVP ledger: hold released` is an entry too. So the one that stands below
    such a comment is out of date, however good its data is.
    """
    return next(reversed(entries(comments, kind).kept), None)


def passed_over(
    comments: Iterable[Comment], kind: str, follows: str | None, before: str | None = None
) -> list[Comment] | None:
    """The entries of a ledger that one built on the comment `follows` leaves out: all that came after that.

    `before` is that one's own comment, once it stands. None when `follows` does not stand before it: then nobody can
    say what it left out, and `not_there` says so.
    """
    kept, place = entries(comments, kind)
    until = place.get(before, len(kept)) if before else len(kept)
    if follows is None:
        return kept[:until]
    at = place.get(follows)
    return None if at is None or at >= until else kept[at + 1 : until]


def unseen(
    comments: Iterable[Comment],
    kind: str,
    follows: str | None,
    also_seen: Iterable[str] = (),
    before: str | None = None,
    *,
    cut: bool = False,
) -> list[Comment] | None:
    """As `passed_over`, but each entry that nothing leads to: not `follows`, not `also_seen`, not what those lead to.

    So an entry stays named until a later one has it, whoever left it out first. An entry in the form before records
    says nothing of what it saw: it counts as built on the one before it. Where an entry's data, or the entry that it
    was built on, is gone, the one before it is named too, unless `cut` says that the read may only not show it.
    """
    kept, place = entries(comments, kind)
    until = place.get(before, len(kept)) if before else len(kept)
    if follows is not None and place.get(follows, until) >= until:
        return None
    seen: set[int] = set()
    walked: set[int] = set()
    # An entry, and whether what led to it saw it, or only what lies below it.
    ahead = [(place[one], True) for one in (follows, *also_seen) if one is not None and one in place]
    while ahead:
        at, saw = ahead.pop()
        if at < 0 or at >= until:
            continue
        if saw:
            seen.add(at)
        if at in walked:
            continue
        walked.add(at)
        read = parse(_text(kept[at], "body"))
        if read is None or read.record is None:
            ahead.append((at - 1, cut or read is None or read.state == "old"))
            continue
        on = follows_of(read)
        ahead += [(place[one], True) for one in also_seen_of(read) if one in place]
        if on is not None:
            there = place.get(on, at) < at
            ahead.append((place[on], True) if there else (at - 1, cut))
    return [entry for at, entry in enumerate(kept[:until]) if at not in seen]


def also_seen_of(read: Found) -> list[str]:
    """The other entries that a ledger's entry names as seen."""
    return list(getattr(read.record.body, "also_seen", ())) if read.record else []


def lacks(comments: Iterable[Comment], body: BaseModel, also_seen: Iterable[str]) -> list[tuple[Comment, list[str]]]:
    """Each entry in `also_seen` whose data has what `body`, the fields of an MVP ledger's entry, lacks; and which."""
    kept, place = entries(comments, "mvp-ledger")
    found = []
    for at in sorted({place[one] for one in also_seen if one in place}):
        read = parse(_text(kept[at], "body"))
        theirs = read.record.body if read and read.record else None
        if not isinstance(theirs, MvpLedgerBody) or not isinstance(body, MvpLedgerBody):
            continue
        lists = ("rules", "decisions", "deploys", "bugs", "read_on_resume")
        fields = [name for name in lists if any(one not in getattr(body, name) for one in getattr(theirs, name))]
        fields += [name for name in ("hold", "harvest") if getattr(theirs, name) not in (None, getattr(body, name))]
        if fields:
            found.append((kept[at], fields))
    return found


def follows_of(read: Found) -> str | None:
    """The comment that a ledger's entry says it was built on; None for a first one, and where it has no data."""
    return getattr(read.record.body, "follows", None) if read.record else None


def not_there(follows: str | None) -> str:
    """What to say when the entry that a ledger's entry was built on does not stand before it."""
    return (
        f"`{shown(follows or '')}`, which it was built on, does not stand before it on the ticket. Compare it with the "
        "last entry that does, and give what should still stand in a next entry"
    )


def left_out(comments: Iterable[Comment], read: Found, *, cut: bool = False) -> list[Comment] | None:
    """As `unseen`, for the entry `read`, as its own data says; none when that does not count."""
    if KINDS[read.kind].carries is None or read.record is None or not usable(read):
        return []
    return unseen(comments, read.kind, follows_of(read), also_seen_of(read), read.comment, cut=cut)


class Answered(NamedTuple):
    """One answer to a finding that counts, and the plan or retrospective that gave it."""

    answer: ReviewAnswer
    by: Found


def review_answers(found: Iterable[Found]) -> dict[str, dict[str | None, Answered]]:
    """For each review of a thread, by its comment, the last answer that counts for each finding.

    `found` is `index`'s, oldest first, and an answer counts only from a record that came after the review. Only a
    person can keep a finding, settle a `choice`, or answer under None for a review whose data does not count. In a
    retrospective, which closes a build that went on without them, every answer needs a person.
    """
    answers: dict[str, dict[str | None, Answered]] = {}
    kinds: dict[str, dict[str, str]] = {}
    for read in found:
        if read.kind == "review":
            body = read.record.body if read.record and usable(read) else None
            kinds[read.comment] = {one.id: one.kind for one in body.findings} if isinstance(body, ReviewBody) else {}
            answers[read.comment] = {}
        given = read.record.body if read.record and usable(read) else None
        for one in given.answers if isinstance(given, SpecBody | RunBody) else []:
            kind = kinds.get(one.review, {}).get(one.finding or "")
            by_agent = isinstance(given, SpecBody) and one.result == "changed" and kind == "gap"
            stands = answers.get(one.review, {}).get(one.finding)
            if isinstance(given, RunBody) and stands and stands.by.kind == "spec":
                continue
            if one.review in answers and (one.by == "person" or by_agent):
                answers[one.review][one.finding] = Answered(one, read)
    return answers


def open_findings(found: Iterable[Found]) -> dict[str, list[str]]:
    """Each review of a thread with a finding that no later record answers, by its comment, and those findings' ids.

    The list is empty for a review whose data does not count, and so cannot say what it found: it is open until a
    person answers the whole of it. An edit after its findings were answered makes it such a review.
    """
    found = list(found)
    answers, unanswered = review_answers(found), {}
    for read in (read for read in found if read.kind == "review"):
        given = answers[read.comment]
        body = read.record.body if read.record and usable(read) else None
        if not isinstance(body, ReviewBody):
            if None not in given:
                unanswered[read.comment] = []
        elif left := [one.id for one in body.findings if one.id not in given]:
            unanswered[read.comment] = left
    return unanswered


def _with_open_findings(found: list[Found]) -> list[Found]:
    """`found`, where each review with an open finding says so."""
    unanswered = open_findings(found)

    def says(read: Found) -> str | None:
        if read.kind != "review" or (left := unanswered.get(read.comment)) is None:
            return read.warning
        if left:
            return f"no later plan or build answers {', '.join(map(shown, left))}"
        ask = "its data does not count: show the person its text, and answer it with finding null"
        return f"{read.warning}. {ask}" if read.warning else ask

    return [replace(read, warning=says(read)) for read in found]


def current(comments: Iterable[Comment], on: str, *, cut: bool = False) -> list[Found]:
    """As `index`, with only the `newest` of a kind without version and name. It says when that left an entry out.

    It also says which findings of a review nobody answered. On a page that was `cut`, an entry that is not there may
    stand on the ticket.
    """
    comments = list(comments)
    latest = {name: newest(comments, name) for name, kind in KINDS.items() if kind.single}
    found = []
    # Before the older ones of a kind are left out: an earlier retrospective's answers count too.
    for read in _with_open_findings(index(comments, on)):
        if read.kind in latest and read.comment != _text(latest[read.kind] or {}, "id"):
            continue
        missed = left_out(comments, read, cut=cut)
        if missed is None and not cut:
            read = replace(read, warning=not_there(follows_of(read)))
        for entry in (missed or [])[-1:]:
            other = who(_text(entry, "id"), _text(entry, "author"))
            read = replace(read, warning=f"{other} stands before it, and nothing shows that it had that: read both")
        found.append(read)
    return found


def index(comments: Iterable[Comment], on: str) -> list[Found]:
    """Every record in a ticket's thread, oldest first, judged against the thread and the ticket `on`.

    `comments` come in any order. One save that was posted twice, with the same text, is one record: the oldest.
    """
    found: list[Found] = []
    first: dict[str, tuple[Found, str]] = {}
    for comment in _ordered(comments):
        body = _text(comment, "body")
        read = parse(body)
        if read is None:
            continue
        edited = comment.get("edited")
        read = replace(
            read,
            edited=edited if isinstance(edited, bool) else None,
            comment=_text(comment, "id"),
            author=_text(comment, "author"),
            created=_text(comment, "created"),
        )
        text = _lf(body).strip()
        if read.write and read.write in first:
            original, whole = first[read.write]
            if text == whole:
                continue
            if read.state == "checked":
                read = replace(read, state="copied", warning=f"its data was copied from {_who(original)}")
        elif read.write:
            first[read.write] = (read, text)
        if read.state == "checked" and read.record and read.record.on != on:
            read = replace(
                read,
                state="copied",
                warning=f"written for {shown(read.record.on, LONG)}, this ticket is {shown(on, LONG)}: moved or copied"
                + (f". {KINDS[read.kind].fallback}" if KINDS[read.kind].in_data_only else ""),
            )
        found.append(read)
    clashes = _clashes(found)
    return [_warned(read, clashes.get((read.kind, read.version))) for read in found]


def heading(body: str) -> str:
    """The heading that a comment opens with, or nothing."""
    line = unescaped(_first_line(body)).strip()
    return line if re.match(r"#{1,6}[ \t]", line) else ""


def headed(comments: Iterable[Comment]) -> list[Found]:
    """The entries that `index` leaves out, oldest first: a kind's heading with more after it, and so a text alone.

    It is the rule of `newest` and `highest`. The last release writes `# MVP ledger: hold released`.
    """
    found = []
    for comment in _ordered(comments):
        body = _text(comment, "body")
        marks = ((kind.name, kind.opens(_first_line(body))) for kind in KINDS.values())
        name, mark = next(((name, mark) for name, mark in marks if mark is not None), ("", None))
        if mark is None or parse(body) is not None:
            continue
        author, created = _text(comment, "author"), _text(comment, "created")
        found.append(Found(name, *mark, state="old", comment=_text(comment, "id"), author=author, created=created))
    return found


def one_save(comments: list[Comment]) -> Comment | None:
    """The oldest of `comments` when each is a checked record and all are one save with one text, else None."""
    read = [parse(_text(comment, "body")) for comment in comments]
    if not all(found and found.state == "checked" for found in read):
        return None
    saves = {(found and found.write, _lf(_text(c, "body")).strip()) for found, c in zip(read, comments, strict=True)}
    return _ordered(comments)[0] if len(saves) == 1 else None


def line(found: Found) -> str:
    """One line on a record of a ticket: what it is, its state, whose comment it is, and what is wrong with it."""
    says = f"{' '.join(filter(None, (found.kind, str(Mark(found.version, found.name)))))}: {found.state}, {_who(found)}"
    says = f"{says}. {found.warning}" if found.warning else says
    return f"{says}. Read it with `context_file`" if found.kind == "context" else says


def who(comment: str, author: str) -> str:
    """How a message names a comment, from its id and its author."""
    return f"comment {shown(comment or '(no id)')} by {shown(author or 'an unknown author')}"


def _who(found: Found) -> str:
    return who(found.comment, found.author)


def _clashes(found: list[Found]) -> dict[tuple[str, int | None], str]:
    """What to say of each version that stands more than once and that no later record names whole.

    Under a higher version the clash is still named, and only what to do changes. Of plans that are all in the form
    before records, which never says what it replaces, it then says nothing.
    """
    at: dict[tuple[str, int | None], list[Found]] = defaultdict(list)
    for read in found:
        if KINDS[read.kind].versioned:
            at[read.kind, read.version].append(read)
    replaced: dict[tuple[str, int], set[str]] = defaultdict(set)
    for read in found:
        if usable(read) and read.record and read.record.version is not None:
            for entry in read.record.replaces:
                if entry.version < read.record.version:
                    replaced[read.kind, entry.version].add(entry.comment)
    said = {}
    for (kind, version), reads in at.items():
        if len(reads) < 2 or {read.comment for read in reads} <= replaced[kind, version or 0]:
            continue
        above = max(other or 0 for name, other in at if name == kind)
        settled = above > (version or 0)
        if settled and all(read.state == "old" for read in reads):
            continue
        then = (
            f"v{above} stands above them, so read that and save nothing for this"
            if settled
            else "agree on one, then save the next version on it"
        )
        listed = ", ".join(_who(read) for read in reads[:5])
        more = f" and {len(reads) - 5} more" if len(reads) > 5 else ""
        said[kind, version] = f"v{version} stands {len(reads)} times: {listed}{more}. None of them is chosen: {then}"
    return said


def _warned(read: Found, clash: str | None) -> Found:
    warnings = [clash, read.warning]
    if read.edited and read.state != "old" and read.warning != _GONE:
        warnings.append(f"edited after it was saved, so its data does not count: {KINDS[read.kind].fallback}")
    warning = ". ".join(text for text in warnings if text) or None
    return replace(read, state="clash" if clash else read.state, warning=warning)

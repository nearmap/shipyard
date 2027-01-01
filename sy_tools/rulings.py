"""One reviewer's rulings on a round's findings as two files: the text that people, spec and BUILD read, and its data.

`save` checks the rows that whoever ruled gives, and writes both files, the text printed from the data. `read` takes
the text's path back for `ship_gate_round`. No code reads the text: `read` prints the data again and refuses a text
that is not what comes out. A record rules nothing by itself; only the round log counts.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Callable, Mapping
import json
import os.path
from pathlib import Path
import re
from string import ascii_lowercase
from typing import Annotated, Any, Literal, NamedTuple, cast
import uuid

from pydantic import Field, ValidationError

from . import ship_events
from .records import SCHEMA_ID, Line, Record, Sha, Strict, Text, as_json, shown

KIND = "rulings"
FORM = 1
"""Raised with any change to what `printed` makes of the same data, since `read` compares the two."""
WORDS = {
    "source": ship_events.SOURCES,
    "kind": ship_events.KINDS,
    "severity": ("HIGH", "MED", "LOW", "NIT"),
    "impact": ("breaking", "non-breaking"),
    "escalate": ("none", "owner-choice", "plan-contract"),
}
"""The words each label has. Another one is kept, with a warning."""
SHOWN_IDS = 10
INLINE = (
    "Nothing was written. Give the right path, or that file's rows from the return that named it: as `entry.findings` "
    "with no `rulings`, or, once the pass is recorded, as late `findings`."
)
"""The way out of every file that a round cannot take."""

Clean = Callable[[str], str]
"""A text without the credentials this process holds."""


class Unusable(ValueError):
    """Rows that cannot be saved, or files that a round cannot take. The message names every fault."""


class Row(Strict):
    """One finding and its ruling. A null is what the ruler left out."""

    finding: Line
    source: Line | None = None
    kind: Line | None = None
    severity: Line | None = None
    impact: Line | None = None
    disposition: Literal["accept", "reject"] | None = None
    root_cause_key: Line | None = None
    file: Line | None = None
    line: Line | None = None
    issue: Text
    fix: Text | None = None
    enumerate: Text | None = None
    why: Text | None = None
    escalate: Line = "none"
    options: list[Text] = Field(default=[])
    notes: Text | None = None


ONE_LINE = frozenset(Row.model_fields) - {"issue", "fix", "enumerate", "why", "options", "notes"}


class RulingsBody(Strict):
    reviewed_sha: Sha
    notes: Text | None = None
    rows: Annotated[list[Row], Field(min_length=1)]


class Saved(NamedTuple):
    path: Path
    """The text's; the data stands beside it, under the same name with `.json`."""
    body: RulingsBody
    warnings: list[str]


def save(
    rows: object,
    *,
    reviewed_sha: str,
    notes: str,
    on: str,
    program: str,
    folder: Path,
    clean: Clean,
) -> Saved:
    """Check `rows` and write the two files into `folder`, under a name that no other save has.

    `on` is the task, or the repository when the ruler was told of none. Each text goes through `clean` first. Raises
    one `Unusable` that names every fault, and then writes nothing.
    """

    def cleaned(text: str) -> str:
        # `splitlines` knows every line end; half of a surrogate pair is no character, and no file takes it.
        return clean("\n".join(text.splitlines()).encode(errors="replace").decode()).strip()

    sha, about = reviewed_sha.strip(), _label(on, cleaned)
    faults = []
    if not re.fullmatch(r"[0-9a-f]{40}", sha):
        faults.append("reviewed_sha: must be the full commit SHA that was reviewed, 40 lower-case hex digits")
    if not about:
        faults.append("task: is no text")
    checked, more, warnings = _checked(rows, cleaned)
    if faults or more:
        raise Unusable("No file was written. " + "; ".join(faults + more))
    write = uuid.uuid4().hex
    body = RulingsBody(reviewed_sha=sha, notes=cleaned(notes) or None, rows=checked)
    record = Record.model_validate(
        {
            "schema": SCHEMA_ID,
            "kind": KIND,
            "form": FORM,
            "on": about,
            "name": f"{sha[:12]}-{write}",
            "version": None,
            "replaces": [],
            "program": program,
            "for": None,
            "approved": None,
            "sources": [],
            "write": write,
            "body": body,
        }
    )
    text = printed(body)
    if clean(text) != text:
        raise Unusable("No file was written. A credential stands across two fields: change the words around it")
    data = json.dumps(record.model_dump(by_alias=True), ensure_ascii=False, indent=2) + "\n"
    path = folder / f"{sha}-dispositions-{write}.md"
    # The data first: a text with none beside it is one that somebody wrote by hand.
    for file, content in ((path.with_suffix(".json"), data), (path, text)):
        with file.open("x", encoding="utf-8") as handle:
            handle.write(content)
    return Saved(path, body, warnings)


def printed(body: RulingsBody) -> str:
    """The blocks that a reviewer without the `sy` server writes by hand, each with its finding's place and issue.

    A text's later lines are indented, so that no line of it opens a field or a block.
    """
    blocks = [f"NOTES: {_under(body.notes)}"] if body.notes else []
    for row in body.rows:
        labels = ("finding", "source", "kind", "severity", "impact", "disposition", "root_cause_key")
        # A `;` ends a label there.
        head = [f"{name.upper()}: {(getattr(row, name) or ship_events.NOT_GIVEN).replace(';', ',')}" for name in labels]
        place = ":".join(part for part in (row.file, row.line) if part)
        options = [
            text if text.startswith("(") else f"({ascii_lowercase[at % 26]}) {text}"
            for at, text in enumerate(row.options)
        ]
        lines = {
            "AT": place,
            "ISSUE": row.issue,
            "FIX": row.fix,
            "ENUMERATE": row.enumerate,
            "WHY": row.why,
            "ESCALATE": row.escalate,
            "OPTIONS": "; ".join(options),
            "NOTES": row.notes,
        }
        blocks.append("\n".join(["; ".join(head), *(f"{key}: {_under(text)}" for key, text in lines.items() if text)]))
    return "\n\n".join(blocks) + "\n"


def read(
    paths: list[str],
    reviewed_sha: str | None,
    deferred: list[dict[str, str]] | None,
    recorded: Mapping[str, ship_events.RulingsFile] | None = None,
) -> list[ship_events.RulingsFile]:
    """The files at `paths` for the round over `reviewed_sha`, each accepted row that `deferred` names now `deferred`.

    Raises one `Unusable` that names every file that is missing, cut, changed, without data or of another commit,
    with the other way to give its rows. A None `reviewed_sha` is not compared. A path in `recorded` is one that a
    round has: it is not read again, and which round may name it is for `ship_events` to say.
    """
    files: dict[str, ship_events.RulingsFile] = {}
    faults = []
    for path in dict.fromkeys(os.path.normpath(path.strip()) for path in paths):
        held = (recorded or {}).get(path)
        found = held or _read(path)
        if isinstance(found, str):
            faults.append(f"{shown(path, 300)} {found}")
        elif held is None and reviewed_sha is not None and found.reviewed_sha != reviewed_sha:
            faults.append(
                f"{shown(path, 300)} rules on {found.reviewed_sha}, and this round reviews {shown(reviewed_sha)}"
            )
        elif found.write not in {file.write for file in files.values()}:  # a copy of one that is in already
            files[path] = found
    if not paths:
        raise Unusable(
            "`rulings` names no file. Nothing was written. Leave it out: a pass that found nothing says so with "
            "`findings: []` in `entry`."
        )
    if faults:
        raise Unusable(f"{'; '.join(faults)}. {INLINE}")
    for given in deferred or []:
        path, finding = os.path.normpath(given.get("path", "").strip()), _one_line(given.get("finding", ""))
        row = next((row for row in files[path].rows if row.get("finding") == finding), None) if path in files else None
        if row is not None and row.get("disposition") in ("accept", "deferred"):
            row["disposition"] = "deferred"
            continue
        why = (
            "is not ruled `accept`, and only an accepted finding is deferred"
            if row
            else f"is not in {shown(path, 300)}"
            if path in files
            else f"has {shown(path, 300)} as its `path`, and that is not in `rulings`"
        )
        faults.append(f"deferred: {shown(finding)} {why}")
    if faults:
        raise Unusable(f"{'; '.join(faults)}. Nothing was written.")
    return list(files.values())


def _read(path: str) -> ship_events.RulingsFile | str:
    """As `opened`, with the rows as the round log takes them."""
    record = opened(path)
    if isinstance(record, str):
        return record
    body = cast(RulingsBody, record.body)
    return ship_events.RulingsFile(path, record.write, body.reviewed_sha, [_labels(row) for row in body.rows])


def opened(path: str) -> Record | str:
    """The record of the file at `path`, its `body` a `RulingsBody`, or what is wrong, to stand after its name."""
    text = Path(path)
    try:
        if not text.is_absolute():
            return "is no absolute path"
        if not text.is_file():
            return "is not there"
        data = text.with_suffix(".json")
        if text.suffix != ".md" or not data.is_file():
            return "has no data beside it, so it was written by hand"
        held, shows = as_json(data.read_text(encoding="utf-8")), text.read_text(encoding="utf-8")
    except (OSError, ValueError):  # a path that no file can have, or bytes that are no text
        return "cannot be read"
    if not isinstance(held, dict) or (held.get("schema"), held.get("kind")) != (SCHEMA_ID, KIND):
        return "has damaged or cut data"
    form = held.get("form")
    if type(form) is int and form > FORM:
        return "is from a newer Shipyard"
    try:
        body = RulingsBody.model_validate(held.get("body"))
        record = Record.model_validate({**held, "body": body})
    except ValidationError:
        return "has data that does not fit its form"
    if printed(body) != shows:
        return "was changed after it was written, and its data was not"
    return record


def _labels(row: Row) -> dict[str, Any]:
    """What the round log takes of a row. A label nobody gave is left out: there a missing `impact` is breaking."""
    kept = row.model_dump(exclude={"fix", "enumerate", "why", "options", "notes"}, exclude_none=True)
    if row.escalate == "none":
        del kept["escalate"]
    return kept


def _checked(rows: object, cleaned: Clean) -> tuple[list[Row], list[str], list[str]]:
    """The rows that fit, every fault, and every warning with the findings it is about."""
    if not isinstance(rows, list) or not rows:
        return [], ["rows: must be a list with one row for each finding. With nothing to rule on, save no file"], []
    made = [_taken(row, cleaned) for row in rows]
    warned: defaultdict[str, list[str]] = defaultdict(list)
    for row in _name(made):
        warned["had no `finding`, so they are named here as in the file: use these ids in your return too"].append(
            row["finding"]
        )
    checked, faults = [], []
    for at, row in enumerate(made, 1):
        wrong = _faults(row)
        try:
            checked.append(Row.model_validate({key: value for key, value in row.items() if key != "unknown"}))
        except ValidationError as exc:
            said = {"disposition"} | ({"issue"} if row.get("issue") is None else set())
            typed = [(error["loc"][0], error["msg"]) for error in exc.errors(include_url=False)]
            wrong += [f"`{field}`: {says}" for field, says in typed if row and field not in said]
        faults += [f"row {at} ({shown(row.get('finding'))}): {fault}" for fault in wrong]
        for says in _missing(row):
            warned[says].append(str(row.get("finding")))
    named = Counter(row["finding"] for row in made if isinstance(row.get("finding"), str))
    faults += [f"finding: {shown(name)} stands on {count} rows" for name, count in named.items() if count > 1]
    told = []
    for says, ids in warned.items():
        more = f" and {len(ids) - SHOWN_IDS} more" if len(ids) > SHOWN_IDS else ""
        told.append(f"{', '.join(map(shown, ids[:SHOWN_IDS]))}{more}: {says}")
    return checked, faults, told


def _taken(row: object, cleaned: Clean) -> dict[str, Any]:
    """A row as given, with each text cleaned, each empty one null, and each key that is no field under `notes`.

    A value of a wrong type stays, for the form to refuse. What is no object gives no field at all.
    """
    if not isinstance(row, Mapping):
        return {}

    def text(value: object) -> object:
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            value = str(value)
        return (cleaned(value) or None) if isinstance(value, str) else value

    made: dict[str, Any] = {}
    unknown = []
    for key, value in row.items():
        name = _label(str(key), cleaned)
        if name not in Row.model_fields:
            plain = value if isinstance(value, str) else json.dumps(_inside(value, cleaned), ensure_ascii=False)
            unknown.append((name, f"{name}: {cleaned(plain)}"))
        elif name == "options":
            made[name] = [t for v in value if (t := text(v)) is not None] if isinstance(value, list) else value
        else:
            taken = text(value)
            made[name] = _label(taken, cleaned) or None if name in ONE_LINE and isinstance(taken, str) else taken
    made |= {name: None for name in ship_events.LABELS if ship_events.not_given(made.get(name))}
    if made.get("options") is None:
        made["options"] = []
    made["escalate"] = made.get("escalate") or "none"
    for name, words in WORDS.items():
        if isinstance(made.get(name), str):
            made[name] = next((word for word in words if word.casefold() == made[name].casefold()), made[name])
    if unknown and isinstance(made.get("notes"), str | None):
        made["notes"] = "\n".join([*filter(None, [made.get("notes")]), *(line for _, line in unknown)])
        made["unknown"] = [name for name, _ in unknown]
    return made


def _label(text: str, cleaned: Clean) -> str:
    """`text` as one line. It is cleaned before and after, as a mark taken out of a credential makes it whole."""
    return cleaned(_one_line(cleaned(text)))


def _inside(value: object, cleaned: Clean) -> object:
    """A value for JSON with each text in it cleaned first, since JSON writes a quote in a credential as two marks."""
    if isinstance(value, Mapping):
        return {cleaned(str(key)): _inside(held, cleaned) for key, held in value.items()}
    if isinstance(value, list):
        return [_inside(held, cleaned) for held in value]
    return value if value is None or isinstance(value, (bool, int, float)) else cleaned(str(value))


def _one_line(text: str) -> str:
    # The marks first, but for those that are space: a space that one hid at an edge goes with the others.
    return " ".join(re.sub(r"(?!\s)[\x00-\x1f\x7f-\x9f]", "", text).split())


def _name(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Name each row without an id `F<n>`, by its place, and give those rows."""
    taken = {row["finding"] for row in rows if isinstance(row.get("finding"), str)}
    unnamed = [(at, row) for at, row in enumerate(rows, 1) if row and row.get("finding") is None]
    for at, row in unnamed:
        while f"F{at}" in taken:
            at += 1
        row["finding"] = f"F{at}"
        taken.add(row["finding"])
    return [row for _, row in unnamed]


def _faults(row: Mapping[str, Any]) -> list[str]:
    """What is wrong with a row that the ruler has to settle."""
    if not row:
        return ["must be an object with the finding's fields"]
    faults = [] if row.get("issue") is not None else ["has no `issue`"]
    ruling = row.get("disposition")
    if ruling is None:
        if row["escalate"] == "none":
            faults.append("has no ruling: give `accept` or `reject`, or name why it is escalated in `escalate`")
    elif ruling not in ("accept", "reject"):
        defers = isinstance(ruling, str) and ruling.casefold() in ("defer", "deferred")
        then = "the controller defers, rule `accept` or `reject`" if defers else "give `accept`, `reject` or null"
        faults.append(f"{shown(ruling)} is no ruling: {then}")
    return faults


def _missing(row: Mapping[str, Any]) -> list[str]:
    """What is missing or odd in a row that is taken all the same."""
    ruling, says = row.get("disposition"), []
    if ruling == "accept":
        says += [f"accepted without `{name}`" for name in ("fix", "enumerate") if row.get(name) is None]
    if ruling == "reject" and row.get("why") is None:
        says.append("rejected without `why`")
    if row.get("escalate") == "owner-choice" and not row.get("options"):
        says.append("the owner's choice without `options`")
    if row.get("root_cause_key") is None:
        says.append("no `root_cause_key`, so no later round knows the cause again")
    for name, words in WORDS.items():
        if row.get(name) is None:
            says.append(f"no `{name}`" + (", which counts as breaking" if name == "impact" else ""))
        elif isinstance(row[name], str) and row[name] not in words:
            says.append(f"`{name}` is not one of {', '.join(sorted(words))}")
    return says + [f"{shown(name)} is no field, and went into `notes`" for name in row.get("unknown", [])]


def _under(text: str) -> str:
    return re.sub(r"\n(?=.)", "\n  ", text)

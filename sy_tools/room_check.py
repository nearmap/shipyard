#!/usr/bin/env python3
"""Checks a planning room's exported text against its form and its map, and names each problem by its item's reference.

The form is `skills/colab/references/item-form.md`; the map's rows are in `skills/colab/references/map.md` § Rows.

Commands:
  pixi run --manifest-path "${CLAUDE_PLUGIN_ROOT}/pyproject.toml" room-check <room.md> --map <map's node id>
      <room.md> is the absolute path of the room's markdown export. The map's code is taken from this session's
      newest read of that node.
  pixi run --manifest-path "${CLAUDE_PLUGIN_ROOT}/pyproject.toml" room-check <room.md> --rows <file>
      The same, with the map's code, its rows or a saved reply in a file.

Exit 0 when there is no error (warnings may print), 1 when there is at least one, 2 on bad arguments, a file that
cannot be read, or no usable read of the map; for the last, stderr says what to do.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from itertools import takewhile
import json
import os
from pathlib import Path
import re
import sys
from typing import Any
import unicodedata

from . import stop_guard, usage

END = "End of room."
STATES = {
    "question": ("open", "agreed"),
    "answer": ("proposed", "agreed", "set aside"),
    "fact": ("checked", "to find"),
    "axiom": ("held", "contested"),
    "epic": ("not ready", "ready", "building", "done"),
}
LABELS = {
    "question": ("state", "owner", "affects"),
    "answer": ("state", "for", "against", "yes", "look again"),
    "fact": ("state", "source"),
    "axiom": ("state",),
    "epic": ("state", "owner", "result", "rests on", "next step"),
}
ALL_LABELS = {label for labels in LABELS.values() for label in labels}
# The kinds of item each reference field may name.
TAKES = {
    "for": ("fact", "axiom"),
    "against": ("fact", "axiom"),
    "look again": ("fact", "axiom"),
    "rests on": ("answer",),
    "next step": ("step",),
}
MAP_LINKS = ("for", "against", "rests on")
ITEM_VALUES = ("id", "kind", "state", "again", "label")
KINDS = {"Q": "question", "F": "fact", "A": "axiom", "E": "epic", "W": "word", "L": "later item"}

REF = r"(?:[QE][1-9][0-9]*[a-z]?|[FAWL][1-9][0-9]*)"
ITEM_HEADING = re.compile(rf"### ({REF})\s+(\S.*)")
NEAR_REF = re.compile(r"([QE])([0-9]+)([a-z]?)|([FAWL])([0-9]+)", re.IGNORECASE | re.ASCII)
LIST_ENTRY = re.compile(rf"({REF})|\[({REF})\]\(([^()\s]+)\)")
FENCE = re.compile(r"\s*(`{3,}|~{3,})(.*)")
CHECKED_TO = re.compile(r"Checked to: rev [0-9]+\s*")
YES_REV = re.compile(r", rev [0-9]+: ")
LIST_MARK = re.compile(r"^\s*(?:[-*+]|[0-9]+[.)])(?:\s+|$)")
# A row written as JavaScript: `id` or `from` holds a reference, and `kind` or `to` stands beside it. The drawing's own
# objects, such as `{id: 'E1', row: 0}`, have neither.
JS_ROW = re.compile(rf"""\{{(?=[^{{}}]*\b(?:kind|to)['"]?\s*:)[^{{}}]*?\b(?:id|from)['"]?\s*:\s*(['"`]){REF}\1""")
REPLY = re.compile(r'^\{"(?:verdict|notesForClaude)"', re.MULTILINE)

# Each piece that does not decode may be scanned to the end of the code; a real map has next to none.
MAX_UNREADABLE = 1000
# Sorts after every line of the text.
AFTER_TEXT = sys.maxsize
READ_AGAIN = "read the map again; if a fresh read fails too, save the map's code to a file and pass --rows"
NEVER = datetime.max.replace(tzinfo=UTC)


class NoMapError(Exception):
    """No usable copy of the map; the message says what to do."""


@dataclass(frozen=True)
class Problem:
    line: int
    where: str
    level: str
    what: str


@dataclass(frozen=True)
class Reference:
    ref: str
    target: str
    line: int


@dataclass(frozen=True)
class Yes:
    name: str
    line: int


@dataclass
class Item:
    """One item: `values` holds each field's text by lower-case label, `state` is empty unless its kind has it.

    `unlisted` means that a line of its fields could not be read or is in the wrong place, so its links cannot be told.
    """

    ref: str
    title: str
    line: int
    state: str = ""
    values: dict[str, str] = field(default_factory=dict)
    references: dict[str, list[Reference]] = field(default_factory=lambda: defaultdict(list))
    yeses: list[Yes] = field(default_factory=list)
    unlisted: bool = False

    @property
    def kind(self) -> str:
        return _kind(self.ref)

    @property
    def removed(self) -> bool:
        return self.title.casefold().rstrip(".") == "removed"

    @property
    def marked(self) -> bool:
        return self.values.get("look again", "").casefold() not in ("", "none")


@dataclass
class Room:
    """The parsed text. `unread` holds the references shown by headings that could not be read as items."""

    items: list[Item] = field(default_factory=list)
    unread: set[str] = field(default_factory=set)
    problems: list[Problem] = field(default_factory=list)
    cut: bool = False

    def repeated(self) -> set[str]:
        """The references that are on more than one heading, removed items included."""
        return {ref for ref, count in Counter(item.ref for item in self.items).items() if count > 1}

    def unique(self) -> dict[str, Item]:
        """The items whose reference is on one heading only, removed ones included."""
        repeated = self.repeated()
        return {item.ref: item for item in self.items if item.ref not in repeated}


@dataclass
class Rows:
    """The map's rows. `clashing` holds each id that has two different rows."""

    items: dict[str, dict[str, Any]] = field(default_factory=dict)
    links: dict[tuple[str, str, str], dict[str, Any]] = field(default_factory=dict)
    clashing: set[str] = field(default_factory=set)
    problems: list[Problem] = field(default_factory=list)
    draft: bool = False


@dataclass
class Report:
    problems: list[Problem]
    change: list[dict[str, Any]] = field(default_factory=list)
    add: list[dict[str, Any]] = field(default_factory=list)
    remove: list[dict[str, Any]] = field(default_factory=list)
    draft: bool = False


def parse_room(text: str) -> Room:
    """Read a room's markdown export; what cannot be read is a problem in the result, never skipped in silence."""
    lines = text.replace("\u00a0", " ").split("\n")
    room = Room()
    if END not in lines:
        last = max((n for n, line in enumerate(lines, 1) if line.strip()), default=1)
        room.problems.append(_line_error(last, f'the text stops before "{END}", so the export was cut'))
        room.cut = True
        return room
    _read_end(lines, room)
    fenced = _fenced_lines(lines, room)
    bodies: list[tuple[Item, list[tuple[int, str]]]] = []
    open_item = False
    for number, line in enumerate(lines, 1):
        if number in fenced:
            continue
        if match := ITEM_HEADING.fullmatch(line):
            bodies.append((Item(match[1], match[2].rstrip(), number), []))
            open_item = True
            continue
        heading = _heading(line)
        if heading:
            _report_heading(heading, lines, number, room)
        if heading and heading[0] <= 3 and line.startswith("#"):
            open_item = False
        elif open_item:
            bodies[-1][1].append((number, line))
    for item, body in bodies:
        room.items.append(item)
        if item.kind in LABELS and not item.removed:
            _read_fields(item, body, room)
    return room


def _read_end(lines: list[str], room: Room) -> None:
    end = lines.index(END)
    above = next((n for n in range(end - 1, -1, -1) if lines[n].strip()), end)
    if not CHECKED_TO.fullmatch(lines[above]):
        what = f'the line above "{END}" is not "Checked to: rev <number>": {_quote(lines[above])}'
        room.problems.append(_line_error(above + 1, what))
    below = next((n for n in range(end + 1, len(lines)) if lines[n].strip()), None)
    if below is not None:
        room.problems.append(Problem(below + 1, f"line {below + 1}", "warning", f'text below "{END}"'))


def _fenced_lines(lines: list[str], room: Room) -> set[int]:
    """The numbers of the lines in closed code fences; after one that never closes, every line is a normal line."""
    fenced: set[int] = set()
    mark, start = "", 0
    for number, line in enumerate(lines, 1):
        match = FENCE.fullmatch(line)
        if not match:
            continue
        run, rest = match[1], match[2]
        if not mark:
            # Backticks later on the line make it inline code, which would otherwise hide the items below it.
            if run[0] == "~" or "`" not in rest:
                mark, start = run, number
        elif run.startswith(mark) and not rest.strip():
            fenced.update(range(start, number + 1))
            mark = ""
    if mark:
        room.problems.append(_line_error(start, "a code fence that is never closed"))
    return fenced


def _heading(line: str) -> tuple[int, str] | None:
    """The level and text of a heading at any indentation, in a list or a quote too, or None."""
    bare = LIST_MARK.sub("", line.lstrip().lstrip("> \t"))
    text = bare.lstrip("#")
    level = len(bare) - len(text)
    if not 1 <= level <= 6:
        return None
    # `###Q3 Title` is no heading in markdown, but skipping it would lose the item.
    if text and not text[0].isspace() and not (level == 3 and _near_reference(text)):
        return None
    return level, text.strip()


def _report_heading(heading: tuple[int, str], lines: list[str], number: int, room: Room) -> None:
    level, text = heading
    line, above = lines[number - 1], lines[: number - 1]
    ref = _near_reference(text)
    if ref and (level == 3 or _has_state(lines[number:])):
        room.unread.add(ref)
        room.problems.append(_line_error(number, f"an item heading that cannot be read: {_quote(line)}"))
    elif ref and (level > 1 or any(line.startswith("# ") for line in above)):
        what = f"a heading that starts like an item: {_quote(text)}"
        room.problems.append(Problem(number, f"line {number}", "warning", what))
    elif level == 3 and line.startswith("#"):
        what = f"a heading with no reference: {_quote(text)}"
        room.problems.append(Problem(number, f"line {number}", "warning", what))


def _has_state(below: list[str]) -> bool:
    """Whether a State line, bold or not, comes before the next heading."""
    own = takewhile(lambda line: not _heading(line), below)
    return any(_label(LIST_MARK.sub("", line).replace("*", "")) == "state" for line in own)


def _near_reference(text: str) -> str:
    """The reference a heading's text starts with, in its proper letter case, or an empty string."""
    text = text.lstrip("*_`[(")
    match = NEAR_REF.match(text)
    if not match or text[match.end() :][:1].isalnum() or match[0] == "E2E":
        return ""
    letter, digits, second = (match[1], match[2], match[3]) if match[1] else (match[4], match[5], "")
    return letter.upper() + digits.lstrip("0") + second.lower()


def _read_fields(item: Item, body: list[tuple[int, str]], room: Room) -> None:
    entries = _field_list(_lists(body))
    fields = {line: _label(entry) for line, entry in entries}
    for line, entry in entries:
        label, value = _label(entry), entry.partition(":")[2].strip()
        if label not in LABELS[item.kind]:
            room.problems.append(_error(item, f"a line in the fields that cannot be read: {_quote(entry)}", line))
            item.unlisted = True
            continue
        if label in item.values and label != "yes":
            room.problems.append(_error(item, f"{label.capitalize()} is given more than once", line))
        elif label == "state":
            item.state = value.casefold() if value.casefold() in STATES[item.kind] else ""
            if value and not item.state:
                room.problems.append(_error(item, f"{_quote(value)} is not a state of this kind of item", line))
        item.values.setdefault(label, value)
        if label == "yes":
            if yes := _read_yes(value, line):
                item.yeses.append(yes)
            else:
                room.problems.append(_error(item, f"a Yes that cannot be read: {_quote(value)}", line))
        elif label in TAKES:
            references, readable = _read_references(value, line)
            item.references[label] += references
            if not readable:
                item.unlisted = True
                what = f"{label.capitalize()} is not a list of references: {_quote(value)}"
                room.problems.append(_error(item, what, line))
    _report_misplaced(item, body, fields, room)


def _lists(body: list[tuple[int, str]]) -> list[list[tuple[int, str]]]:
    """Each top-level list, as the line number and text of its unindented lines."""
    lists: list[list[tuple[int, str]]] = []
    marker = ""
    for number, line in body:
        if not line.strip() or line[0].isspace():
            continue
        if line[0] not in "-*" or not (len(line) == 1 or line[1].isspace()):
            marker = ""
            continue
        if line[0] != marker:
            lists.append([])
            marker = line[0]
        lists[-1].append((number, line[1:].strip()))
    return lists


def _field_list(lists: list[list[tuple[int, str]]]) -> list[tuple[int, str]]:
    for entries in lists:
        if any(_label(entry) in ALL_LABELS for _, entry in entries):
            return entries
    return next((entries for entries in lists if _looks_like_field(entries[0][1])), [])


def _label(entry: str) -> str:
    before, colon, _ = entry.partition(":")
    return before.casefold() if colon else ""


def _looks_like_field(entry: str) -> bool:
    before, colon, after = entry.partition(":")
    return bool(colon) and 1 <= len(before.split()) <= 2 and (not after or after[0].isspace())


def _report_misplaced(item: Item, body: list[tuple[int, str]], fields: dict[int, str], room: Room) -> None:
    """Report references under a field's line, and field lines outside the list; `fields` is each line's label."""
    above = ""
    for number, line in body:
        if line.strip() and not line[0].isspace():
            above = fields.get(number, "")
        if number in fields:
            continue
        entry = LIST_MARK.sub("", line).strip()
        label, value = _label(entry), entry.partition(":")[2].strip()
        nested, whole = _read_references(entry, number)
        references, readable = _read_references(value, number) if label in LABELS[item.kind] else ([], False)
        what = ""
        if above in TAKES and whole and {new.ref for new in nested} - {own.ref for own in item.references[above]}:
            what = f"{above.capitalize()} has references on a line of their own: {_quote(entry)}"
        elif references and readable and label in MAP_LINKS and label not in item.values:
            what = f"a line outside the fields: {_quote(entry)}"
        if what:
            item.unlisted = True
            room.problems.append(_error(item, what, number))
        elif (references and readable and label == "look again") or (
            item.kind == "answer" and label == "yes" and _read_yes(value, number)
        ):
            room.problems.append(_warning(item, f"a line outside the fields: {_quote(entry)}", number))


def _read_references(value: str, line: int) -> tuple[list[Reference], bool]:
    """The references in a field's value, and whether every part of it could be read; an empty value can."""
    if value.casefold() in ("", "none"):
        return [], True
    parts = _split_list(value)
    matches = [match for part in parts if (match := LIST_ENTRY.fullmatch(part.strip()))]
    references = [Reference(match[1] or match[2], match[3] or "", line) for match in matches]
    return references, len(matches) == len(parts)


def _split_list(value: str) -> list[str]:
    """Split on the commas outside brackets."""
    parts, start, depth = [], 0, 0
    for at, char in enumerate(value):
        if char in "[(":
            depth += 1
        elif char in "])":
            depth -= 1
        elif char == "," and depth <= 0:
            parts.append(value[start:at])
            start = at + 1
    return [*parts, value[start:]]


def _read_yes(value: str, line: int) -> Yes | None:
    name, _, rest = value.partition(",")
    # The date may hold a comma, so it ends at the rev and not at the next comma.
    rev = YES_REV.search(rest)
    if not rev:
        return None
    name, date = _name(name), rest[: rev.start()].strip()
    quoted = rest[rev.end() :].strip()
    words = quoted[1:-1].strip()
    if not (name and date and words and quoted[0] in '"“”' and quoted[-1] in '"“”'):
        return None
    return Yes(name, line)


def read_rows(text: str) -> Rows:
    """Read the rows in the map's code, in pasted row lines, or in a saved reply of the doc server.

    Only JSON objects are decoded. A row that is not JSON is a problem in the result; other code is not interpreted.
    Raises `NoMapError` for a reply that holds no code.
    """
    code, draft = _published(text) or (text, False)
    rows = Rows(draft=draft)
    unreadable = 0
    at = code.find("{")
    while at >= 0:
        value, end = None, at + 1
        if (key := _first_key(code, at)) is not None:
            value, end = _decode(code, at)
            _take_rows(value, rows)
            unreadable += value is None
        if value is None and (key in ("id", "from") or JS_ROW.match(code, at)):
            rows.problems.append(_bad_row(code[at : at + 200]))
        if unreadable > MAX_UNREADABLE:
            rows.problems.append(Problem(AFTER_TEXT, "map", "error", "too much of the code cannot be read"))
            break
        at = code.find("{", end)
    if not (rows.items or rows.links or rows.problems):
        rows.problems.append(Problem(AFTER_TEXT, "map", "error", "no rows found"))
    return rows


def _take_rows(value: object, rows: Rows) -> None:
    """Add every row in a decoded value, at any depth."""
    waiting = [value]
    while waiting:
        value = waiting.pop()
        if isinstance(value, list):
            waiting += reversed(value)
        if not isinstance(value, dict) or _take_row(value, rows):
            continue
        if next(iter(value), None) in ("id", "from"):
            rows.problems.append(_bad_row(_json(value)))
        # A wrapper round the rows: look inside it.
        waiting += reversed(value.values())


def _take_row(row: dict[str, Any], rows: Rows) -> bool:
    """Add an object that is an item's or a link's row; False when it is neither."""
    ref = row.get("id")
    if isinstance(ref, str):
        if not all(isinstance(row.get(key), str) for key in ITEM_VALUES):
            rows.problems.append(_bad_row(_json(row)))
        elif rows.items.setdefault(ref, row) != row and ref not in rows.clashing:
            rows.clashing.add(ref)
            what = "the map has two different rows for it"
            rows.problems.append(Problem(AFTER_TEXT, _plain(ref) or "map", "error", what))
        return True
    source, to, how = row.get("from"), row.get("to"), row.get("how")
    if not (isinstance(source, str) and isinstance(to, str)):
        return False
    if isinstance(how, str):
        rows.links[source, to, how] = row
    else:
        rows.problems.append(_bad_row(_json(row)))
    return True


def _bad_row(text: str) -> Problem:
    return Problem(AFTER_TEXT, "map", "error", f"a row that does not decode: {_quote(text)}")


def _first_key(code: str, at: int) -> str | None:
    """The first key of the JSON object that may start at the brace at `at`, or None when none does."""
    key_at = _skip_space(code, at + 1)
    if code[key_at : key_at + 1] != '"':
        return None
    key, end = _decode(code, key_at)
    return key if isinstance(key, str) and code.startswith(":", _skip_space(code, end)) else None


def _skip_space(text: str, at: int) -> int:
    while text[at : at + 1].isspace():
        at += 1
    return at


def _decode(text: str, at: int) -> tuple[Any, int]:
    """The JSON value at `at` and where it ends, or None and the next character when there is none."""
    try:
        return json.JSONDecoder().raw_decode(text, at)
    except (ValueError, RecursionError):
        return None, at + 1


def _reply(text: str) -> dict[str, Any] | None:
    """The doc server's reply in `text`, empty when it does not decode; None when no line starts one."""
    start = REPLY.search(text)
    if not start:
        return None
    reply, _ = _decode(text, start.start())
    return reply if isinstance(reply, dict) else {}


def _published(text: str) -> tuple[str, bool] | None:
    """The map's published code in a reply, and whether a draft is open; None when `text` holds no reply."""
    reply = _reply(text)
    if reply is None:
        return None
    value = reply.get("value")
    if not isinstance(value, dict) or not isinstance(value.get("code"), str):
        raise NoMapError(f"the reply holds no code for the map: {READ_AGAIN}")
    return value["code"], value.get("draft") is not None


# A moment in the session: a record's time, its line in the transcript, and the block's place in the record.
Moment = tuple[datetime, int, int]


@dataclass
class Call:
    name: str
    reads_map: bool
    at: Moment
    answered: Moment | None = None
    failed: bool = False
    reply: str = ""


def map_code(transcripts: list[Path], node: str) -> str:
    """The reply to the newest read of `node` in `transcripts`; `read_rows` takes the code out of it.

    Raises `NoMapError` when there is no such read, it failed, or the map may have changed since.
    """
    calls, broken = _calls_naming(transcripts, node)
    reads = [call for call in calls if call.reads_map]
    if not reads:
        raise NoMapError(f"this session has no read of the map: {READ_AGAIN}")
    read = max(reads, key=lambda call: call.at)
    if read.answered is None:
        raise NoMapError(f"the newest read of the map has no reply: {READ_AGAIN}")
    for write in calls:
        # A write that was still open when the map was read may have landed after it.
        if _is_write(write) and (write.answered is None or write.answered > read.at):
            raise NoMapError(f"the map may have changed since it was read: {READ_AGAIN}")
    if any(at > read.at for at in broken):
        raise NoMapError(f"a later line that names the map cannot be read: {READ_AGAIN}")
    if read.reply.lstrip().startswith("<persisted-output>"):
        raise NoMapError("the reply was too long and was saved to a file: pass that file with --rows")
    if read.failed or _published(read.reply) is None:
        raise NoMapError(f"the newest read of the map failed: {READ_AGAIN}")
    return read.reply


def _is_map_read(name: str, given: dict[str, Any], node: str) -> bool:
    ref, payload = given.get("ref"), given.get("payload")
    # A read with a kind returns a picture, a search or a piece of text.
    partial = isinstance(payload, dict) and payload.get("kind") is not None
    return name.endswith("__read") and isinstance(ref, dict) and ref.get("id") == node and not partial


def _is_write(call: Call) -> bool:
    if call.name.rpartition("__")[2] in ("read", "query", "guide", "export"):
        return False
    return (_reply(call.reply) or {}).get("verdict") != "deny"


def _calls_naming(transcripts: list[Path], node: str) -> tuple[list[Call], list[Moment]]:
    """Every MCP call whose input holds `node`, and the moment of every unreadable line that holds it."""
    calls: dict[str, Call] = {}
    uses: dict[str, dict[str, Any]] = {}
    broken: list[Moment] = []
    for path in transcripts:
        for time, number, line, row in _records(path):
            if row is None:
                if node in line:
                    broken.append((time, number, 0))
                continue
            asked: dict[str, dict[str, Any]] = {}
            stop_guard.results(row, asked)
            for block, (call_id, use) in enumerate(asked.items()):
                name, given = str(use.get("name")), use.get("input")
                names_map = isinstance(given, dict) and node in json.dumps(given, ensure_ascii=False)
                # A subagent's transcript can repeat the calls of the one that started it.
                if name.startswith("mcp__") and names_map and call_id not in calls:
                    uses[call_id] = use
                    calls[call_id] = Call(name, _is_map_read(name, given, node), (time, number, block))
            for block, (_, result) in enumerate(stop_guard.results(row, uses) if not asked else []):
                call = calls.get(str(result.get("tool_use_id")))
                if call and call.answered is None:
                    call.answered = (time, number, block)
                    call.failed = result.get("is_error") is True
                    call.reply = stop_guard.text_of(result.get("content"))
    return list(calls.values()), broken


def _records(path: Path) -> Iterator[tuple[datetime, int, str, dict[str, Any] | None]]:
    """Each line's time, number, text and record, None when it cannot be parsed.

    A line with no time of its own takes the next one in the file, so a torn last line counts as the newest.
    """
    waiting: list[tuple[int, str, dict[str, Any] | None]] = []
    with path.open(encoding="utf-8", errors="replace", newline="\n") as lines:
        for number, line in enumerate(lines, 1):
            row = _record(line)
            waiting.append((number, line, row))
            if time := _time(row):
                yield from ((time, *entry) for entry in waiting)
                waiting = []
    yield from ((NEVER, *entry) for entry in waiting)


def _record(line: str) -> dict[str, Any] | None:
    try:
        row = json.loads(line)
    except (ValueError, RecursionError):
        return None
    return row if isinstance(row, dict) else None


def _time(row: dict[str, Any] | None) -> datetime | None:
    try:
        time = datetime.fromisoformat(str((row or {}).get("timestamp")))
    except ValueError:
        return None
    return time.replace(tzinfo=time.tzinfo or UTC)


def check(room: Room, rows: Rows) -> Report:
    """Every problem in the room and its map, in document order, with the map rows that need to change."""
    if room.cut:
        return Report(room.problems, draft=rows.draft)
    report = Report([*room.problems, *rows.problems], draft=rows.draft)
    for rule in (_check_repeats, _check_references, _check_gaps, _check_answers, _check_questions, _check_epics):
        report.problems += rule(room)
    report.problems += _check_targets(room)
    if rows.items or rows.links:
        _compare_items(room, rows, report)
        _compare_links(room, rows, report)
    report.problems.sort(key=lambda problem: problem.line)
    return report


def _check_repeats(room: Room) -> Iterator[Problem]:
    seen: Counter[str] = Counter()
    for item in room.items:
        seen[item.ref] += 1
        if seen[item.ref] == 2:
            yield _error(item, "this reference is on more than one heading")


def _check_references(room: Room) -> Iterator[Problem]:
    """What each reference field names, and the question or epic each answer or step belongs to."""
    present = {item.ref for item in room.items} | room.unread
    unique = room.unique()
    removed = {ref for ref, item in unique.items() if item.removed}
    for item in room.items:
        if item.kind in ("answer", "step"):
            parent = item.ref[:-1]
            if parent not in present:
                yield _error(item, f"its {_kind(parent)} {parent} has no heading")
            elif parent in removed and not item.removed:
                yield _warning(item, f"its {_kind(parent)} {parent} is removed")
        marks = {mark.ref for mark in item.references["look again"]}
        for label, references in item.references.items():
            for ref, line in {reference.ref: reference.line for reference in references}.items():
                names = f"{label.capitalize()} names {ref}, "
                if ref not in present:
                    yield _error(item, f"{names}which no heading has", line)
                elif _kind(ref) not in TAKES[label]:
                    yield _error(item, f"{names}which it does not take", line)
                elif label == "next step" and ref[:-1] != item.ref:
                    yield _error(item, f"{names}a step of another epic", line)
                elif ref in removed and (label in ("rests on", "next step") or (label == "for" and ref not in marks)):
                    yield _warning(item, f"{names}which is removed", line)


def _check_gaps(room: Room) -> Iterator[Problem]:
    """The fields an item must have and does not."""
    unique = room.unique()
    for item in room.items:
        for label in LABELS.get(item.kind, ()) if not item.removed else ():
            gap = _gap(item, label)
            allowed = (
                label == "yes"
                or (label == "look again" and gap == "missing")
                or (label in ("for", "against") and gap == "empty")
                or (label == "source" and item.state != "checked")
                or (label in ("state", "source") and item.ref not in unique)
            )
            if gap and not allowed:
                yield _warning(item, f"{label.capitalize()} is {gap}")


def _gap(item: Item, label: str) -> str:
    """Why the field says nothing, or an empty string; "none" is an answer except where a name or a result must be."""
    value = item.values.get(label)
    if value is None:
        return "missing"
    if value.casefold() == "none" and label in ("owner", "result", "source"):
        return '"none"'
    return "" if value else "empty"


def _check_answers(room: Room) -> Iterator[Problem]:
    unique = room.unique()
    said_yes: set[tuple[str, str]] = set()
    for item in unique.values():
        parent = item.ref[:-1]
        for yes in item.yeses:
            person = (parent, yes.name.casefold())
            if person in said_yes:
                yield _warning(item, f"a second Yes from {_plain(yes.name)} under {parent}", yes.line)
            said_yes.add(person)
        if item.kind != "answer" or item.state != "agreed":
            continue
        for reference in {reference.ref: reference for reference in item.references["for"]}.values():
            basis = unique.get(reference.ref)
            if basis and basis.state in ("contested", "to find"):
                yield _warning(item, f"agreed, but {basis.ref} is {basis.state}", reference.line)
        question = unique.get(parent)
        if question and not question.removed:
            yield from _check_yeses(item, question)


def _check_yeses(answer: Item, question: Item) -> Iterator[Problem]:
    unknown = [label.capitalize() for label in ("owner", "affects") if _gap(question, label)]
    if unknown:
        what = f"agreed, but cannot tell whose yes is needed: {question.ref} has no {' or '.join(unknown)}"
        yield _warning(answer, what)
        return
    needed = _names(question.values["owner"]) | _names(question.values["affects"])
    given = {yes.name.casefold() for yes in answer.yeses}
    lacking = [name for key, name in needed.items() if key not in given]
    if lacking:
        yield _warning(answer, f"agreed without a Yes from {_plain(', '.join(lacking))}")


def _check_questions(room: Room) -> Iterator[Problem]:
    unique = room.unique()
    unclear = {ref[:-1] for ref in room.repeated() | room.unread if _kind(ref) == "answer"}
    answers: dict[str, list[Item]] = defaultdict(list)
    for item in unique.values():
        if item.kind == "answer" and not item.removed:
            answers[item.ref[:-1]].append(item)
    for item in unique.values():
        if item.kind != "question":
            continue
        states = Counter(answer.state for answer in answers[item.ref])
        settled = states["agreed"] == 1 and states["set aside"] == len(answers[item.ref]) - 1
        if item.state == "agreed" and not settled and item.ref not in unclear:
            yield _warning(item, "agreed, but not with exactly one agreed answer and every other set aside")
        if item.state == "open" and states["agreed"]:
            yield _warning(item, "open, but it has an agreed answer")


def _check_epics(room: Room) -> Iterator[Problem]:
    unique = room.unique()
    steps = {item.ref for item in room.items if item.kind == "step" and not item.removed} | room.unread
    step_count = Counter(ref[:-1] for ref in steps if _kind(ref) == "step")
    owned: Counter[str] = Counter()
    for item in unique.values():
        if item.kind != "epic" or item.removed:
            continue
        count = step_count[item.ref]
        if count and not 2 <= count <= 7:
            yield _warning(item, f"an epic has 2 to 7 steps, this one has {count}")
        if item.state != "done" and not _gap(item, "owner"):
            for key, name in _names(item.values["owner"]).items():
                owned[key] += 1
                if owned[key] == 3:
                    yield _warning(item, f"a third epic for {_plain(name)} that is not done")
        for reference in item.references["rests on"] if item.state == "ready" else ():
            answer = unique.get(reference.ref)
            if not answer or answer.removed or answer.kind != "answer":
                continue
            if answer.state != "agreed":
                yield _warning(item, f"ready, but {answer.ref} is not agreed", reference.line)
            elif answer.marked:
                yield _warning(item, f"ready, but {answer.ref} is marked look again", reference.line)


def _check_targets(room: Room) -> Iterator[Problem]:
    """Links that cannot all land on their item: one reference with two heading ids, or one id for two references."""
    id_of: dict[str, str] = {}
    ref_of: dict[str, str] = {}
    links = [ref for item in room.items for references in item.references.values() for ref in references]
    reported: set[object] = set()
    for link in sorted(links, key=lambda link: link.line):
        heading_id = link.target.rpartition("#")[2] if "#" in link.target else ""
        if not heading_id:
            continue
        if id_of.setdefault(link.ref, heading_id) != heading_id and link.ref not in reported:
            reported.add(link.ref)
            yield Problem(link.line, link.ref, "warning", "linked to two different headings")
        first = ref_of.setdefault(heading_id, link.ref)
        if first != link.ref and (heading_id, link.ref) not in reported:
            reported.add((heading_id, link.ref))
            yield Problem(link.line, link.ref, "warning", f"linked to the same heading as {first}")


def _compare_items(room: Room, rows: Rows, report: Report) -> None:
    unique = room.unique()
    unclear = _unclear(room)
    drawn = {ref: item for ref, item in unique.items() if item.kind in STATES and not item.removed}
    for ref, item in drawn.items():
        row = rows.items.get(ref)
        again = "yes" if item.marked else ""
        if ref in rows.clashing:
            continue
        if row is None:
            report.problems.append(_error(item, "the map has no row for it"))
            values = (ref, item.kind, item.state, again, item.title)
            report.add.append(dict(zip(ITEM_VALUES, values, strict=True)))
            continue
        wanted = {"kind": item.kind, "again": again} | ({"state": item.state} if item.state else {})
        if item.unlisted and "look again" not in item.values:
            # The line that could not be read may be the mark.
            del wanted["again"]
        wrong = {key: value for key, value in wanted.items() if row[key] != value}
        for key, value in wrong.items():
            what = f'the map has {key} {_quote(row[key])}, the text has "{value}"'
            report.problems.append(_error(item, what))
        if wrong:
            report.change.append(row | wrong)
        if _label_comparable(item.title) and _straight(row["label"]) != _straight(item.title):
            what = f"the map's label is {_quote(row['label'])}, the title is {_quote(item.title)}"
            report.problems.append(_warning(item, what))
    for ref, row in rows.items.items():
        if ref not in drawn and ref not in unclear:
            line = unique[ref].line if ref in unique else AFTER_TEXT
            what = "the map has a row that the text does not call for"
            report.problems.append(Problem(line, _plain(ref) or "map", "error", what))
            report.remove.append(row)


def _compare_links(room: Room, rows: Rows, report: Report) -> None:
    unique, repeated = room.unique(), room.repeated()
    unclear = _unclear(room) | {ref for ref, item in unique.items() if item.unlisted}
    wanted = {
        (reference.ref, item.ref, label): None
        for item in unique.values()
        for label in MAP_LINKS
        for reference in item.references[label]
        if reference.ref not in repeated and item.ref not in unclear
    }
    extra: dict[tuple[str, str], list[str]] = defaultdict(list)
    for source, to, how in rows.links:
        if (source, to, how) not in wanted and source not in repeated and to not in unclear:
            extra[source, to].append(how)
    for source, to, how in wanted:
        if (source, to, how) in rows.links:
            continue
        if extra[source, to]:
            live = extra[source, to].pop(0)
            what = f'the map links it from {source} as {_quote(live)}, the text as "{how}"'
            report.change.append(rows.links[source, to, live] | {"how": how})
        else:
            what = f'the map has no link from {source} as "{how}"'
            report.add.append({"from": source, "to": to, "how": how})
        report.problems.append(_error(unique[to], what))
    for (source, to), hows in extra.items():
        for how in hows:
            line = unique[to].line if to in unique else AFTER_TEXT
            what = f"the map has a link from {_plain(source)} as {_quote(how)} that the text does not"
            report.problems.append(Problem(line, _plain(to) or "map", "error", what))
            report.remove.append(rows.links[source, to, how])


def _unclear(room: Room) -> set[str]:
    """The references whose text cannot be told: on two headings, or only on one that could not be read."""
    return room.repeated() | (room.unread - room.unique().keys())


def _label_comparable(title: str) -> bool:
    """Whether the map shows this title whole, so that its label should be the same."""
    letters = [char for char in title if char.isalpha()]
    return (
        len(title) <= 28
        and sum(char.isupper() for char in letters) * 2 <= len(letters)
        and not any(unicodedata.east_asian_width(char) in "WF" for char in title)
        and not any(char in "*_`[]~\\<>" for char in title)
    )


def _straight(text: str) -> str:
    """The text as it was before the doc server curled its quotes."""
    return text.translate(str.maketrans("\u201c\u201d\u2018\u2019", "\"\"''"))


def _kind(ref: str) -> str:
    if ref[-1:].isalpha() and len(ref) > 1:
        return "answer" if ref[0] == "Q" else "step"
    return KINDS[ref[0]]


def _name(text: str) -> str:
    return " ".join(text.strip().removeprefix("@").split())


def _names(value: str) -> dict[str, str]:
    """The names in a value, each under its lower-case form."""
    names = [_name(name) for name in value.split(",") if value.casefold() != "none"]
    return {name.casefold(): name for name in names if name}


def _error(item: Item, what: str, line: int = 0) -> Problem:
    return Problem(line or item.line, item.ref, "error", what)


def _warning(item: Item, what: str, line: int = 0) -> Problem:
    return Problem(line or item.line, item.ref, "warning", what)


def _line_error(line: int, what: str) -> Problem:
    return Problem(line, f"line {line}", "error", what)


def _plain(text: str) -> str:
    """A short piece of `text` on one line; anyone can write in a room, so nothing a terminal would act on is kept."""
    clean = "".join(char for char in " ".join(text[:200].split()) if char.isprintable())
    return clean if len(clean) <= 60 else clean[:59] + "…"


def _quote(text: str) -> str:
    return f'"{_plain(text)}"'


def _json(row: dict[str, Any]) -> str:
    text = json.dumps(row, ensure_ascii=False)
    return "".join(char if char.isprintable() else json.dumps(char)[1:-1] for char in text)


def render(report: Report) -> list[str]:
    """The lines to print: the problems, the map rows to change, add and remove, and the count."""
    lines = [f"{problem.where}: {problem.level}: {problem.what}" for problem in report.problems]
    for action, rows in (("change", report.change), ("add", report.add), ("remove", report.remove)):
        lines += [f"{action}: {_json(row)}" for row in rows]
    levels = Counter(problem.level for problem in report.problems)
    count = ", ".join(f"{levels[level]} {level}{'' if levels[level] == 1 else 's'}" for level in ("error", "warning"))
    return [*lines, count + ("; an unpublished draft of the map is open" if report.draft else "")]


def _session_map(node: str) -> str:
    warnings: list[str] = []
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    pass_rows = "save the map's code to a file and pass --rows"
    if not session:
        raise NoMapError(f"CLAUDE_CODE_SESSION_ID is not set: {pass_rows}")
    try:
        transcripts = usage.discover_transcripts(usage.resolve_main_transcript(session, None), warnings)
        reply = map_code(transcripts, node)
    except (OSError, RuntimeError, ValueError) as error:
        # Their own messages hold the user's private paths.
        raise NoMapError(f"this session's transcript cannot be found or read: {pass_rows}") from error
    if warnings:
        raise NoMapError(f"part of this session's transcripts cannot be read: {pass_rows}")
    return reply


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; see the module docstring for the exit codes."""
    parser = argparse.ArgumentParser(prog="python -m sy_tools.room_check")
    parser.add_argument("room", type=Path, help="the room's markdown export")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--map", metavar="NODE", help="the map's node id, as this session last read it")
    source.add_argument("--rows", type=Path, metavar="FILE", help="the map's code, its rows or a saved reply")
    args = parser.parse_args(argv)
    try:
        room = parse_room(args.room.read_bytes().decode("utf-8-sig"))
        rows = read_rows(_session_map(args.map) if args.rows is None else args.rows.read_bytes().decode("utf-8-sig"))
    except (OSError, UnicodeDecodeError) as error:
        print(f"a file cannot be read: {error}", file=sys.stderr)
        return 2
    except NoMapError as error:
        print(error, file=sys.stderr)
        return 2
    report = check(room, rows)
    print("\n".join(render(report)))
    return 1 if any(problem.level == "error" for problem in report.problems) else 0


if __name__ == "__main__":
    raise SystemExit(main())

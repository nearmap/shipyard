"""The answers file of a room's epic with its data: the text that `room records --save` wrote, then one JSON block.

People and an older Shipyard read the text, which stays as it was. Code reads the block, a record that is no tracker
comment and so is not in `records.KINDS`. It counts only as the last thing in the file, and while its `write`, a sum
over the data and the text, is right. The sum shows a mistake, not a forger. The block holds what `Item` and
`AnswersBody` name: no person's own words, no notes and no account id. An item's own text goes in as it is, and is not
searched for private details.

Commands (`pixi run --manifest-path "${CLAUDE_PLUGIN_ROOT}/pyproject.toml" room-answers ...`; a relative path starts at
the folder the command is run from):
  room-answers save <read> <epic> <file> --link URL
      Adds the data to the file that `room records` made from this read with this link. Again: writes nothing new.
      Refuses an item that holds the value of a credential in this environment.
  room-answers same <old> <new>
      Whether the new file says what the old one does, from its line `---` on and in its data. What moves with the
      epic's state alone does not count.
  room-answers read <file> [REF ...]
      Those items, or all, as JSON. A field that is empty is left out: an answer without `doubts` has none. `yes` and
      `decided` hold only what counts. In `needs`, a step with an `epic` waits for that epic, which is not done.

Exit 0 when done, also when `read` finds data that cannot be used: it says so, and the text is there. 1 when something
is refused, 2 on bad arguments or a file that cannot be read.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterator, Mapping
import hashlib
import json
import os
from pathlib import Path
import re
import sys
from typing import Any, Literal, NamedTuple

from pydantic import Field, SerializerFunctionWrapHandler, StrictInt, ValidationError, model_serializer

from . import config, room, secrets, session_versions
from .atomic import atomic_write
from .command_input import Refused, given_path, is_date, quoted, read_json
from .records import SCHEMA_ID, Record, Strict, Url, block, shown

KIND = "room-answers"
FORM = 1
SAVED = re.compile(r"^Saved: (\S+)$", re.MULTILINE)


class Sparse(Strict):
    """A model that writes only the fields that hold something."""

    @model_serializer(mode="wrap")
    def _filled(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        return {key: value for key, value in handler(self).items() if value not in (None, "", [], {})}


class Word(Strict):
    """A yes or a decision: whose, on which day, and the rev of the room that they were shown."""

    name: str
    on: str
    rev: StrictInt


class Need(Sparse):
    ref: str
    title: str = ""
    epic: str = ""
    """With `title` and `epic_state`: the other epic that this step is of, while that is not done."""
    epic_state: str = ""


class Facts(Sparse):
    for_: list[str] = Field(default=[], alias="for")
    against: list[str] = Field(default=[])


class Item(Sparse):
    ref: str
    kind: Literal["aim", "question", "answer", "fact", "axiom", "epic", "step", "word", "later"]
    title: str = ""
    state: str = ""
    aims: list[str] = Field(default=[])
    text: str = ""
    yes: list[Word] = Field(default=[])
    """Only on an answer, as in the file's text, and only those that count."""
    decided: Word | None = None
    without: list[str] = Field(default=[])
    """For whom that decision speaks, as they had not agreed."""
    rests_on: list[str] = Field(default=[])
    needs: list[Need] = Field(default=[])
    cost: str = ""
    doubts: list[str] = Field(default=[])
    facts: Facts = Facts()


class AnswersBody(Strict):
    room: Url
    driver: str | None
    saved: str
    """The day, as the text has it."""
    checked_to: StrictInt
    """The rev of the room that the items were read at."""
    items: list[Item]


class Answers(NamedTuple):
    """An answers file, and what its data is worth."""

    state: Literal["checked", "text only", "broken", "newer", "edited"]
    warning: str
    """Why there is no data to use, to stand after the file's name; empty when `checked`."""
    text: str
    on: str = ""
    """The epic's reference in the room. An epic can have its file before the tracker has the epic."""
    body: AnswersBody | None = None
    """Only when `checked`."""


def parse(content: str) -> Answers:
    """The text and the data of an answers file, whatever became of it."""
    text, data = _split(content)
    if data is None:
        return Answers("text only", "has no data", text)
    fenced = re.fullmatch(r"```json\n(.*)\n```\n*", data, re.DOTALL)
    try:
        held = read_json(fenced[1], "") if fenced else None
    except Refused:
        held = None
    if not isinstance(held, dict):
        return Answers("broken", "has a data block that is damaged, cut or not the last thing in it", text)
    if (held.get("schema"), held.get("kind")) != (SCHEMA_ID, KIND):
        return Answers("broken", f"has the data of something else ({shown(held.get('kind'))})", text)
    form = held.get("form")
    if type(form) is int and form > FORM:
        return Answers("newer", "is from a newer Shipyard, so update yours", text)
    try:
        body = AnswersBody.model_validate(held.get("body"))
        record = Record.model_validate({**held, "body": body})
    except ValidationError as error:
        faults = _faults(error)
        named = "; ".join(faults[:3]) + (f"; and {len(faults) - 3} more" if len(faults) > 3 else "")
        return Answers("broken", f"has data that does not fit its form ({named})", text)
    if record.write != _sum(held, text):
        return Answers("edited", "was changed after it was saved, or has the data of another file", text)
    return Answers("checked", "", text, record.on, body)


def save(read: Path, epic: str, file: Path, link: str) -> str:
    """Put the epic's data at the end of its answers file, and say what was done. Raises `Refused` when it cannot."""
    store = room.load(read)
    item = store.items.get(epic, {})
    if not item or item.get("removed") or not room.rests_on(store, epic):
        raise Refused(f"{epic} is no epic of this room that rests on an answer, so it has no answers to save")
    content = _content(file)
    text, data = _split(content)
    if re.sub(r"^```json\n.*?(?:^ {0,3}`{3,}[ \t]*$|\Z)", "", data or "", flags=re.MULTILINE | re.DOTALL).strip():
        raise Refused(
            f"{shown(file, 300)} has text below its data that is not ours: move it out of the file first, then run"
            " `save` again"
        )
    day = SAVED.search(text)
    # Without a day, today's: the text then differs from `due` in that line, which the refusal names.
    saved = day[1] if day and is_date(day[1]) else room.today()
    due = room.settled(store, epic, link, saved)
    if text.rstrip("\n") != due.rstrip("\n"):
        ours, theirs = text.split("\n"), due.split("\n")
        at = next((n for n, pair in enumerate(zip(ours, theirs, strict=False), 1) if pair[0] != pair[1]), None)
        raise Refused(
            f"{shown(file, 300)} is not what `room records` makes of {epic} from this read with this link: line"
            f" {at or min(len(ours), len(theirs)) + 1} is the first that differs. Make it again with"
            f" `room records {shown(read, 300)} {epic} --save <file> --link <link>`, then run `save` again"
        )
    found = room.records(store, [epic])
    driver = found["driver"]
    try:
        body = AnswersBody(
            room=link,
            driver=driver and _line(driver["name"]),
            saved=saved,
            checked_to=found["checked_to"],
            items=[_item(one) for one in found["items"]],
        )
    except ValidationError as error:
        raise Refused(*_faults(error)) from None
    if held := _credentials(body):
        again = "Take it out in the room, read the room and make the file again, then run `save`"
        raise Refused(*held, f"{again}. Whoever can read the room can have seen it, so get a new credential")
    old = parse(content)
    if (old.on, old.body) == (epic, body):
        return f"{shown(file, 300)} has this data already: nothing was written"
    record = Record.model_validate(
        {
            "schema": SCHEMA_ID,
            "kind": KIND,
            "form": FORM,
            "on": epic,
            "name": None,
            "version": None,
            "replaces": [],
            "for": None,
            "program": session_versions.plugin_version(config.plugin_root()),
            "approved": None,
            "sources": [],
            "write": "unsealed",
            "body": body,
        }
    )
    record = record.model_copy(update={"write": _sum(record.model_dump(by_alias=True), due)})
    atomic_write(file, f"{due}\n{block(record)}\n")
    return (
        f"{shown(file, 300)} has the data of {len(body.items)} items now. The texts of the items were not searched for"
        " private details"
    )


def same(old: Path, new: Path) -> str:
    """Whether `new` says what `old` does, or what differs. Raises `Refused` when `new` has no data to use."""
    before, now = parse(_content(old)), parse(_content(new))
    if now.body is None:
        raise Refused(
            f"{shown(new, 300)} {now.warning}. Make it again with `room records --save`, and run `save` on it"
        )
    text = [] if _below(before.text) == _below(now.text) else ["its text"]
    if before.body is None:
        what = "its text differs too" if text else "its text is the same"
        # What a person changed in the file leaves it in one of these two states, and the new one takes its place.
        edited = before.state in ("edited", "broken")
        ask = (
            ". A person may have changed it: show them what it has that the new one lacks before you replace it"
            if edited
            else ""
        )
        return f"different: {shown(old, 300)} {before.warning}; {what}{ask}"
    were, are = _compared(before.body), _compared(now.body)
    changed = [
        *text,
        *(["its epic"] if before.on != now.on else []),
        *(shown(key) for key in dict.fromkeys([*are, *were]) if were.get(key) != are.get(key)),
    ]
    return f"different in {', '.join(changed)}" if changed else "same"


def read(file: Path, refs: list[str]) -> dict[str, Any]:
    """The items that `refs` names, or all, and which of them the file does not have; or why it has no data to use."""
    found = parse(_content(file))
    if found.body is None:
        return {"state": found.state, "warning": f"the file {found.warning}: read its text"}
    items = {item.ref: item.model_dump(by_alias=True) for item in found.body.items}
    told = {
        "state": found.state,
        "epic": found.on,
        "room": found.body.room,
        "driver": found.body.driver,
        "saved": found.body.saved,
        "checked_to": found.body.checked_to,
        "items": [items[ref] for ref in dict.fromkeys(refs or items) if ref in items],
    }
    missing = [ref for ref in dict.fromkeys(refs) if ref not in items]
    return told | ({"not_in_file": missing} if missing else {})


def _content(file: Path) -> str:
    # A file can lose its last line end on the way through a tracker, and get others; bytes that are no text break the
    # sum, and stop nothing else.
    return file.read_bytes().decode("utf-8-sig", errors="replace").replace("\r\n", "\n")


def _split(content: str) -> tuple[str, str | None]:
    """The text, and all from its first line that opens with a back-tick on: `room.settled` writes no such line."""
    text, tick, rest = f"\n{content}".partition("\n`")
    return text[1:], tick[1:] + rest if tick else None


def _sum(data: Mapping[str, Any], text: str) -> str:
    """The sum over the data without its own place in it, and over the text without its last line ends."""
    whole = json.dumps({key: value for key, value in data.items() if key != "write"}, sort_keys=True)
    own = text.rstrip("\n")
    return hashlib.sha256(f"{whole}\n{own}".encode()).hexdigest()


def _faults(error: ValidationError) -> list[str]:
    return [
        f"{shown('.'.join(map(str, one['loc'])))}: {shown(one['msg'], 200)}"
        for one in error.errors(include_url=False, include_input=False)
    ]


def _credentials(body: AnswersBody) -> list[str]:
    """Each item that holds the value of a credential of this environment, with the name of the variable alone."""
    # An upload is searched for a value as it is written, and JSON writes a quote, a backslash or a `<` another way.
    try:
        known = secrets.redactable_vars(extra_words=config.extra_secret_words())
        declared = [str(name) for name in config.adapter_map().get("secret_env", [])]
    except config.ConfigError as error:
        raise Refused(f"which variables hold a credential is not known: {shown(error, 300)}") from None
    known |= {name: value for name in declared if len(value := os.environ.get(name, "")) >= secrets.DEFAULT_MIN_LENGTH}
    places: list[tuple[str, object]] = [("the link", body.room), ("the driver's name", body.driver)]
    places += [(shown(item.ref), item.model_dump()) for item in body.items]
    return [
        f"{place} holds the value of {name}"
        for place, held in places
        for name in sorted(known)
        if any(known[name] in text for text in _texts(held))
    ]


def _texts(held: object) -> Iterator[str]:
    if isinstance(held, str):
        yield held
    elif isinstance(held, Mapping):
        for one in held.values():
            yield from _texts(one)
    elif isinstance(held, list):
        for one in held:
            yield from _texts(one)


def _below(text: str) -> str:
    return text.partition("\n---\n")[2].rstrip("\n")


def _compared(body: AnswersBody) -> dict[str, object]:
    items = {one.ref: one.model_dump(exclude={"state"} if one.kind == "epic" else None) for one in body.items}
    return {"its driver": body.driver, "its room": body.room, **items}


def _line(text: str) -> str:
    """The text on one line, with only characters that can be printed: half of a surrogate pair fits no file."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _item(found: Mapping[str, Any]) -> Item:
    """The item as the file may hold it. What `found` has beyond the fields named here stays out."""
    ref, kind, doubts = found["ref"], found["kind"], [_line(one) for one in found.get("doubts", [])]
    if "title" not in found or found["state"] == "removed":
        # The file's text gives nothing else of it either.
        return Item(ref=ref, kind=kind, state="removed" if "title" in found else "not in the room", doubts=doubts)
    waits = {one["ref"]: one for one in found.get("needs_from_epics_not_done", [])}
    counts = [word for word in found.get("said", []) if word["counts"] and kind == "answer"]
    words = [(word["said"], Word(name=_line(word["name"]), on=word["date"], rev=word["rev"])) for word in counts]
    return Item(
        ref=ref,
        kind=kind,
        title=_line(found["title"]),
        state=found["state"] or "",
        aims=found.get("serves", []),
        text="\n".join(map(_line, found["text"].splitlines())).strip("\n"),
        yes=[word for said, word in words if said == "yes"],
        decided=next((word for said, word in words if said == "agreed"), None),
        without=[_line(name) for name in found.get("without", [])] if kind == "answer" else [],
        rests_on=found.get("rests_on", []),
        needs=[_need(one, waits.get(one)) for one in found.get("needs", [])],
        cost=_line(found.get("cost", "")),
        doubts=doubts,
        facts=Facts.model_validate({key: found.get(key, []) for key in ("for", "against")}),
    )


def _need(ref: str, waits: Mapping[str, Any] | None) -> Need:
    if waits is None:
        return Need(ref=ref)
    return Need(ref=ref, title=_line(waits["title"]), epic=waits["epic"], epic_state=waits["epic_state"])


def _reference(text: str) -> str:
    if room.kind_of(text) is None:
        raise argparse.ArgumentTypeError(f"not a reference: {shown(text)}")
    return text


def _epic(text: str) -> str:
    if room.kind_of(text) != "epic":
        raise argparse.ArgumentTypeError(f"not the reference of an epic, such as E2: {shown(text)}")
    return text


def _parser() -> argparse.ArgumentParser:
    raw = argparse.RawDescriptionHelpFormatter
    parser = argparse.ArgumentParser(prog="room-answers", description=__doc__, formatter_class=raw)
    commands = parser.add_subparsers(required=True, metavar="{save,same,read}")
    adds = commands.add_parser("save", help="add the data to a file of `room records --save`")
    adds.set_defaults(run=lambda args: save(args.read, args.epic, args.file, args.link))
    adds.add_argument("read", type=given_path, help="the folder of a read, as `room records` takes it")
    adds.add_argument("epic", type=_epic)
    adds.add_argument("file", type=given_path)
    adds.add_argument("--link", required=True, metavar="URL", help="the room's, as `room records` had it")
    compares = commands.add_parser("same", help="whether two files say the same")
    compares.set_defaults(run=lambda args: same(args.old, args.new))
    compares.add_argument("old", type=given_path)
    compares.add_argument("new", type=given_path)
    reads = commands.add_parser("read", help="print items as JSON")
    reads.set_defaults(run=lambda args: quoted(read(args.file, args.refs)))
    reads.add_argument("file", type=given_path)
    reads.add_argument("refs", nargs="*", type=_reference, metavar="REF")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; see the module docstring for the commands and exit codes."""
    args = _parser().parse_args(argv)
    try:
        try:
            print(args.run(args))
        except RecursionError:
            raise Refused(f"something in the room is nested too deep to read. {room.BY_HAND}") from None
    except Refused as error:
        print("\n".join(["Refused, and nothing was written:", *(f"- {one}" for one in error.lines)]), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as error:
        print(f"a file cannot be read or written: {shown(error, 300)}. Check the path", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

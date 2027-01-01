#!/usr/bin/env python3
"""The planning room's store: reads it whole, works out what is agreed, and makes the documents of one write.

The room is an artifact page with a database. This tool never calls the server: it reads replies saved to files and
writes files for one atomic write. Kinds and fields are in `skills/colab/references/item-form.md`.

Commands (`pixi run --manifest-path "${CLAUDE_PLUGIN_ROOT}/pyproject.toml" room ...`; a relative path
starts at the folder the command is run from):
  room new <out>
      The page's files and its declaration.
  room new <out> --title TITLE --name NAME --whoami FILE
      An empty first store in which NAME is P1 and drives. FILE is the saved reply that gives the person's id, which
      the server has only once the page is declared.
  room read --out <work>/r<n> --room FILE... [--items FILE...] [--yes FILE...] [--log FILE...] [--missing P2...]
      Copies the saved lists of one read into a new folder, once they are whole. `room/main` holds how many items there
      are and the sum of their `at`, and the rev of each person's words, so pages or lists of two moments are refused.
      What an item says is not compared: a hand edit that leaves its `at` alone is not seen. --missing goes on without
      the words of a person whose document stays away.
  room check <read>
      Problems, states, what waits on whom, what the driver can settle now, marks and gaps. Where there is any, also:
      what the driver can decide at once without people who were invited and never joined, which is an offer and right
      only when they have the link; the steps that wait for no step or fact, with what their epic lacks; and the facts
      to find that wait, with their `waits_for`; and the epics of one step, which may be too small. The work that needs
      nobody stands last: questions without an answer and the other facts to find.
  room since <read> --for P2
      What others changed since this person's last batch, and what waits on them. Needs a read with --log. Who has sent
      nothing yet but a join gets the whole room as it reads now, each item that is not removed by its title, and what
      was decided without them. `--for new` gives that text to somebody who is not in the room. Any read will do for it.
  room batch <read> <changes.json> --whoami FILE --out <dir>
      The documents of one batch and `manifest.json`, whose `files` and `idempotencyKey` go into one write.
  room records <read> REF ... [--since N] [--builds ID...] [--save FILE --link URL]
      The items, what they rest on and what each person said there, as JSON. `counts` is false on words that no longer
      count, and `rev` is the read that the person was shown. An answer that nothing speaks against has no `doubts`.
      `waits_for` stands only on a fact that has it. With an epic, `ground_rules` beside `items` has every axiom.
      `changed_under` has the old and new fields behind a mark. --since: which of the items a plan written at rev N
      has to read again. --builds: the facts whose `source` has that id. With one epic, --save also writes its answers
      as markdown.

Exit 0 when done, 1 when something is refused (nothing is written) or `check` finds a problem, 2 on bad arguments or a
file that cannot be read. Gaps, and notes on a yes document that is ignored, are only reported.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
import json
from pathlib import Path
import re
import sys
from typing import Any, TypeGuard
import unicodedata
import uuid

from .atomic import atomic_write
from .command_input import Refused, given_path, is_date, quoted, read_json, read_text
from .page_files import joined
from .plain_text import plain_line

FORM = 1
MAX_DOCUMENTS = 50
MAX_DOCUMENT_BYTES, MAX_WRITE_BYTES = 256 * 1024, 960 * 1024
BY_HAND = "Somebody wrote this by hand: show it to the person, and say that the page's owner can repair it"
PAGE = Path(__file__).resolve().parents[1] / "skills" / "colab" / "page"
COLLECTIONS = ("room", "items", "yes", "log")
DECLARATION = {
    "user": {"scopes": ["profile"]},
    "db": {
        "rules": [
            *({"path": path, "read": "view", "write": "admin"} for path in ("room", "items", "log")),
            {"path": "yes", "read": "view", "write": "self"},
            {"path": "yes/{self}", "read": "view", "write": "interact"},
        ]
    },
}

KINDS = {"G": "aim", "Q": "question", "F": "fact", "A": "axiom", "E": "epic", "W": "word", "L": "later"}
PARTS = {"Q": "answer", "E": "step"}
PARENT = {"answer": "question", "step": "epic"}
PERSON_KEY = re.compile(r"P[1-9][0-9]{0,4}")
LOG_ID = re.compile(r"[0-9]{6}")
REF = re.compile(r"([GQFAEWL])([1-9][0-9]{0,4})([a-z]?)")
READ = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}")
NAME_IN_FILE = re.compile(r"[a-z][a-z0-9-]{0,39}")
# A link stands in angle brackets in an issue's text, so what ends one there cannot be in it.
LINK = re.compile(r"https?://[^\s\"'<>`]+")

Json = dict[str, Any]


def kind_of(ref: object) -> str | None:
    """The kind a reference names, or None when it does not have the form of one."""
    match = REF.fullmatch(ref) if isinstance(ref, str) else None
    if not match:
        return None
    return PARTS.get(match[1]) if match[3] else KINDS[match[1]]


def home(ref: str) -> str:
    """An answer's question and a step's epic; any other item is its own home."""
    return re.sub("[a-z]$", "", ref)


def _order(ref: str) -> tuple[int, int, str]:
    match = REF.fullmatch(ref)
    return ("GQFAWEL".index(match[1]), int(match[2]), match[3]) if match else (9, 0, ref)


@dataclass(frozen=True)
class Type:
    """What a field holds: whether a value fits, given `room/main`, how to say so, and what stands for no value."""

    fits: Callable[[Any, Json], bool]
    wanted: str = ""
    empty: Any = None
    refs: tuple[str, ...] = ()


Form = dict[str, Type]


def _is_words(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_line(value: object, length: int) -> TypeGuard[str]:
    return isinstance(value, str) and bool(value.strip()) and value.isprintable() and len(value) <= length


# The curly quotes, the letter apostrophe and the hyphen that phones and word processors put in a name.
TYPED_PLAIN = str.maketrans("\u2018\u2019\u02bc\u201c\u201d\u2010", "'''\"\"-")


def _plain_name(name: object) -> str:
    """The name in one way of writing it, so that two that read the same are the same."""
    plain = unicodedata.normalize("NFKC", name).translate(TYPED_PLAIN) if isinstance(name, str) else ""
    return re.sub(" +", " ", plain).strip(" ")


def _name_fault(name: str) -> str:
    """Why this is no name for a person, and what to do; an empty string when it is one."""
    if not _is_line(name, 60):
        return "a name is one line of at most 60 characters"
    if name.casefold().removeprefix("the ") in NO_NAMES or re.fullmatch("p[0-9]+", name.casefold()):
        return f"{quoted(name)} means something else in a room, so it is no name: give the person's own name"
    return ""


def one_of(*choices: str) -> Type:
    """One of these words; the first stands for no value."""
    return Type(lambda value, _: value in choices, f"one of {', '.join(choices)}", choices[0])


def list_of(one: Type, wanted: str = "", once: bool = False) -> Type:
    """A list of such values; `once` refuses a value that stands twice."""

    def fits(value: Any, main: Json) -> bool:
        doubled = once and isinstance(value, list) and any(value.count(v) > 1 for v in value)
        return isinstance(value, list) and not doubled and all(one.fits(v, main) for v in value)

    return Type(fits, wanted, [], one.refs)


def ref_to(*kinds: str) -> Type:
    """One reference to an item of these kinds."""
    return Type(lambda value, _: kind_of(value) in kinds, f"one reference to {', '.join(kinds)}", refs=kinds)


def refs_to(*kinds: str) -> Type:
    """A list of references to items of these kinds."""
    return list_of(ref_to(*kinds), f"a list of references to {', '.join(kinds)}, each once", once=True)


def maybe(one: Type) -> Type:
    """Such a value, or null."""
    return Type(lambda value, main: value is None or one.fits(value, main))


def map_of(one: Type, key: Callable[[str], object]) -> Type:
    """An object of such values; `key` says which keys it accepts."""
    return Type(
        lambda value, main: isinstance(value, dict) and all(key(k) and one.fits(v, main) for k, v in value.items())
    )


def entry_of(form: Form, may: Form | None = None) -> Type:
    """An object with each field of `form`; those of `may` can be left out, and fields beyond both are allowed."""
    return Type(
        lambda value, main: isinstance(value, dict) and not wrong("", value, form | _some(may or {}, value), main)
    )


def wrong(where: str, data: object, form: Form, main: Json) -> list[str]:
    """Each field of one stored document that is missing or does not fit."""
    if not isinstance(data, dict):
        return [f"{where} is not one object"]
    return [
        f"{where}: {name} is {'wrong' if name in data else 'missing'}"
        for name, one in form.items()
        if name not in data or not one.fits(data[name], main)
    ]


TEXT = Type(lambda value, _: isinstance(value, str), "text", "")
LINES = list_of(TEXT, "a list of texts")
NUMBER = Type(lambda value, _: type(value) is int, "a whole number")
PERSON = Type(
    lambda value, main: isinstance(value, str) and value in main["people"],
    'one person by their key, such as "P2", or the next free key for somebody this batch invites',
    refs=("person",),
)
PEOPLE = list_of(PERSON, 'a list of people by their keys, such as ["P2"], each once', once=True)
FIELDS: dict[str, Form] = {
    "aim": {"by": PERSON},
    "question": {"serves": refs_to("aim"), "owner": PERSON, "affects": PEOPLE, "branch": TEXT},
    "answer": {"cost": TEXT, "for": refs_to("fact", "axiom"), "against": refs_to("fact", "axiom")},
    "fact": {"status": one_of("to find", "checked"), "source": TEXT},
    "axiom": {"status": one_of("held", "contested")},
    "epic": {
        "owner": PERSON,
        "result": TEXT,
        "serves": refs_to("aim"),
        "rests_on": refs_to("answer"),
        "next": ref_to("step"),
        "status": one_of("none", "building", "done"),
        "tracker": TEXT,
    },
    "step": {
        "order": NUMBER,
        "goal": TEXT,
        "done_when": TEXT,
        "needs": refs_to("step", "fact"),
        "rests_on": refs_to("answer"),
    },
    "word": {},
    "later": {"serves": refs_to("aim"), "rests_on": refs_to("answer")},
}
# Each stands on an item only while it says something.
MAY_HAVE: dict[str, Form] = {"fact": {"waits_for": TEXT}}
COMMON: Form = {"title": TEXT, "text": TEXT, "agent": LINES}
BY_CODE = ("at", "words", "agreed", "decided", "look")
UNDER_WAY = ("building", "done")
NOT_DECIDED = {"decided": None, "decided_by": None}
NO_NAMES = ("driver", "acting driver", "agent", "everybody", "nobody")

REV = Type(lambda value, main: type(value) is int and 0 <= value <= main["rev"])
COUNT = Type(lambda value, _: type(value) is int and 0 <= value < 10**12)
DATE = Type(lambda value, _: is_date(value))
ANY_REF = Type(lambda value, _: kind_of(value) is not None)
UID = Type(lambda value, _: isinstance(value, str) and bool(re.fullmatch("[A-Za-z0-9_-]{1,128}", value)))
WORDS: Form = {"words": TEXT, "on": DATE, "rev": REV, "seen": REV}
MAIN: Form = {
    "title": TEXT,
    "goal": TEXT,
    "goal_agreed": maybe(REV),
    "last": entry_of({"items": REV, "sum": COUNT}),
    "counts": entry_of({"items": COUNT, "log": COUNT}),
    "drove": list_of(entry_of({"who": PERSON, "from": REV, "to": maybe(REV), "until": maybe(DATE)})),
}
# Absent is a room whose driver was never offered a meta epic, an empty text one whose driver declined it.
MAIN_MAY_HAVE: Form = {"tracker": maybe(TEXT)}
MEMBER: Form = {"name": TEXT, "uid": maybe(UID), "joined": maybe(REV), "left": maybe(REV), "seen": REV}
MEMBER |= {"on": maybe(DATE), "spoke": maybe(REV)}
MARKS: Form = {"agreed": map_of(REV, kind_of), "look": map_of(map_of(REV, kind_of), kind_of)}
MARKS |= {"decided": map_of(REV, kind_of)}
ITEM: Form = {"title": TEXT, "text": TEXT, "at": REV, "words": REV}
MAY_BE_ABSENT: Form = {
    "agent": LINES,
    "notes": list_of(entry_of({"who": PERSON, "on": DATE, "words": TEXT}, may={"by": PERSON})),
    "removed": Type(lambda value, _: value is True),
}
YES: Form = {
    "at": REV,
    "said": map_of(entry_of({**WORDS, "say": one_of("yes", "no")}), kind_of),
    "decided": map_of(entry_of({**WORDS, "to": one_of("agreed", "left out", "open"), "for": PEOPLE}), kind_of),
    "kept": list_of(entry_of({**WORDS, "ref": ANY_REF})),
    "names_driver": maybe(entry_of({"who": PERSON, "rev": REV})),
}
FACE: Form = {"title": TEXT, "goal": TEXT, "driver": maybe(PERSON)}
FACE |= {"acting": maybe(entry_of({"who": PERSON, "until": DATE})), "people": map_of(TEXT, str)}
FACE |= MAIN_MAY_HAVE
LOG: Form = {"who": PERSON, "on": DATE, "did": TEXT, "changed": list_of(ANY_REF), "added": list_of(ANY_REF)}
LOG |= {"was": map_of(entry_of({}), kind_of), "said_was": map_of(list_of(entry_of(WORDS)), kind_of)}
LOG["room_was"] = entry_of({}, may=FACE)


def _some(form: Form, data: Json) -> Form:
    return {name: one for name, one in form.items() if name in data}


def fields_of(kind: str) -> Form:
    """Every field that a person can give an item of this kind, beside notes and its removal."""
    return COMMON | FIELDS[kind] | MAY_HAVE.get(kind, {})


@dataclass
class Store:
    """One read of the room.

    `yes` holds each person's own words by their key, and `ignored` says, by account, whose document is not taken in.
    `marks` is what code keeps from earlier revs: since when each aim and answer is agreed, what changed under an
    answer, and the newest decision on each question and aim.
    """

    main: Json
    derived: Json | None = None
    items: dict[str, Json] = field(default_factory=dict)
    yes: dict[str, Json] = field(default_factory=dict)
    log: dict[str, Json] | None = None
    versions: dict[str, int] = field(default_factory=dict)
    ignored: dict[str, str] = field(default_factory=dict)
    marks: Json = field(default_factory=lambda: {"rev": 0, "agreed": {}, "look": {}, "decided": {}})

    @property
    def rev(self) -> int:
        """The number of the newest batch in this read."""
        return self.main["rev"]

    @property
    def people(self) -> dict[str, Json]:
        """Everybody who was ever in the room by their key; one who left has a rev in `left`."""
        return self.main["people"]

    def refs(self, *kinds: str) -> list[str]:
        """The items of these kinds that are not removed, in the order of their numbers."""
        found = [ref for ref, item in self.items.items() if item["kind"] in kinds and not item.get("removed")]
        return sorted(found, key=_order)

    def parts(self, ref: str) -> list[str]:
        """The answers of a question, or the steps of an epic."""
        return [part for part in self.refs(*PARENT) if home(part) == ref]

    def name(self, key: str) -> str:
        """The person's name in quotes; `driver` stays a role."""
        return "the driver" if key == "driver" else quoted(self.people[key]["name"])

    def names(self, keys: Iterable[str]) -> str:
        """The names of these people in quotes, with commas between them."""
        return ", ".join(map(self.name, keys))

    def told(self, text: str, name: Callable[[str], str] | None = None) -> str:
        """Text that code wrote, with names in place of the people's keys: in quotes, or as `name` gives them."""
        # Text in quotes is from the store: a link there may hold what looks like a key.
        keys = re.compile(r'"(?:[^"\\]|\\.)*"|\bP[0-9]+\b')
        return keys.sub(lambda key: (name or self.name)(key[0]) if key[0] in self.people else key[0], text)


# ---- the rules: states from one read ----


def drives(store: Store, person: str, rev: int, on: str) -> bool:
    """Whether this person could decide at `rev`: the driver, or somebody acting for them through their last day."""
    return any(
        turn["who"] == person
        and turn["from"] <= rev
        and (turn["to"] is None or rev <= turn["to"])
        and (turn["until"] is None or on <= turn["until"])
        for turn in store.main["drove"]
    )


def driver(store: Store) -> str | None:
    """The present driver, not somebody who acts for them."""
    turns = [turn["who"] for turn in store.main["drove"] if turn["to"] is None and turn["until"] is None]
    return turns[-1] if turns else None


def drive_now(store: Store, on: str) -> list[str]:
    """Who can decide from now on: the store's own rev is over, and a turn that ended in it was still good there."""
    return [person for person in store.people if drives(store, person, store.rev + 1, on)]


def counts(store: Store, ref: str, entry: Json) -> bool:
    """Rule 1: words count while their person saw the item, and an answer's question, as they read now."""
    item, whole = store.items.get(ref), store.items.get(home(ref))
    if item is None or whole is None or item.get("removed"):
        return False
    return entry["seen"] >= max(item["words"], whole["words"])


def said(store: Store, ref: str, say: str) -> dict[str, Json]:
    """Who has a yes, or a no, on the item that counts."""
    words = {who: store.yes[who]["said"].get(ref) for who in store.people if who in store.yes}
    return {who: entry for who, entry in words.items() if entry and entry["say"] == say and counts(store, ref, entry)}


def needed(store: Store, ref: str) -> list[str]:
    """Rule 2: whose word an aim, or a question and each of its answers, needs."""
    item, present = store.items[home(ref)], [key for key, one in store.people.items() if one["left"] is None]
    if item["kind"] == "question":
        asked = dict.fromkeys([item["owner"], *item["affects"]])
        return [key for key in asked if key in present]
    agreed = store.marks["agreed"].get(ref)
    if agreed is None:
        return present
    joined = {key: store.people[key]["joined"] for key in present}
    return [key for key, at in joined.items() if at is not None and at <= agreed]


def newest_decision(store: Store, ref: str) -> tuple[str, str, Json] | None:
    """Rule 3: the newest decision on an aim or a question, while it counts, or the `open` that ended the one before."""
    whole = home(ref)
    for author, doc in store.yes.items():
        for on, entry in doc["decided"].items():
            newest = home(on) == whole and entry["rev"] == store.marks["decided"].get(whole)
            stands = newest and (entry["to"] == "open" or counts(store, on, entry))
            if stands and drives(store, author, entry["rev"], entry["on"]):
                return author, on, entry
    return None


def decision(store: Store, ref: str) -> tuple[str, str, Json] | None:
    """Rule 3: the one decision that counts on an aim or a question: its author, the item it is on, and the entry."""
    made = newest_decision(store, ref)
    return made if made and made[2]["to"] != "open" else None


def agrees(store: Store, ref: str) -> tuple[str, Json] | None:
    """The decision that counts and agrees to exactly this item, with its author."""
    made = decision(store, ref)
    return (made[0], made[2]) if made and made[1] == ref and made[2]["to"] == "agreed" else None


def yeses(store: Store, ref: str) -> dict[str, int]:
    """Who said yes, or agreed to it by their own decision, with the rev of the newest words they saw."""
    found = {who: entry["seen"] for who, entry in said(store, ref, "yes").items()}
    if made := agrees(store, ref):
        found[made[0]] = max(made[1]["seen"], found.get(made[0], 0))
    return found


def covered(store: Store, ref: str) -> dict[str, int]:
    """For whom a decision speaks, with the rev of the words its author saw."""
    made = agrees(store, ref)
    return dict.fromkeys(without(store, ref), made[1]["seen"]) if made else {}


def without(store: Store, ref: str) -> list[str]:
    """For whom a decision speaks: it names them, and no yes that they typed after it counts."""
    made, own = agrees(store, ref), said(store, ref, "yes")
    return [who for who in made[1]["for"] if who not in own or own[who]["rev"] < made[1]["rev"]] if made else []


def holds(store: Store, ref: str) -> bool:
    """Rule 3: everybody needed said yes or is covered, and no decision on another answer stands in the way."""
    made = decision(store, ref)
    if (made and made[1] != ref) or (kind_of(ref) == "aim" and left_out(store, ref)):
        return False
    who, have = needed(store, ref), yeses(store, ref) | covered(store, ref)
    if not who and kind_of(ref) == "aim":
        # Everybody who agreed the aim has left: it stays agreed until it is reworded or reopened.
        return store.items[ref]["words"] <= store.marks["agreed"].get(ref, -1)
    return bool(who) and all(person in have for person in who)


def goal_holds_back(store: Store, ref: str) -> str:
    """Rule 4: why an answer cannot newly become agreed while the goal is open, or an empty string."""
    first, serves = store.main["goal_agreed"] is None, store.items[home(ref)].get("serves", [])
    waiting = [aim for aim in store.refs("aim") if (first or aim in serves) and state(store, aim) == "proposed"]
    if waiting:
        return f"Waits on the goal: {', '.join(waiting)} still proposed"
    return "Waits on the goal: no aim is agreed yet" if first else ""


def left_out(store: Store, ref: str) -> bool:
    """Rule 5: by a decision; else by a no from who brought it while nobody else says yes, or from everyone needed."""
    if made := decision(store, ref):
        return made[2]["to"] == "left out"
    no, yes, by, who = said(store, ref, "no"), yeses(store, ref), store.items[ref].get("by"), needed(store, ref)
    return (by in no and not set(yes) - {by}) or (bool(who) and all(person in no for person in who))


def _is_agreed(store: Store, ref: str) -> bool:
    return ref in store.marks["agreed"] and holds(store, ref)


def owner_of(store: Store, ref: str) -> str | None:
    """The owner of an epic or a question; one who left the room owns nothing."""
    owner = store.items[ref]["owner"]
    return owner if owner and store.people[owner]["left"] is None else None


def given_up(store: Store, epic: str) -> bool:
    """Whether the owner of an epic that is not done says no to owning it."""
    owner = owner_of(store, epic)
    return store.items[epic]["status"] != "done" and owner in said(store, epic, "no")


def waiting_for(store: Store, step: str) -> list[str]:
    """Rule 9: the facts still to find that hold a step: those it needs, and those that hold a step it needs."""
    steps, facts = [step], []
    for one in steps:
        for ref in store.items[one].get("needs", []):
            need = store.items.get(ref, {"removed": True})
            if not need.get("removed") and ref not in steps + facts:
                # A step of an epic that is done is delivered: it holds nothing.
                steps += [ref] if need["kind"] == "step" and store.items[home(ref)]["status"] != "done" else []
                facts += [ref] if need["kind"] == "fact" and need["status"] == "to find" else []
    return sorted(facts, key=_order)


def named_next(store: Store, epic: str) -> tuple[str | None, list[str]]:
    """The step that an epic names as its next, while it is in the room, and the facts that hold it."""
    step = store.items[epic].get("next")
    return (step, waiting_for(store, step)) if step in store.refs("step") else (None, [])


def next_of(store: Store, epic: str) -> str | None:
    """Rule 9: the step to start next: the one that the epic names, while it is in the room and nothing holds it."""
    step, held = named_next(store, epic)
    return None if held else step


def held_next(store: Store, epic: str) -> str:
    """Rule 9: which facts hold the step that an epic names as its next, or an empty string."""
    step, held = named_next(store, epic)
    return f"its next step {step} waits on {', '.join(held)}" if held else ""


def state(store: Store, ref: str) -> str:
    """The state of an aim, a question, an answer or an epic."""
    item = store.items[ref]
    if item["kind"] == "epic":
        if item["status"] != "done" and owner_of(store, ref) is None:
            return "pencilled"
        return item["status"] if item["status"] in UNDER_WAY else "not ready" if not_ready(store, ref) else "ready"
    if item["kind"] == "question":
        return "agreed" if any(_is_agreed(store, answer) for answer in store.parts(ref)) else "open"
    if _is_agreed(store, ref):
        return "agreed"
    if item["kind"] == "aim":
        return "left out" if left_out(store, ref) else "proposed"
    # Rule 6: another answer won, for as long as it is agreed.
    return "set aside" if state(store, home(ref)) == "agreed" else "proposed"


def marks(store: Store, ref: str) -> dict[str, list[str]]:
    """Rule 7: who has to look at the answer again, each with the changes that came after what they saw."""
    yes, by_decision, found = yeses(store, ref), covered(store, ref), {}
    for person in needed(store, ref):
        seen = max(yes.get(person, -1), by_decision.get(person, -1))
        if causes := [cause for cause, rev in store.marks["look"].get(ref, {}).items() if 0 <= seen < rev]:
            found[person] = sorted(causes, key=_order)
    return found


def active_marks(store: Store, ref: str) -> dict[str, list[str]]:
    """Rule 7: nobody looks again at an answer that is set aside; its marks count once its question is open again."""
    return {} if state(store, ref) == "set aside" else marks(store, ref)


def looks_again(store: Store, ref: str) -> list[str]:
    """Rule 8: who clears the marks of an answer: the driver for those a decision speaks for, else each person."""
    decided = without(store, ref)
    return list(dict.fromkeys("driver" if person in decided else person for person in active_marks(store, ref)))


def causes_of(marked: dict[str, list[str]]) -> list[str]:
    """Every change behind the marks of one answer."""
    return sorted({cause for causes in marked.values() for cause in causes}, key=_order)


def asked_on(store: Store, ref: str) -> list[str]:
    """What people say yes or no to: an aim itself, and the answers of a question."""
    return store.parts(ref) if kind_of(ref) == "question" else [ref]


def heard(store: Store, ref: str) -> set[str]:
    """Who has a yes or a no that counts on an aim, or on some answer of a question."""
    return {who for part in asked_on(store, ref) for who in (*yeses(store, part), *said(store, part, "no"))}


def spoke_before(store: Store, ref: str, but: Collection[str] = ()) -> list[str]:
    """On a question: who was heard before an answer read as it does now, a phrase each. Their word still counts."""
    found, parts = [], store.parts(ref)
    for who in [key for key, one in store.people.items() if one["left"] is None and key not in but]:
        entries = {part: store.yes[who]["said"].get(part) for part in parts if who in store.yes}
        seen = [entry["seen"] for part, entry in entries.items() if entry and counts(store, part, entry)]
        missed = [part for part in parts if seen and store.items[part]["words"] > max(seen)]
        found += [f"{store.name(who)} spoke before {', '.join(missed)} read as now"] if missed else []
    return found


def waits_on(store: Store, ref: str) -> list[str]:
    """Rule 8: whose turn it is, on a set-aside answer nobody's; `driver` is whoever drives on the day it is read."""
    item, now = store.items[ref], state(store, ref)
    if item["kind"] == "epic":
        if given_up(store, ref):
            return ["driver"]
        return [item["owner"]] if now == "not ready" and item["owner"] not in said(store, ref, "yes") else []
    if now in ("proposed", "open") and item["kind"] != "answer":
        if any(holds(store, part) for part in asked_on(store, ref)):
            return []
        return [person for person in needed(store, ref) if person not in heard(store, ref)] or ["driver"]
    settled_so = now in ("agreed", "left out") and item["kind"] != "question"
    waiting = ["driver"] if settled_so and objections(store, ref) else []
    if item["kind"] == "answer":
        waiting += looks_again(store, ref)
    return list(dict.fromkeys(waiting))


def objections(store: Store, ref: str) -> list[str]:
    """Rule 8: who says what against a settled item, in words that nobody who drove has answered since."""
    say = "yes" if kind_of(ref) == "aim" and left_out(store, ref) else "no"
    against = [(f"{who} says {say} to it", entry) for who, entry in said(store, ref, say).items()]
    for other in store.parts(home(ref)):
        words = said(store, other, "yes").items() if other != ref else ()
        against += [(f"{who} says yes to {other}", entry) for who, entry in words]
    answered = [
        entry["seen"]
        for person, doc in store.yes.items()
        for entry in doc["kept"]
        if entry["ref"] == home(ref) and drives(store, person, entry["rev"], entry["on"])
    ]
    answered += [made[2]["seen"]] if (made := decision(store, ref)) else []
    return [what for what, entry in against if entry["rev"] > max(answered, default=-1)]


def rests_on(store: Store, epic: str) -> list[str]:
    """The answers that an epic or one of its steps rests on, the epic's own first."""
    found = [ref for part in (epic, *store.parts(epic)) for ref in store.items[part]["rests_on"]]
    return list(dict.fromkeys(found))


def _place(store: Store, step: str) -> tuple[int, str]:
    """Where a step stands in its epic: by its `order`, and by letter where that is the same or missing."""
    return store.items[step]["order"] or 0, step


def _by_order(store: Store, epic: str) -> list[str]:
    return sorted(store.parts(epic), key=lambda step: _place(store, step))


def free_steps(store: Store, epic: str) -> list[str]:
    """The steps of an epic that wait for no step or fact, by order; a step that is built already is one too."""
    return [step for step in _by_order(store, epic) if not holding(store, step)]


def holding(store: Store, step: str) -> list[str]:
    """What keeps a step from being free: each fact and step that it needs and that is not there yet."""
    epic = store.items[home(step)]
    following = named_next(store, home(step))[0] if epic["status"] == "building" else None

    def is_there(need: str) -> bool:
        if kind_of(need) == "fact":
            return store.items[need]["status"] == "checked"
        if home(need) != home(step):
            return store.items[home(need)]["status"] == "done"
        return following is not None and _place(store, need) < _place(store, following)

    needs = [need for need in store.items[step]["needs"] if need in store.refs("step", "fact")]
    return [need for need in needs if not is_there(need)]


def not_ready(store: Store, ref: str) -> list[str]:
    """Rule 9: what an epic still lacks before work on it can start."""
    lacks = [] if next_of(store, ref) else [held_next(store, ref) or "it has no next step"]
    return [*_unsettled(store, ref), *lacks, *_owner_lacks(store, ref)]


def _owner_lacks(store: Store, ref: str) -> list[str]:
    """What is missing of the owner's word on their epic."""
    owner = store.items[ref]["owner"]
    if owner in said(store, ref, "no"):
        return [f"{owner} says no to owning it"]
    return [] if owner in said(store, ref, "yes") else [f"{owner} has not said yes to it as it reads now"]


def _unsettled(store: Store, ref: str) -> list[str]:
    """What an epic lacks beside its next step and its owner's word."""
    epic, lacks = store.items[ref], []
    for answer in rests_on(store, ref):
        now = state(store, answer) if answer in store.refs("answer") else "removed"
        if now != "agreed":
            lacks.append(f"{answer} is {now}")
            continue
        # A mark that only an aim of somebody else's epic causes does not hold this one.
        other = {cause for cause in store.refs("aim") if cause not in epic.get("serves", [])}
        if causes := [cause for cause in causes_of(marks(store, answer)) if cause not in other]:
            lacks.append(f"{answer} is marked look again because of {', '.join(causes)}")
    lacks += [] if rests_on(store, ref) else ["it rests on no answer"]
    return lacks + ([] if epic.get("result") else ["it has no result"])


def gaps(store: Store) -> list[str]:
    """Rule 10: where the road does not reach the goal. An epic that is done needs no owner and no new plan."""
    work = {ref: store.items[ref] for ref in store.refs("epic", "step", "later")}
    served = {aim for item in work.values() for aim in item.get("serves", [])}
    carried = {answer for item in work.values() for answer in item.get("rests_on", [])}
    alive = {aim for aim in store.refs("aim") if state(store, aim) != "left out"}
    agreed = {kind: [ref for ref in store.refs(kind) if _is_agreed(store, ref)] for kind in ("aim", "answer")}
    aims = agreed["aim"] if store.main["goal_agreed"] is not None else []
    found = [f"{ref}: no epic or Later item serves this aim" for ref in aims if ref not in served]
    for ref in store.refs("epic"):
        if not alive & set(work[ref].get("serves", [])):
            found.append(f"{ref}: it serves no aim that is still in the goal{_needed_elsewhere(store, ref)}")
        if work[ref]["status"] != "done" and owner_of(store, ref) is None:
            if work[ref]["owner"]:
                found.append(f"{ref}: {work[ref]['owner']}, who owned it, left the room: it needs a new owner")
            elif work[ref]["status"] == "building":
                found.append(f"{ref}: it is building and nobody owns it: it needs a new owner")
        step, held = named_next(store, ref)
        if held and work[ref]["status"] != "done":
            found.append(f"{ref}: its next step {step} waits on {_titles(store, held)}, still to find")
    for ref in store.refs("question"):
        owner = store.items[ref]["owner"]
        if owner and owner_of(store, ref) is None and state(store, ref) == "open":
            found.append(f"{ref}: {owner}, who looked after it, left the room: it needs a new owner")
    found += [f"{ref}: nothing rests on this answer" for ref in agreed["answer"] if ref not in carried]
    for ref in store.refs("epic"):
        lost = [answer for answer in rests_on(store, ref) if answer not in agreed["answer"]]
        link, now = work[ref].get("tracker"), work[ref]["status"]
        if lost and now != "done" and (link or now == "building"):
            is_at, there = ("in the tracker", f" (in the tracker: {quoted(link)})") if link else (now, "")
            again = f"Its tasks go back with /sy:plan <this room's link> {ref}{there}"
            found.append(f"{ref}: it is {is_at} and rests on {', '.join(lost)}, not agreed now. {again}")
    return found


def _titles(store: Store, refs: list[str]) -> str:
    return ", ".join(f"{ref} {quoted(store.items[ref]['title'])}" for ref in refs)


def _needed_elsewhere(store: Store, epic: str) -> str:
    """The steps of other epics that need a step of this one, which would be stuck without it."""
    own, found = store.parts(epic), []
    for step in store.refs("step"):
        needs = [one for one in store.items[step].get("needs", []) if one in own]
        found += [f"{step} needs {', '.join(needs)}"] if needs and step not in own else []
    return f", and {'; '.join(found)}: move what is still needed to another epic" if found else ""


def _steps_to_wait_for(store: Store, step: str) -> list[str]:
    """The steps of other epics that this one needs, while those epics are not done."""
    needs = [one for one in store.items[step].get("needs", []) if one in store.refs("step") and home(one) != home(step)]
    return [one for one in needs if store.items[home(one)]["status"] != "done"]


def _needs_of_others(store: Store, epic: str) -> list[str]:
    """The steps of other epics that the next step needs and that are not done, a sentence each."""
    step = named_next(store, epic)[0]
    return [
        f"its next step {step} needs {_titles(store, [one])} of {home(one)}, which is not done"
        for one in (_steps_to_wait_for(store, step) if step else ())
    ]


def why(store: Store, ref: str) -> str:
    """One sentence on the state, where a reader needs it, with people by their keys."""
    kind, now, made = store.items[ref]["kind"], state(store, ref), decision(store, ref)
    if now == "not ready":
        return "; ".join(not_ready(store, ref))
    if kind == "epic":
        notes = [] if now == "done" else [held_next(store, ref)]
        notes += _needs_of_others(store, ref) if now in ("ready", "building") else []
        notes += [f"{store.items[ref]['owner']} says no to owning it"] if given_up(store, ref) else []
        for answer in rests_on(store, ref) if now == "ready" else []:
            if causes := causes_of(marks(store, answer)):
                again = f"{answer} is marked look again because of {', '.join(causes)}"
                notes.append(f"{again}: /sy:spec will ask about it")
        return "; ".join(filter(None, notes))
    # A decision can count and settle nothing: the goal is still open, or somebody is needed whom it does not cover.
    if made and made[1] == ref and made[2]["to"] == now:
        return "; ".join([f"{made[0]} decided: {now}", *objections(store, ref)])
    if now == "agreed" and kind != "question":
        return "; ".join(objections(store, ref))
    if now == "left out":
        nobody = "Everybody needed said no to it, or who brought it did and nobody else said yes"
        return "; ".join([nobody, *objections(store, ref)])
    if kind == "question" and not needed(store, ref):
        return "it needs an owner, or somebody whom it affects"
    ready = [part for part in ([ref] if kind == "answer" else store.parts(ref)) if holds(store, part)]
    return goal_holds_back(store, ready[0]) if now in ("open", "proposed") and ready else ""


def derive(store: Store) -> Json:
    """The document `room/derived`: states, turns, the words that count, and the gaps, from one read alone."""
    items: Json = {}
    for ref in store.refs("aim", "question", "answer", "epic"):
        yes = yeses(store, ref)
        items[ref] = {
            "state": state(store, ref),
            "waits_on": waits_on(store, ref),
            "yes": [*yes],
            "no": [*said(store, ref, "no")],
            "without": without(store, ref),
            "look": causes_of(active_marks(store, ref)) if kind_of(ref) == "answer" else [],
            "why": why(store, ref),
        }
        if kind_of(ref) in ("aim", "question"):
            made = newest_decision(store, ref)
            if made and made[2]["to"] == "open" and items[ref]["state"] in ("agreed", "left out"):
                made = None
            items[ref] |= {"decided": made[2]["rev"], "decided_by": made[0]} if made else NOT_DECIDED
        if kind_of(ref) in ("question", "epic"):
            items[ref]["owner"] = owner_of(store, ref)
        if kind_of(ref) == "epic":
            items[ref]["next"] = next_of(store, ref)
    return {"rev": store.rev, "items": items, "gaps": gaps(store)}


def settle(store: Store) -> None:
    """Set and clear each `agreed`, and `goal_agreed` once, as rules 2 to 5 stand at the store's rev."""

    def renew(ref: str, free: bool) -> None:
        agreed = store.marks["agreed"]
        if ref in agreed and not holds(store, ref):
            del agreed[ref]
        if ref not in agreed and free and holds(store, ref):
            agreed[ref] = store.rev

    kinds = {kind: [ref for ref, item in store.items.items() if item["kind"] == kind] for kind in ("aim", "answer")}
    for ref in kinds["aim"]:
        renew(ref, free=True)
    aims = [state(store, ref) for ref in store.refs("aim")]
    if store.main["goal_agreed"] is None and "agreed" in aims and "proposed" not in aims:
        store.main["goal_agreed"] = store.rev
    for ref in kinds["answer"]:
        renew(ref, free=not goal_holds_back(store, ref))


# ---- reading the store ----


def parse(texts: dict[str, str | None], missing: Iterable[str] = ()) -> Store:
    """The store in the saved lists of one read, or `Refused` when they are not whole or not of this form."""
    found = {name: _documents(name, text or "") for name, text in texts.items()}
    main = _main_of(found["room"])
    data = {name: {key: doc for key, (doc, _) in docs.items()} for name, docs in found.items()}
    log = data["log"] if texts.get("log") is not None or not main["counts"]["log"] else None
    versions = {f"{name}/{key}": one for name, docs in found.items() for key, (_, one) in docs.items() if one}
    store = Store(main, data["room"].get("derived"), data["items"], {}, log, versions)
    store.marks = data["room"].get("marks", {})
    if faults := [*_not_whole(store), *_take_words(store, data["yes"], {*missing})]:
        advice = "The read is not whole: a page is missing, or a batch landed in between. List all collections again"
        by_hand = f"When the new lists say the same, and no line above says what to do then: {BY_HAND}"
        raise Refused(*faults, f"{advice}, every page, and read them into a new folder", by_hand)
    if faults := list(_malformed(store)):
        raise Refused(*faults, BY_HAND)
    return store


def load(folder: Path) -> Store:
    """The store that `room read` kept in this folder."""
    if not (folder / "room.txt").is_file():
        raise Refused(f"{folder} holds no read: make one with `room read --out <a new folder>`")
    files = {name: folder / f"{name}.txt" for name in (*COLLECTIONS, "missing")}
    texts = {name: read_text(path) if path.is_file() else None for name, path in files.items()}
    missing = texts.pop("missing") or ""
    return parse(texts, missing.split())


def _main_of(room: dict[str, tuple[Json, int]]) -> Json:
    main = room.get("main", ({}, 0))[0]
    if not main:
        raise Refused("the read has no room/main: list the collection `room` again and pass that file as --room")
    form, rev, people = main.get("form"), main.get("rev"), main.get("people")
    if type(form) is not int or form > FORM:
        raise Refused(f"this room has form {quoted(form)} and this tool knows form {FORM}: update Shipyard first")
    if type(rev) is not int or not 0 <= rev < 10**6:
        raise Refused("room/main: rev is missing or wrong", BY_HAND)
    if not isinstance(people, dict) or not people or not all(map(PERSON_KEY.fullmatch, people)):
        raise Refused("room/main: people is not one object with entries by their keys, P1 and on", BY_HAND)
    faults = [one for key, person in people.items() for one in wrong(f"room/main, people.{key}", person, MEMBER, main)]
    if faults := faults + wrong("room/main", main, MAIN | _some(MAIN_MAY_HAVE, main), main):
        raise Refused(*faults, BY_HAND)
    # The server may give keys in another order, and lists of people in `room/derived` follow this one.
    main["people"] = dict(sorted(people.items(), key=lambda one: int(one[0][1:])))
    return main


def _take_words(store: Store, docs: dict[str, Json | None], missing: set[str]) -> Iterator[str]:
    """Take in each person's own words. One person's bad document stops nobody else: it is ignored, with a note."""
    owners = {person["uid"]: key for key, person in store.people.items() if person["uid"]}
    if unknown := sorted(missing - {*owners.values()}):
        yield f"--missing takes keys of people who joined, such as P2, and not {quoted(unknown)}"
    for uid in dict.fromkeys([*owners, *docs]):
        key, doc = owners.get(uid), docs.get(uid)
        if key is None:
            path, who = f"yes/{quoted(uid)[1:-1]}", doc.get("who") if doc else None
            store.ignored[uid] = f"{path} is of nobody in this room: it is ignored, nothing to do"
            if isinstance(who, str) and who in store.people:
                name = store.name(who)
                claim = (
                    f"{path} says it is by {name} ({who}), and the room has another account for them: it is not used"
                )
                store.ignored[uid] = f"{claim}. If {name} wrote it, somebody changed that account. {BY_HAND}"
            continue
        name, spoke, at = f"{store.name(key)} ({key})", store.people[key]["spoke"], doc.get("at") if doc else None
        until = f"it is ignored until the next batch of {name}, which replaces it"
        faults = wrong("", doc, YES, store.main)
        if key in missing and doc and at == spoke and not faults and doc.get("who") == key:
            yield f"the words of {name} are in this read, so leave `--missing {key}` out"
        elif key in missing:
            store.ignored[uid] = f"this read goes on without the words of {name}: --missing"
        elif doc is None and spoke is None:
            continue
        elif doc is not None and doc.get("who") != key:
            store.ignored[uid] = f"yes/{uid} says it is by {quoted(doc.get('who'))} and is not theirs: {until}"
        elif type(at) is int and at > store.rev:
            yield f"yes: this read has words of {name} from rev {at}, and the room in it is of rev {store.rev}"
        elif doc is None or (type(at) is int and at != spoke and spoke is not None):
            yield (
                f"yes: the room has words of {name} from rev {quoted(spoke)}, and this read has"
                f" {'none' if doc is None else f'some of rev {at}'}. List `yes` again; when it is still so, add"
                f" `--missing {key}`, and their words count as not given"
            )
        elif spoke is None or faults:
            fault = "".join(faults[:1]) or ": no batch wrote it"
            store.ignored[uid] = f"yes/{uid}{fault}: {until}"
        else:
            store.yes[key] = doc


def _documents(name: str, text: str) -> dict[str, tuple[Any, int]]:
    """Each document of a saved list with its version; a line may open with a notice, and one without JSON is one.

    In `yes`, a document without data or version is None, so that one person's cannot stop everybody.
    """
    found: dict[str, tuple[Any, int]] = {}
    for number, line in enumerate(text.split("\n"), start=1):
        start = line.find('{"')
        if start < 0:
            continue
        reply = read_json(line[start:], f"{name}, line {number}")
        docs = [reply] if "id" in reply else reply.get("docs")
        for doc in docs if isinstance(docs, list) else [None]:
            key, data, version = (doc.get(one) if isinstance(doc, dict) else None for one in ("id", "data", "version"))
            if name == "yes" and isinstance(key, str) and not (isinstance(data, dict) and type(version) is int):
                data, version = None, version if type(version) is int else 0
            elif not isinstance(key, str) or not isinstance(data, dict) or type(version) is not int:
                raise Refused(f"{name}, line {number}: {quoted(key)} has no data or no version: save that list again")
            if key in found:
                raise Refused(f"{name} has {quoted(key)} twice, so two reads are mixed: save that list again")
            found[key] = (data, version)
    return found


def _malformed(store: Store) -> Iterator[str]:
    """Each stored document that does not have the form, so that no rule works on a value it cannot trust."""
    main = store.main
    yield from wrong("room/marks", store.marks, MARKS, main)
    for ref, item in store.items.items():
        kind = kind_of(ref)
        if kind is None or item.get("kind") != kind or home(ref) not in store.items:
            yield f"items: {quoted(ref)} is not a reference of its kind, or its question or epic is missing"
            continue
        _fill(item, kind)
        own = {name: maybe(one) if one.empty is None else one for name, one in FIELDS[kind].items()}
        may = MAY_BE_ABSENT | MAY_HAVE.get(kind, {})
        yield from wrong(f"items/{ref}", item, ITEM | _some(may, item) | own, main)
    for key, entry in (store.log or {}).items():
        if not LOG_ID.fullmatch(key) or entry.get("rev") != int(key):
            yield f"log: {quoted(key)} is not the id of its rev"
        yield from wrong(f"log/{quoted(key)}", entry, LOG, main)


def _says_nothing(value: object) -> bool:
    return value is None or (isinstance(value, str) and not value.strip())


def _drop_empty(item: Json, kind: str) -> None:
    """Take out each field that stands only while it says something: what a checked fact waited for is over."""
    for name in MAY_HAVE.get(kind, {}):
        if _says_nothing(item.get(name)) or item.get("status") == "checked":
            item.pop(name, None)


def _fill(item: Json, kind: str) -> None:
    """In an item, null and a key that is not there are one thing: the empty value, or no key where that may be."""
    for name in MAY_BE_ABSENT:
        if item.get(name) in (None, False):
            item.pop(name, None)
    _drop_empty(item, kind)
    for name, one in FIELDS[kind].items():
        if item.get(name) is None:
            item[name] = deepcopy(one.empty)


def _totals(store: Store) -> tuple[int, Json]:
    """How many items there are, the rev of the newest, and the sum of all: an older page never gives the same sum."""
    revs = [item["at"] for item in store.items.values() if type(item.get("at")) is int]
    return len(store.items), {"items": max(revs, default=0), "sum": sum(revs)}


def _not_whole(store: Store) -> Iterator[str]:
    count, now = _totals(store)
    due, last = store.main["counts"], store.main["last"]
    for name, doc in (("derived", store.derived), ("marks", store.marks)):
        if not doc or doc.get("rev") != store.rev:
            yield f"room: room/{name} is missing or is not of rev {store.rev}, as room/main is"
    if count != due["items"]:
        yield f"items: the room has {due['items']} documents and this read has {count}"
    elif now["items"] != last["items"]:
        yield f"items: the newest change is at rev {last['items']}, in this read at {now['items']}"
    elif now["sum"] != last["sum"]:
        yield "items: some are older than the room says, so pages of two moments are mixed"
    if store.log is None:
        return
    newest = max((int(key) for key in store.log if LOG_ID.fullmatch(key)), default=0)
    if len(store.log) != due["log"]:
        yield f"log: the room has {due['log']} documents and this read has {len(store.log)}"
    elif newest != store.rev:
        yield f"log: the newest change is at rev {store.rev}, in this read at {newest}"


# ---- one batch ----


class Batch:
    """One person's changes on one read. `run` gives the new store and its log entry, or `Refused` with the faults."""

    def __init__(self, old: Store, changes: Json, uid: str, work: Path, on: str) -> None:
        self.old, self.new, self.changes = old, deepcopy(old), changes
        self.uid, self.work, self.on = uid, work, on
        self.rev = self.new.main["rev"] = old.rev + 1
        self.me = next((key for key, person in old.people.items() if person["uid"] == uid), "")
        self.faults: list[str] = []
        self.refs: dict[str, str] = {}
        self.spoken: set[str] = set()
        self.touched: set[str] = set()
        self.said_was: dict[str, list[Json]] = {}
        self.decided: dict[str, str] = {}
        self.next_given: dict[str, str] = {}

    def run(self) -> tuple[Store, Json]:
        """The store as the batch leaves it, and its log entry. The old store stays as it was."""
        stages = (self._read_top, self._join, self._room, self._remove, self._add, self._change)
        for stage in (*stages, self._next, self._reword, self._mark, self._look, self._words):
            stage()
            if self.faults:
                raise Refused(*dict.fromkeys(self.faults))
        settle(self.new)
        return self.new, self._close()

    def _fault(self, line: str) -> None:
        self.faults.append(line)

    def _read_top(self) -> None:
        lists, objects = ("add", "say", "decide", "keep", "look"), ("join", "change", "room")
        known = ("did", "from", "names_driver", *lists, *objects)
        if extra := sorted(set(self.changes) - set(known)):
            self._fault(f"changes.json has no part {quoted(extra)}: it takes {', '.join(known)}")
        if not _is_words(self.changes.get("did")):
            self._fault("`did` is missing: say in one line what this batch does")
        for kind, keys, what in ((list, lists, "a list of objects"), (dict, objects, "one object")):
            for key in keys:
                if not isinstance(self.changes.get(key, kind()), kind):
                    self._fault(f"`{key}` is {what}")

    def _entries(self, key: str, *need: str, may: tuple[str, ...] = ()) -> Iterator[Json]:
        """The entries of one part that have the keys they need and no other; the rest are faults."""
        for number, entry in enumerate(self.changes.get(key, []), start=1):
            if isinstance(entry, dict) and set(need) <= set(entry) <= {*need, *may}:
                yield entry
            else:
                self._fault(f"`{key}` entry {number} takes exactly {', '.join([*need, *may])}")

    # -- people and who drives --

    def _join(self) -> None:
        join, people = self.changes.get("join"), self.new.people
        here = bool(self.me) and people[self.me]["left"] is None
        if join is None:
            if self.me and not here:
                self._fault(f'{self.new.name(self.me)} left the room: add `"join": {{"as": "{self.me}"}}` to come back')
            elif not self.me:
                self._fault('this account is not in the room: add `"join": {"as": "new", "name": ...}`, or their key')
            return
        key, name = join.get("as"), join.get("name")
        if here or (self.me and key != self.me):
            self._fault(f"this account is {self.me} already: " + ("leave `join` out" if here else "join as that key"))
        elif key != "new" and not (isinstance(key, str) and key in people):
            self._fault('`join` takes `as`: "new", or the key of the entry that is theirs')
        elif key != "new" and people[key]["uid"] not in (None, self.uid):
            self._fault(f"{key} is another account: join as an entry that nobody has joined yet, or as new")
        elif name := self._free_name(people[key]["name"] if key != "new" and name is None else name, key):
            self.me = key if key != "new" else self._new_person(name)
            people[self.me] |= {"name": name, "uid": self.uid, "joined": self.rev, "left": None}

    def _free_name(self, given: object, own: str | None = None) -> str:
        """The name as it is stored, or an empty string when it cannot be this person's name."""
        name = _plain_name(given)
        if fault := _name_fault(name):
            self._fault(fault)
            return ""
        for key, person in self.new.people.items():
            if key != own and _plain_name(person["name"]).casefold() == name.casefold():
                may_be = person["uid"] is None or person["left"] is not None
                same = f'join as "{key}" when that is this person, else ' if may_be else ""
                self._fault(f"{key} is called {quoted(name)} too: {same}add a surname to `name`")
                return ""
        return name

    def _new_person(self, name: str) -> str:
        key = f"P{1 + max(int(key[1:]) for key in self.new.people)}"
        if not PERSON_KEY.fullmatch(key):
            self._fault(f"no key is left for {quoted(name)} after P{int(key[1:]) - 1}. {BY_HAND}")
        self.new.people[key] = {"name": name, **dict.fromkeys(("uid", "joined", "left", "on", "spoke")), "seen": 0}
        return key

    def _must_drive(self, what: str) -> bool:
        if drives(self.new, self.me, self.rev, self.on):
            return True
        now = self.new.names(drive_now(self.new, self.on))
        self._fault(f"only who drives can {what}: that is {now or 'nobody now'}")
        return False

    def _room(self) -> None:
        room, known = self.changes.get("room", {}), ("goal", "title", "invite", "left", "driver", "acting", "tracker")
        if extra := sorted(set(room) - set(known)):
            self._fault(f"`room` has no field {quoted(extra)}: it takes {', '.join(known)}")
        vote = self.changes.get("names_driver")
        if vote is not None and self._is_here(vote, "names_driver"):
            self._doc()["names_driver"] = {"who": vote, "rev": self.rev}
        if "driver" in room and "acting" in room:
            self._fault("`driver` and `acting` cannot go together: the new driver says who acts for them")
        elif "driver" in room and self._is_here(room["driver"], "driver"):
            self._hand_over(room["driver"])
        elif "acting" in room:
            self._act(room["acting"])
        for key in ("goal", "title"):
            if key in room and self._may_reword(key, room[key]):
                self.new.main[key] = room[key]
        if "invite" in room and self._must_drive("invite people"):
            for name in room["invite"] if isinstance(room["invite"], list) else [""]:
                if free := self._free_name(name):
                    self._new_person(free)
        if "left" in room and self._must_drive("say that somebody left"):
            self._leave(room["left"])
        if "tracker" in room:
            self._track(room["tracker"])

    def _is_here(self, key: object, part: str) -> bool:
        person = self.new.people.get(key) if isinstance(key, str) else None
        if person and person["uid"] and person["left"] is None:
            return True
        self._fault(f'`{part}` takes the key, such as "P2", of somebody who has joined the room and not left')
        return False

    def _hand_over(self, key: str) -> None:
        now, drove = driver(self.old), self.new.main["drove"]
        missing = self._no_vote_for(key, now) if self.me != now else []
        if key == now:
            self._fault(f"{self.new.name(key)} drives already: leave `driver` out")
        elif missing:
            self._fault(
                "only the driver hands over. When the driver is gone, each other person first names the same new one in"
                f" their own session, with `names_driver`. No such vote yet from {self.new.names(missing)}"
            )
        else:
            for turn in drove:
                turn["to"] = self.rev if turn["to"] is None else turn["to"]
            drove.append({"who": key, "from": self.rev, "to": None, "until": None})

    def _no_vote_for(self, key: str, now: str | None) -> list[str]:
        """Everybody here but the present driver whose newest vote since the last handover does not name this person."""
        last = max((turn["from"] for turn in self.old.main["drove"]), default=-1)
        votes = {who: doc["names_driver"] for who, doc in self.new.yes.items()}
        named = {who for who, vote in votes.items() if vote and vote["who"] == key and vote["rev"] > last}
        here = [who for who, one in self.new.people.items() if one["uid"] and one["left"] is None]
        return [who for who in here if who not in named and who != now]

    def _act(self, acting: object) -> None:
        now = driver(self.old)
        if self.me != now:
            self._fault(f"only the driver, {self.new.name(now or 'driver')}, says who acts for them")
        elif isinstance(acting, dict) and set(acting) == {"who", "until"} and is_date(acting["until"]):
            if acting["until"] < self.on or acting["who"] == self.me:
                self._fault(f"`acting` takes somebody else, until {self.on} or later")
            elif self._is_here(acting["who"], "acting"):
                self._end_acting()
                self.new.main["drove"].append({**acting, "from": self.rev, "to": None})
        elif acting in (None, "none"):
            self._end_acting()
        else:
            self._fault('`acting` is an object such as {"who": "P2", "until": "2027-03-14"}, or "none" to end it')

    def _track(self, link: object) -> None:
        now, stored = driver(self.old), self.old.main.get("tracker")
        if self.me != now:
            # Not somebody who acts for them: the Epic is assigned to the account that sets this.
            self._fault(f"only the driver, {self.new.name(now or 'driver')}, sets `tracker`, in their own session")
        elif link != "none" and not (isinstance(link, str) and link.isprintable() and LINK.fullmatch(link)):
            self._fault('`tracker` takes the link of the meta epic, one http or https address, or "none"')
        elif link not in ("none", stored) and stored:
            self._fault(
                f'the room has the meta epic {quoted(stored)}. To give it another, first write "tracker": "none"'
            )
        else:
            self.new.main["tracker"] = "" if link == "none" else link

    def _end_acting(self, who: str | None = None) -> None:
        for turn in self.new.main["drove"]:
            if turn["to"] is None and turn["until"] is not None and who in (None, turn["who"]):
                turn["to"] = self.rev

    def _leave(self, key: object) -> None:
        if not isinstance(key, str) or key not in self.new.people or self.new.people[key]["left"] is not None:
            self._fault('`left` takes the key, such as "P2", of one person who is in the room')
        elif key == driver(self.new):
            self._fault(f"{self.new.name(key)} drives: name a new `driver` first")
        else:
            self.new.people[key]["left"] = self.rev
            self._end_acting(key)

    def _may_reword(self, key: str, words: object) -> bool:
        """Whether this person may change the goal's sentence or the title, and saw the words they replace."""
        now, before = self.old.main[key], len(self.faults)
        if not (_is_line(words, 200) if key == "title" else _is_words(words)):
            self._fault(f"`{key}` is text, and not empty; a title is one line of at most 200 characters")
        elif key == "title":
            self._must_drive("change the title")
        elif not self._touches_an_aim():
            self._fault("`goal` sums up the aims: change it in a batch that adds, changes or settles one")
        if len(self.faults) == before and now not in ("", words):
            seen = self._read_main("from", self.changes.get("from"))
            if seen and seen.get(key) != now:
                self._fault(f"the {key} was changed after {self.changes['from']}: read again, it is now {quoted(now)}")
        return len(self.faults) == before

    def _touches_an_aim(self) -> bool:
        entries = [entry for part in ("add", "say", "decide") for entry in self.changes.get(part, [])]
        entries = [entry for entry in entries if isinstance(entry, dict)]
        refs = [*self.changes.get("change", {}), *(entry.get("ref") for entry in entries)]
        return "aim" in [*map(kind_of, refs), *(entry.get("kind") for entry in entries)]

    # -- items --

    def _add(self) -> None:
        entries = [entry if isinstance(entry, dict) else {} for entry in self.changes.get("add", [])]
        given = {}
        # Answers and steps come last, so that each finds its question or epic wherever that stands in the list.
        for entry in sorted(entries, key=lambda entry: entry.get("kind") in ("answer", "step")):
            name, kind = entry.get("as"), entry.get("kind")
            if not isinstance(name, str) or not NAME_IN_FILE.fullmatch(name) or name in self.refs:
                self._fault(f"`add`: {quoted(name)} is no `as` name: small letters, digits, hyphens, each name once")
            elif not isinstance(kind, str) or kind not in FIELDS:
                self._fault(f"{name}: `kind` is one of {', '.join(FIELDS)}")
            elif ref := self._next_ref(name, kind, entry):
                self.refs[name] = ref
                given[name] = {key: v for key, v in entry.items() if key not in ("as", "kind", PARENT.get(kind))}
                item: Json = {"kind": kind, "title": "", "text": "", "at": self.rev, "words": self.rev}
                item |= {key: deepcopy(one.empty) for key, one in FIELDS[kind].items()}
                item |= {"by": self.me} if kind == "aim" else {}
                self.new.items[ref] = item
        for name, fields in given.items():
            self._set_fields(name, self.refs[name], {"title": None, **fields})

    def _next_ref(self, name: str, kind: str, entry: Json) -> str | None:
        """The next free number, or the next letter in its question or epic; none is ever used twice."""
        if kind not in PARENT:
            letter = next(letter for letter, one in KINDS.items() if one == kind)
            last = max((int(ref[1:]) for ref in self.new.items if kind_of(ref) == kind), default=0)
            if kind_of(ref := f"{letter}{last + 1}"):
                return ref
            self._fault(f"{name}: no number is left for a new {kind} after {letter}{last}. {BY_HAND}")
            return None
        parent = entry.get(PARENT[kind])
        whole = self.refs.get(parent, parent) if isinstance(parent, str) else ""
        if whole not in self.new.refs(PARENT[kind]):
            self._fault(f"{name}: `{PARENT[kind]}` names the {PARENT[kind]} it belongs to: a reference or `as` name")
            return None
        letters = [ref[-1] for ref in self.new.items if home(ref) == whole and ref != whole]
        if "z" in letters:
            self._fault(f"{name}: {whole} has no letter left, so put it under another {PARENT[kind]}")
            return None
        return whole + chr(1 + ord(max(letters, default="`")))

    def _remove(self) -> None:
        """Removals go before `add` and every other change, so that nothing newly names what this batch removes."""
        self._change(removals=True)

    def _change(self, removals: bool = False) -> None:
        entries = self.changes.get("change", {}).items()
        changes = {ref: one for ref, one in entries if (isinstance(one, dict) and "removed" in one) == removals}
        made_from = self._read_main("from", self.changes.get("from")) if changes else None
        for ref, given in changes.items():
            if not self._in_room(ref) or made_from is None:
                continue
            if not isinstance(given, dict) or not given:
                self._fault(f"{ref}: `change` gives it an object of fields")
                continue
            for part in [ref, *self.old.parts(ref)] if "removed" in given else [ref]:
                if (at := self.old.items[part]["at"]) > made_from["rev"]:
                    since = f"{part} was changed at rev {at}{self._by(at)}, after {self.changes['from']}"
                    self._fault(f"{since}. Read again, and write this change from how it reads now")
            self._set_fields(ref, ref, given)

    def _in_room(self, ref: object) -> bool:
        item = self.old.items.get(ref) if isinstance(ref, str) else None
        if item is not None and not item.get("removed"):
            return True
        if item is not None:
            self._fault(f"{ref} was removed: leave it out")
        elif isinstance(ref, str) and ref in self.refs:
            self._fault(f"{ref} is new in this batch: send it first, read again, then write this with that read")
        else:
            self._fault(f"{quoted(ref)} is no item of this room: use a reference from the read, such as Q3b")
        return False

    def _set_fields(self, name: str, ref: str, given: Json) -> None:
        item, is_new = self.new.items[ref], ref not in self.old.items
        fields = fields_of(item["kind"])
        if given.get("next") is not None:
            self.next_given[ref] = name
        for key, value in given.items():
            if key in BY_CODE or key == "kind":
                self._fault(f"{name}: only code sets `{key}`, so leave it out")
            elif key in ("note", "notes"):
                self._add_notes(name, item, [{"who": self.me, "words": value}] if key == "note" else value)
            elif key == "removed" and value is True and not is_new and (others := self._others_who_want(ref)):
                says = f"{self.new.names(others)} brought this aim or said yes to it"
                self._fault(f"{name}: {says}. Do not remove it: leave it out")
            elif key == "removed" and value is True and not is_new:
                for part in [ref, *self.new.parts(ref)]:
                    self.new.items[part]["removed"] = True
            elif key == "by" and not is_new:
                self._fault(f"{name}: who brought an aim never changes, so leave `by` out")
            elif key in fields:
                self._set_field(name, item, key, fields[key], value)
            else:
                known = ", ".join([*fields, "note", "notes", "removed (true, on an item in the room)"])
                self._fault(f"{name}: {item['kind']} does not take {quoted(key)}: {quoted(value)}. It takes {known}")
        if item.get("status") == "checked" and isinstance(given.get("waits_for"), str) and given["waits_for"].strip():
            self._fault(f"{name}: it is checked, so it waits for nothing: leave `waits_for` out")
        _drop_empty(item, item["kind"])
        if item.get("next") and home(item["next"]) != ref:
            self._fault(f"{name}: `next` takes a step of this epic")
        if item["kind"] == "question" and not is_new:
            self._check_dropped(name, ref, given.get("notes"))
        if item["kind"] == "epic":
            self._check_status(name, ref, None if is_new else self._holder(ref))

    def _holder(self, epic: str) -> str | None:
        """The owner whose word a change to an epic needs: nobody once they leave, also in this same batch."""
        owner = owner_of(self.old, epic)
        return owner if owner and self.new.people[owner]["left"] is None else None

    def _others_who_want(self, ref: str) -> list[str]:
        """Who else brought or wants an aim; the driver, or a no from everybody, leaves it out where all can read it."""
        if kind_of(ref) != "aim":
            return []
        by, no = self.old.items[ref]["by"], said(self.old, ref, "no")
        brought = [by] if by and self.new.people[by]["left"] is None and by not in no else []
        return [who for who in dict.fromkeys([*brought, *yeses(self.old, ref)]) if who != self.me]

    def _check_dropped(self, name: str, ref: str, notes: object) -> None:
        """Somebody else who has not answered leaves `affects` only with their own words, as a note beside it."""
        excused = [one.get("who") for one in notes if isinstance(one, dict)] if isinstance(notes, list) else []
        asked = [who for who in self.old.items[ref]["affects"] if who != self.me and who not in excused]
        if silent := [who for who in dropped(self.old, self.new, ref) if who in asked]:
            leave = "leave them in `affects`, or give their own words in `notes`"
            self._fault(f"{name}: {self.new.names(silent)} has not answered: {leave}")

    def _check_status(self, name: str, ref: str, owner: str | None) -> None:
        item, before = self.new.items[ref], self.old.items.get(ref)
        if item["status"] == (before or {}).get("status", "none"):
            return
        # Who says in this batch that they leave themselves still speaks in it.
        mine = item["owner"] == self.me or item["status"] not in UNDER_WAY
        speaks = owner or (self.me if mine else owner_of(self.new, ref))
        if before and item["owner"] != before["owner"]:
            self._fault(f"{name}: `owner` and `status` cannot change in one batch: send the owner first")
        elif speaks is None:
            self._fault(f"{name}: `status` is its owner's word, and it has no owner: name one first")
        elif speaks != self.me:
            self._fault(f"{name}: `status` is its owner's word: write it in the session of {self.new.name(speaks)}")

    def _set_field(self, name: str, item: Json, key: str, kind: Type, value: Any) -> None:
        if value is None:
            value = deepcopy(kind.empty)
        if kind.refs and isinstance(value, list):
            value = [self.refs.get(one, one) if isinstance(one, str) else one for one in value]
        elif kind.refs and isinstance(value, str):
            value = self.refs.get(value, value)
        if (value is not None and not kind.fits(value, self.new.main)) or (key == "title" and not _is_words(value)):
            wanted = kind.wanted + (", or null for none" if kind.refs and kind.empty is None else "")
            self._fault(f"{name}: `{key}` is {wanted}, and not {quoted(value)}")
            return
        given, before = (one if isinstance(one, list) else [one] for one in (value, item.get(key)))
        for one in [one for one in given if one is not None and one not in before]:
            if one in self.new.people and kind.refs == PERSON.refs:
                if self.new.people[one]["left"] is not None:
                    self._fault(f"{name}: `{key}` names {self.new.name(one)}, who left the room")
            elif kind.refs and one not in self.new.refs(*kind.refs):
                self._fault(f"{name}: `{key}` names {one}, which is not in the room")
        item[key] = value

    def _add_notes(self, name: str, item: Json, notes: object) -> None:
        """Add the notes that are new, each with who wrote it when that is not who said it."""
        there = [(note["who"], note["words"]) for note in item.get("notes") or []]
        # What somebody else wrote down for a person does not stand for that person's own note.
        brought = [(note["who"], note["words"]) for note in item.get("notes") or [] if "by" in note]

        def is_known(one: Any) -> bool:
            if not isinstance(one, dict):
                return False
            same = (one.get("who"), one.get("words"))
            own = one.get("who") == self.me and "by" not in one
            return same in there and not (own and there.count(same) == brought.count(same))

        if isinstance(notes, list):
            notes = [one for one in notes if not is_known(one)]
        for one in notes if isinstance(notes, list) else []:
            if isinstance(one, dict) and isinstance(who := one.get("who"), str) and who not in self.new.people:
                self._fault(
                    f"{name}: {quoted(who)} is not in the room: the driver can add them with"
                    ' `"room": {"invite": [name]}`, also in this batch, and then their key goes in `who`'
                )
                return
        form = {"who": PERSON, "words": Type(lambda value, _: _is_words(value))}
        if not isinstance(notes, list) or any(wrong("", one, form, self.new.main) or len(one) > 2 for one in notes):
            self._fault(f'{name}: `note` is text; `notes` is a list such as [{{"who": "P2", "words": "It rains"}}]')
            return
        added = [{"who": note["who"], "on": self.on, "words": note["words"]} for note in notes]
        for note in added:
            note |= {"by": self.me} if note["who"] != self.me else {}
        item["notes"] = [*(item.get("notes") or []), *added]

    def _next(self) -> None:
        """Rule 9: no batch names as `next` a step that a fact holds, as the whole batch leaves them."""
        for epic, name in self.next_given.items():
            step, held = named_next(self.new, epic) if kind_of(epic) == "epic" else (None, [])
            if held:
                self._fault(
                    f"{name}: `next` names {step}, which waits on {_titles(self.new, held)}, still to find:"
                    " name another step, or leave `next` out"
                )

    def _reword(self) -> None:
        """Move `words` on each item where what people say yes to is not what it was; its owner's while under way."""

        def says(store: Store, ref: str) -> list[Any]:
            item = store.items[ref]
            if item["kind"] != "epic":
                return [item.get(key) for key in ("title", "text", "cost")]
            steps = [(step, store.items[step]["title"]) for step in store.parts(ref)]
            return [item.get(key) for key in ("title", "text", "result", "owner", "removed")] + steps

        for ref, item in self.old.items.items():
            if says(self.old, ref) == says(self.new, ref):
                continue
            now, owner = self.new.items[ref], self._holder(ref) if item["kind"] == "epic" else None
            now["words"] = self.rev
            if owner is None or item["status"] not in UNDER_WAY:
                continue
            if given_up(self.old, ref):
                # Anybody can give it a new owner. Any other change would end the owner's no without a word.
                if now["owner"] == owner and not now.get("removed"):
                    self._fault(
                        f"{ref}: {self.new.name(owner)} says no to owning it. Give it a new `owner` in this batch or"
                        " before it, or let them take their no back first"
                    )
            elif owner != self.me:
                self._fault(
                    f"{ref} is {item['status']}: its title, text, result, owner and steps change only in the session of"
                    f" {self.new.name(owner)}. Write a `note` on it instead"
                )

    def _mark(self) -> None:
        """Rule 7: note each change under an answer in its `look`, also when nobody has said yes to it yet.

        Taking out of a list what was removed before is no change: people saw it go.
        """
        old, new = self.old.items, self.new.items

        def changed(ref: str) -> bool:
            fields = ("words", "status", "source", "removed")
            return ref in old and any(old[ref].get(key) != new[ref].get(key) for key in fields)

        for ref in [ref for ref in self.new.refs("answer") if ref in old]:
            was, now = ({key: {*item.get(key, [])} for key in ("for", "against")} for item in (old[ref], new[ref]))
            causes = {one for one in set().union(*was.values(), *now.values()) if one in new and changed(one)}
            causes |= was["for"] - now["for"] | was["against"] ^ now["against"]
            causes |= {one for one in now["for"] - was["for"] if new[one].get("status") != "checked"}
            causes -= {one for one in causes if old.get(one, {}).get("removed")}
            if causes:
                self._look_again(ref, sorted(causes, key=_order))

    def _look_again(self, ref: str, causes: list[str]) -> None:
        look = self.new.marks["look"]
        look[ref] = look.get(ref, {}) | dict.fromkeys(causes, self.rev)

    def _look(self) -> None:
        for entry in self._entries("look", "ref", "because"):
            ref, cause = entry["ref"], entry["because"]
            cause = self.refs.get(cause, cause) if isinstance(cause, str) else ""
            if not self._in_room(ref):
                continue
            if kind_of(ref) == "answer" and cause in self.new.items:
                self._look_again(ref, [cause])
            else:
                self._fault("`look` takes an answer as `ref`, and as `because` the item in the room that changed")

    # -- words --

    def _doc(self) -> Json:
        """This person's own words, about to change. A document of theirs that is ignored is not taken over."""
        doc = self.new.yes.get(self.me)
        if doc is None:
            doc = {"who": self.me, "said": {}, "decided": {}, "kept": [], "names_driver": None}
            self.new.yes[self.me] = doc
        self.new.people[self.me]["spoke"] = self.rev
        doc["at"] = self.rev
        return doc

    def _read_main(self, part: str, name: object) -> Json | None:
        """`room/main` in the read folder that a person's words or changes come from."""
        if not isinstance(name, str) or not READ.fullmatch(name):
            self._fault(f'`{part}` is missing: it names the read folder that this was written or shown from, as "r3"')
            return None
        if not (self.work / name / "room.txt").is_file():
            self._fault(f"`{part}`: there is no read {name} beside this one, so name the one that was used")
            return None
        main = _main_of(_documents("room", read_text(self.work / name / "room.txt")))
        if type(main.get("rev")) is int and main["rev"] <= self.old.rev:
            return main
        self._fault(f"{name} is newer than the read you gave: run this on the newest read")
        return None

    def _by(self, rev: int) -> str:
        entry = (self.old.log or {}).get(f"{rev:06}")
        return f" by {self.old.name(entry['who'])}" if entry else ""

    def _entry(self, ref: str, given: Json) -> Json | None:
        """What this person typed, with the rev they were shown; a fault when the item was reworded since."""
        if not _is_words(given.get("words")):
            self._fault(f"{ref}: `words` holds what {self.new.name(self.me)} typed: quote it")
            return None
        shown = self._read_main("shown", given.get("shown"))
        if shown is None:
            return None
        for one in dict.fromkeys([ref, home(ref)]):
            words = self.new.items[one]["words"]
            if words == self.rev:
                self._fault(f"{one} is reworded or opened in this same batch: send that and read again first")
                return None
            if words > shown["rev"]:
                since = f"{one} was changed at rev {words}{self._by(words)}, after {given['shown']}"
                self._fault(f"{since}. Read again, show {self.new.name(self.me)} the new words, ask again")
                return None
        return {"words": given["words"], "on": self.on, "rev": self.rev, "seen": shown["rev"]}

    def _words(self) -> None:
        """What is taken back goes first, and decisions come before a yes, so that no order in the file matters."""
        if self.uid in self.old.ignored:
            self._doc()
        self._say(taken_back=True)
        self._decide()
        self._say(taken_back=False)
        self._keep()

    def _speaks_once(self, ref: str, on_question: bool) -> bool:
        """Whether this is the batch's first word on the item, and its first yes or decision on the question."""
        keys = {ref, home(ref)} if on_question else {ref}
        doubled = sorted(keys & self.spoken)
        if doubled:
            what = f"{', '.join(doubled)} gets two words of one person in this batch"
            self._fault(f"{what}: ask which one they mean. A decision is its author's own yes too")
        self.spoken |= keys
        self.touched.add(ref)
        return not doubled

    def _take(self, part: str, ref: str) -> None:
        """Move this person's older entry on the item out of their document and into the log."""
        old = self._doc()[part].pop(ref, None)
        if old is not None:
            self.said_was.setdefault(ref, []).append(old)

    def _take_other_answers(self, ref: str) -> None:
        """A person has one word on a question: a new one ends their yes and their decision on its other answers."""
        for other in [one for one in self.new.items if home(one) == home(ref) and one not in (ref, home(ref))]:
            self._take("decided", other)
            if self._doc()["said"].get(other, {}).get("say") == "yes":
                self._take("said", other)

    def _decide(self) -> None:
        takes = {"agreed": ("aim", "answer"), "left out": ("aim",), "open": ("aim", "question")}
        for given in self._entries("decide", "ref", "to", "words", "shown"):
            ref, to = given["ref"], given["to"]
            if not self._must_drive("decide") or not self._in_room(ref):
                continue
            if not isinstance(to, str) or kind_of(ref) not in takes.get(to, ()):
                self._fault(f"{ref}: `to` is agreed (aim, answer), left out (aim) or open (aim, question)")
                continue
            entry = self._entry(ref, given)
            if not self._speaks_once(ref, on_question=True) or entry is None:
                continue
            doc, whole = self._doc(), self.new.items[home(ref)]
            self._take("decided", ref)
            if to != "open":
                self._take_other_answers(ref)
            if doc["said"].get(ref, {}).get("say") == {"agreed": "no", "left out": "yes"}.get(to):
                self._take("said", ref)
            whole |= {"words": self.rev} if to == "open" else {}
            self.new.marks["decided"][home(ref)] = self.rev
            self.decided[ref] = to
            doc["decided"][ref] = {"to": to, "for": self._decides_for(ref) if to != "open" else [], **entry}

    def _decides_for(self, ref: str) -> list[str]:
        """Each needed person but the author who has no yes there that counts, or for whom a mark is active."""
        yes, marked = said(self.new, ref, "yes"), marks(self.new, ref)
        return [who for who in needed(self.new, ref) if who != self.me and (who not in yes or who in marked)]

    def _say(self, taken_back: bool) -> None:
        for given in self._entries("say", "ref", "say", may=("words", "shown")):
            ref, say = given["ref"], given["say"]
            if (say == "none") != taken_back or not self._in_room(ref):
                continue
            if say not in ("yes", "no", "none") or kind_of(ref) not in ("aim", "answer", "epic"):
                self._fault(f"{ref}: `say` is yes, no or none, on an aim, an answer or an epic")
                continue
            if (self.decided.get(ref), say) in (("agreed", "yes"), ("left out", "no")):
                continue  # The decision is its author's own word already.
            entry = self._entry(ref, given) if say != "none" else {}
            if not self._speaks_once(ref, on_question=say == "yes") or entry is None:
                continue
            doc = self._doc()
            decided = doc["decided"].get(ref, {}).get("to")
            if say == "none" and ref not in doc["said"] and decided not in ("agreed", "left out"):
                self._fault(f"{self.new.name(self.me)} has no word on {ref} to take back: leave it out")
            self._take("said", ref)
            if decided != "open" and (say == "none" or (decided, say) in (("agreed", "no"), ("left out", "yes"))):
                self._take("decided", ref)
            if say == "yes":
                self._take_other_answers(ref)
            if entry:
                doc["said"][ref] = {"say": say, **entry}

    def _keep(self) -> None:
        for given in self._entries("keep", "ref", "words", "shown"):
            ref = given["ref"]
            if not self._must_drive("keep what is settled") or not self._in_room(ref):
                continue
            if kind_of(ref) not in ("aim", "question"):
                self._fault(f"`keep` takes the aim or the question, not {ref}")
            elif state(self.old, ref) not in ("agreed", "left out"):
                self._fault(f"{ref} is not settled, so there is nothing to keep: decide, or leave `keep` out")
            elif entry := self._entry(ref, given):
                self.touched.add(ref)
                self._doc()["kept"].append({"ref": ref, **entry})

    # -- the end --

    def _close(self) -> Json:
        """Stamp what changed, bring `room/main` and `room/derived` up to date, and give the log entry."""
        old, new, was = self.old, self.new, {}
        for ref, item in new.items.items():
            before = old.items.get(ref)
            if before != item:
                item["at"] = self.rev
                self.touched.add(ref)
                if before and any(before.get(key) != item.get(key) for key in {*before, *item} - {*BY_CODE}):
                    was[ref] = before
        for part in ("agreed", "look"):
            was_marked, marked = old.marks[part], new.marks[part]
            self.touched |= {ref for ref in {*was_marked, *marked} if was_marked.get(ref) != marked.get(ref)}
        # A join comes before the catch-up, so it does not move what the person has seen.
        new.people[self.me] |= {"on": self.on} if "join" in self.changes else {"on": self.on, "seen": self.rev}
        count, last = _totals(new)
        new.main["last"] = new.main["last"] | last
        new.main["counts"] = new.main["counts"] | {"items": count, "log": old.main["counts"]["log"] + 1}
        new.derived, new.marks["rev"] = derive(new), self.rev
        entry = {"rev": self.rev, "who": self.me, "on": self.on, "did": self.changes["did"], "id": uuid.uuid4().hex}
        added = sorted(new.items.keys() - old.items.keys(), key=_order)
        before, after = face(old), face(new)
        entry |= {"changed": sorted(self.touched, key=_order), "added": added, "was": was, "said_was": self.said_was}
        return entry | {"room_was": {key: value for key, value in before.items() if value != after[key]}}


def face(store: Store) -> Json:
    """What of the room itself a person who comes back has to hear when it changes."""
    drove, status = store.main["drove"], {}
    for key, person in store.people.items():
        now = "left" if person["left"] is not None else "is invited" if person["joined"] is None else "is here"
        status[key] = f"{quoted(person['name'])} {now}"
    acting = [{"who": one["who"], "until": one["until"]} for one in drove if one["to"] is None and one["until"]]
    found = {"title": store.main["title"], "goal": store.main["goal"], "driver": driver(store)}
    found["tracker"] = store.main.get("tracker")
    return found | {"acting": acting[-1] if acting else None, "people": status}


def documents(old: Store, new: Store, entry: Json) -> dict[str, Json | None]:
    """Every document that a batch writes, by its path in the database."""
    found: dict[str, Json | None] = {
        "room/main": new.main,
        "room/derived": new.derived,
        "room/marks": new.marks,
        f"log/{entry['rev']:06}": entry,
    }
    found |= {f"items/{ref}": item for ref, item in new.items.items() if old.items.get(ref) != item}
    found |= {f"yes/{new.people[key]['uid']}": doc for key, doc in new.yes.items() if old.yes.get(key) != doc}
    if len(found) > MAX_DOCUMENTS:
        raise Refused(f"this batch writes {len(found)} documents, and one write takes {MAX_DOCUMENTS}: split it")
    return found


def _size(data: Json | None) -> int:
    """The bytes of a document as the server counts them: without white space, and no character escaped."""
    return len(json.dumps(data, separators=(",", ":"), ensure_ascii=False).encode("utf-8", "surrogatepass"))


def write_files(out: Path, found: Mapping[str, Json | None], versions: dict[str, int], key: str) -> Path:
    """One file for each document, and the manifest of the write. No name in a file's path comes from the store."""
    if out.exists():
        raise Refused(f"{out} is there already: name a new folder")
    sizes = {path: _size(data) for path, data in found.items()}
    if big := [f"{path} takes {size // 1024} KiB" for path, size in sizes.items() if size > MAX_DOCUMENT_BYTES]:
        raise Refused(
            *big, f"The server takes {MAX_DOCUMENT_BYTES // 1024} KiB a document: write less in each of these"
        )
    if (size := sum(sizes.values())) > MAX_WRITE_BYTES:
        raise Refused(f"this batch takes {size // 1024} KiB, and one write {MAX_WRITE_BYTES // 1024}: split it")
    out.mkdir(parents=True)
    files = []
    for number, (path, data) in enumerate(found.items(), start=1):
        file = out / f"{number:02}.json"
        atomic_write(file, json.dumps(data, indent=1) + "\n")
        version = {"ifVersion": versions[path]} if path in versions else {}
        files.append({"op": "set", "path": path, "file_path": str(file)} | version)
    atomic_write(out / "manifest.json", json.dumps({"files": files, "idempotencyKey": key}, indent=1) + "\n")
    return out / "manifest.json"


# ---- what the commands print ----

CAN_START = "Steps that wait for no step or fact, each once its epic lacks nothing:"
SIDES = {"for": "under", "against": "against"}


def today() -> str:
    """The UTC date, which is the date of every write."""
    return datetime.now(UTC).date().isoformat()


def _turn(store: Store, ref: str, found: Json, on: str) -> str:
    """Whose turn it is; an open item that only the driver can move says so, for nobody else is waited for."""
    if found["waits_on"] != ["driver"] or found["state"] not in ("open", "proposed") or kind_of(ref) == "answer":
        return f"waits on {store.names(found['waits_on'])}" if found["waits_on"] else ""
    if not needed(store, ref):
        return ""
    drivers = drive_now(store, on)
    can = f"{' or '.join(map(store.name, drivers)) or 'the driver'}, who drives, can decide now"
    return "; ".join([f"everybody was heard: {can}", *spoke_before(store, ref, drivers)])


def line(store: Store, ref: str, found: Json, on: str) -> str:
    """One item with its state, whose turn it is and why."""
    look, unsaid = ", ".join(found["look"]), store.names(found["without"])
    decides = store.names(who for who in found["without"] if look and who in active_marks(store, ref))
    owner = f"owner {store.name(found['owner'])}" if found.get("owner") else "no owner yet"
    parts = [
        found["state"],
        owner if kind_of(ref) == "epic" else "",
        _turn(store, ref, found, on),
        look and f"look again because of {look}",
        decides and f"a new decision clears that for {decides}, the driver's own yes does not",
        unsaid and f"without a yes from {unsaid}",
        store.told(found["why"]),
    ]
    return f"{ref} {quoted(store.items[ref]['title'])}: {'; '.join(filter(None, parts))}"


def problems(store: Store) -> Iterator[str]:
    """What in the store does not follow from people's own words."""
    uids = [person["uid"] for person in store.people.values() if person["uid"]]
    if len(uids) > len({*uids}):
        yield "two people in room/main have one account: tell the page's owner"
    again = deepcopy(store)
    settle(again)
    said_so, stored = again.marks["agreed"], store.marks["agreed"]
    loose = sorted({ref for ref in {*said_so, *stored} if said_so.get(ref) != stored.get(ref)}, key=_order)
    if loose or again.main["goal_agreed"] != store.main["goal_agreed"]:
        yield f"{', '.join(loose) or 'the goal'}: `agreed` is not what people said, and the next batch repairs it"
    if store.derived != derive(store):
        yield "room/derived is not what the rules give, so the page may show a wrong state: the next batch repairs it"


def sizes(store: Store) -> Iterator[str]:
    """Facts without a source, and what is over the starting values for a room; nothing is refused for these."""
    for ref in store.refs("fact"):
        if store.items[ref].get("status") == "checked" and not store.items[ref].get("source"):
            yield f"{ref}: it is checked and has no source"
    if (aims := sum(state(store, ref) != "left out" for ref in store.refs("aim"))) > 5:
        yield f"the goal has {aims} aims, and two to five is the usual size"
    for ref in store.refs("epic"):
        if (steps := len(store.parts(ref))) > 7:
            yield f"{ref}: it has {steps} steps, and two to seven is the usual size"
    open_epics = [ref for ref in store.refs("epic") if state(store, ref) != "done"]
    for key, person in store.people.items():
        epics = [ref for ref in open_epics if owner_of(store, ref) == key]
        if len(epics) > 2:
            yield f"{quoted(person['name'])} owns {', '.join(epics)}, and one or two at a time is usual"


def show_gaps(store: Store, old: Store | None = None) -> list[str]:
    """The gaps, one to a line; beside an older store only the new ones, and how many it had already."""
    found, before = [*gaps(store), *sizes(store)], [*gaps(old), *sizes(old)] if old else []
    new = [gap for gap in found if gap not in before]
    lines = ["New gaps:" if old else "Gaps:", *(f"- {store.told(gap)}" for gap in new)] if new else []
    if stand := len(found) - len(new):
        lines.append(f"Older gaps that still stand: {stand}. `room check` lists them.")
    return lines or ["No gaps."]


def _who_is_who(store: Store) -> Iterator[str]:
    status = face(store)["people"]
    for key, person in store.people.items():
        moment = person["joined"] if person["left"] is None else person["left"]
        since_rev = f" since rev {moment}" if moment is not None else ""
        yield f"{key}: {status[key]}{since_rev}" + (f", last wrote on {person['on']}" if person["on"] else "")


def _yes_settles(store: Store, person: str, ref: str) -> bool:
    """Whether one yes of this person agrees an aim, or some answer of a question."""
    others, made = [key for key in needed(store, ref) if key != person], decision(store, ref)
    # Their own decision ends with their yes to another answer; that of somebody else stays in its way.
    parts = [part for part in asked_on(store, ref) if not made or made[0] == person or made[1] == part]
    return any(all(key in yeses(store, part) | covered(store, part) for key in others) for part in parts)


def _is_stuck(store: Store, ref: str) -> bool:
    """Whether nobody's word settles it: it waits for the goal, nobody is asked, or it has no answer."""
    waits = kind_of(ref) == "question" and bool(goal_holds_back(store, ref))
    return waits or not needed(store, ref) or not asked_on(store, ref)


def _no_from(store: Store, person: str, ref: str) -> list[str]:
    """Who else is here and says no to an aim, or to some answer of a question, as one phrase."""
    against = {key for part in asked_on(store, ref) for key in said(store, part, "no")} - {person}
    here = [key for key, one in store.people.items() if one["left"] is None and key in against]
    return [f"no from {store.names(here)}"] if here else []


def can_settle(store: Store, person: str, items: Json) -> list[str]:
    """What one yes or decision of somebody who drives settles now, on one line, with who gave no view on it."""
    found = []
    for ref in store.refs("aim", "question"):
        waits, open_still = items[ref]["waits_on"], items[ref]["state"] in ("proposed", "open")
        if open_still and waits in ([person], ["driver"]) and not _is_stuck(store, ref):
            here = [key for key, one in store.people.items() if one["left"] is None and key != person]
            silent = store.names(key for key in here if key not in heard(store, ref))
            notes = [] if _yes_settles(store, person, ref) else ["only a decision"]
            notes += _no_from(store, person, ref)
            notes += [f"no view from {silent}"] if silent else []
            notes += spoke_before(store, ref, [person])
            found.append(f"{ref} ({'; '.join(notes)})" if notes else ref)
    says = f"{store.name(person)}, who drives, can settle these now, each with one yes or decision: "
    return [says + ", ".join(found)] if found else []


def can_decide(store: Store, person: str, items: Json) -> list[str]:
    """What somebody who drives can decide without people who never joined, on one line, with their names."""
    found = []
    for ref in store.refs("aim", "question"):
        away = [key for key in items[ref]["waits_on"] if key != person]
        never = all(key != "driver" and store.people[key]["joined"] is None for key in away)
        if items[ref]["state"] not in ("proposed", "open") or not away or not never or _is_stuck(store, ref):
            continue
        if _is_dropped(store, ref):
            continue
        if kind_of(ref) == "question" and all(_facts_to_find(store, part) for part in store.parts(ref)):
            continue
        owner = owner_of(store, ref) if kind_of(ref) == "question" else None
        names = [store.name(key) + (", who looks after it" if key == owner else "") for key in away]
        notes = [f"without {', '.join(names)}", *_no_from(store, person, ref), *spoke_before(store, ref, [person])]
        found.append(f"{ref} ({'; '.join(notes)})")
    says = f"{store.name(person)}, who drives, can decide these now without people who never joined"
    return [f"{says}, if they have the link: {', '.join(found)}"] if found else []


def _is_dropped(store: Store, ref: str) -> bool:
    """Whether a question serves only aims that are left out."""
    serves = store.items[ref].get("serves", [])
    return bool(serves) and all(aim in store.refs("aim") and state(store, aim) == "left out" for aim in serves)


def _facts_to_find(store: Store, answer: str) -> list[str]:
    named = {*store.items[answer]["for"], *store.items[answer]["against"]}
    return [ref for ref in store.refs("fact") if ref in named and store.items[ref]["status"] == "to find"]


def _part(title: str, lines: Iterable[str]) -> list[str]:
    """A part of a report: its title and a line each, or nothing when it is empty."""
    return [title, *found] if (found := [*lines]) else []


def _can_start(store: Store) -> Iterator[str]:
    """For each epic that serves the goal and is not done: its free steps, and what the epic itself lacks."""
    alive = {aim for aim in store.refs("aim") if state(store, aim) != "left out"}
    for epic in store.refs("epic"):
        item, now, free = store.items[epic], state(store, epic), free_steps(store, epic)
        if item["status"] == "building":
            # The steps before the next one are free by the rule, and built; a fact can hold the next one through them.
            free = [step for step in free if step == next_of(store, epic)]
        if now == "done" or not alive & {*item["serves"]}:
            continue
        if item["status"] == "building" and not named_next(store, epic)[0]:
            yield f"- {_titles(store, [epic])}, {now}: it is under way and names no next step"
        if not free:
            if now == "ready":
                first = _by_order(store, epic)[0]
                waits = f"{first} comes first and waits for {_titles(store, holding(store, first))}"
                yield f"- {_titles(store, [epic])}, {now}: no step can start yet, {waits}"
            continue
        owner = _owner_lacks(store, epic) if owner_of(store, epic) else ["an owner"]
        if now == "building" and _word_on(store, item["owner"], epic) == "yes":
            # Work under way goes on when the epic reads differently since its owner's yes: only their no stops it.
            owner = []
        lacks = "; ".join(filter(None, [*_unsettled(store, epic), held_next(store, epic), *owner]))
        can = now in ("ready", "building") and not lacks
        says = "; ".join(_in_turn(store, epic, free)) if can else _titles(store, free)
        says += f". The epic lacks: {lacks}" if lacks else ""
        yield f"- {_titles(store, [epic])}, {now}: {store.told(says)}"


def _word_on(store: Store, person: str, ref: str) -> str | None:
    """The last yes or no of a person on an item, also on how it read before."""
    entry = store.yes[person]["said"].get(ref) if person in store.yes else None
    return entry["say"] if entry else None


def _in_turn(store: Store, epic: str, free: list[str]) -> Iterator[str]:
    """The free steps of an epic that can start, by where they stand from its next one."""
    step = store.items[epic]["next"]
    if step in free:
        yield f"{_titles(store, [step])} can start"
    after = [one for one in free if _place(store, one) > _place(store, step)]
    before = [one for one in free if _place(store, one) < _place(store, step)]
    for some, when in ((after, f"after {step} by order"), (before, f"before {step} by order")):
        if some:
            yield f"{_titles(store, some)} {when}"


def _awaited(item: Json) -> str:
    """What a fact still to find waits for; empty for any other item."""
    return item.get("waits_for", "") if item.get("status") == "to find" else ""


def _waits_for(store: Store) -> Iterator[str]:
    for ref in store.refs("fact"):
        if awaited := _awaited(store.items[ref]):
            yield f"- {_titles(store, [ref])}: {quoted(awaited)}"


def _needs_nobody(store: Store) -> Iterator[str]:
    """Work that an agent can do before anybody is asked."""
    for ref in store.refs("question"):
        if not store.parts(ref) and not _is_dropped(store, ref):
            yield f"- {_titles(store, [ref])}: no answer yet"
    answers = {ref: store.items[ref] for ref in store.refs("answer") if state(store, ref) == "proposed"}
    for ref in store.refs("fact"):
        item = store.items[ref]
        if item["status"] == "to find" and not _awaited(item):
            named = {word: [one for one in answers if ref in answers[one][key]] for key, word in SIDES.items()}
            under = " and ".join(f"{word} {', '.join(found)}" for word, found in named.items() if found)
            yield f"- {_titles(store, [ref])}: still to find{under and f', {under}'}"


def _of_one_step(store: Store) -> Iterator[str]:
    """Each pencilled epic with one step that no other epic needs, which may be too small to be an epic."""
    for ref in store.refs("epic"):
        steps = store.parts(ref)
        waits = state(store, ref) == "pencilled" and store.items[ref]["status"] == "none"
        if waits and len(steps) == 1 and not _joined_to_others(store, steps[0]):
            yield f"- {_titles(store, [ref])}"


def _joined_to_others(store: Store, step: str) -> bool:
    """Whether the step needs one of another epic, or one of another epic needs it."""
    others = [one for one in store.refs("step") if home(one) != home(step)]
    needs = store.items[step]["needs"]
    return any(one in needs or step in store.items[one]["needs"] for one in others)


def _room_line(store: Store, on: str) -> str:
    drivers = store.names(drive_now(store, on)) or "nobody"
    return f"{quoted(store.main['title'])}, rev {store.rev}. Drives now: {drivers}."


def _goal_line(store: Store) -> str:
    goal = store.main["goal_agreed"]
    agreed = "not agreed yet" if goal is None else f"first agreed at rev {goal}"
    return f"Goal: {quoted(store.main['goal'])}, {agreed}."


def _meta_epic(link: str | None) -> str:
    """What the room holds of its meta epic, in words."""
    return quoted(link) if link else "none yet" if link is None else "none, the driver declined one"


def check(store: Store, on: str) -> tuple[list[str], bool]:
    """The report on one read, and whether it has a problem."""
    items, found, goal = derive(store)["items"], list(problems(store)), store.main["goal_agreed"]
    # Without somebody's words the states cannot be as they were stored: that is no problem of its own.
    lost = store.ignored.keys() & {person["uid"] for person in store.people.values()}
    meta = _meta_epic(store.main.get("tracker"))
    if store.main.get("tracker") is None and goal is not None:
        meta += ", and the driver has not been offered one"
    notes, wrong = [*store.ignored.values(), *(found if lost else [])], [] if lost else found
    lines = [
        _room_line(store, on),
        _goal_line(store),
        f"Meta epic: {meta}.",
        *(["Problems:", *(f"- {problem}" for problem in wrong)] if wrong else []),
        *(["Notes:", *(f"- {note}" for note in notes)] if notes else []),
        *_who_is_who(store),
        *(line(store, ref, entry, on) for ref, entry in items.items()),
    ]
    for key in dict.fromkeys(key for entry in items.values() for key in entry["waits_on"]):
        waiting = [ref for ref, entry in items.items() if key in entry["waits_on"]]
        lines.append(f"Waits on {store.name(key)}: {', '.join(waiting)}")
    for person in drive_now(store, on):
        lines += can_settle(store, person, items) + can_decide(store, person, items)
    lines += show_gaps(store) + _part(CAN_START, _can_start(store))
    lines += _part("Still to find, and waits:", _waits_for(store))
    lines += _part("Epics of one step, each maybe a step of another epic:", _of_one_step(store))
    return [*lines, *_part("Work that needs nobody:", _needs_nobody(store))], bool(wrong)


def _room_changes(store: Store, was: Json) -> Iterator[str]:
    now = face(store)
    moved = {key: old for key, old in was.items() if key in now and old != now[key]}
    for key in ("title", "goal"):
        if key in moved:
            yield f"The {key}: was {quoted(moved[key])}, now {quoted(now[key])}"
    if "tracker" in moved:
        yield f"The meta epic: was {_meta_epic(moved['tracker'])}, now {_meta_epic(now['tracker'])}"
    if "driver" in moved:
        yield f"Who drives: was {store.name(moved['driver'] or 'driver')}, now {store.name(now['driver'] or 'driver')}"
    if "acting" in moved:
        turn = now["acting"]
        yield (
            f"{store.name(turn['who'])} acts for the driver until {turn['until']}"
            if turn
            else "Nobody acts for the driver now"
        )
    for key, status in now["people"].items() if "people" in moved else ():
        if moved["people"].get(key) != status:
            yield f"{key}: {status}"


def since(store: Store, person: str, on: str) -> list[str]:
    """What others changed since this person's last batch, old words beside new, and what waits on them.

    Somebody who has seen nothing yet, or is not in the room as `new`, gets the whole room instead.
    """
    if person != "new" and person not in store.people:
        raise Refused(f"{quoted(person)} is not in the room, so all of it is new to them: use `--for new`")
    if person == "new" or not store.people[person]["seen"]:
        return catch_up(store, None if person == "new" else person, on)
    if store.log is None:
        raise Refused("this read has no log: list `log` too, every page, and read again with --log")
    seen, items = store.people[person]["seen"], derive(store)["items"]
    entries = [entry for _, entry in sorted(store.log.items()) if entry["rev"] > seen and entry["who"] != person]
    lines = [f"Since rev {seen}, others sent {len(entries)} batches. The room is at rev {store.rev}."]
    first: dict[str, Json] = {}
    room_was: Json = {}
    for entry in entries:
        lines.append(f"rev {entry['rev']}, {entry['on']}, {store.name(entry['who'])}: {quoted(entry['did'])}")
        room_was = entry["room_was"] | room_was
        for ref in entry["changed"]:
            first[ref] = first.get(ref) or entry["was"].get(ref, {})
    lines += _room_changes(store, room_was)
    added = {ref for entry in entries for ref in entry["added"]}
    for ref in sorted(first.keys() & store.items.keys(), key=_order):
        item, was = store.items[ref], {} if ref in added else first[ref]
        now = "removed" if item.get("removed") else items[ref]["state"] if ref in items else item.get("status", "")
        now = ", ".join(filter(None, ["new" if ref in added else "", now]))
        lines.append(f"{ref} {quoted(item['title'])}{now and ': '}{now}")
        for key in fields_of(item["kind"]) if was else ():
            if was.get(key) != item.get(key):
                lines.append(f"  {key}: was {quoted(was.get(key))}, now {quoted(item.get(key))}")
        # Notes are only ever added, so those after the ones that were there are new.
        there = len(notes) if isinstance(notes := was.get("notes"), list) else 0
        fresh = item.get("notes", [])[there:] if was or ref in added else []
        if news := store.names(dict.fromkeys(note["who"] for note in fresh if note.get("by", note["who"]) != person)):
            lines.append(f"  notes: new from {news}")
    return lines + _waits_on_them(store, person, items, on)


def _waits_on_them(store: Store, person: str, items: Json, on: str) -> list[str]:
    drives_now = person in drive_now(store, on)
    keys = {person, "driver"} if drives_now else {person}
    mine = [line(store, ref, entry, on) for ref, entry in items.items() if keys & {*entry["waits_on"]}]
    lines = [f"Waits on {store.name(person)}:" if mine else f"Nothing waits on {store.name(person)}.", *mine]
    return lines + (can_settle(store, person, items) if drives_now else [])


def catch_up(store: Store, person: str | None, on: str) -> list[str]:
    """The whole room for somebody who has seen none of it, in the order in which it is understood.

    With a person of the room, also what was decided without them and what waits on them.
    """
    items = derive(store)["items"]

    def told(refs: Iterable[str], *fields: str) -> Iterator[str]:
        for ref in refs:
            item = store.items[ref]
            yield line(store, ref, items[ref], on) if ref in items else _plain_line(store, ref)
            yield from (f"  {key}: {quoted(item[key])}" for key in fields if item.get(key))
            if item["kind"] in ("aim", "answer") and items[ref]["state"] == "proposed":
                spoke = {"yes": yeses(store, ref), "no": said(store, ref, "no")}
                yield from (f"  {word} from {store.names(who)}" for word, who in spoke.items() if who)

    def asked(questions: str, answers: str) -> Iterator[str]:
        for ref in [one for one in store.refs("question") if items[one]["state"] == questions]:
            yield from told([ref], "text")
            yield from told([one for one in store.parts(ref) if items[one]["state"] == answers], "text", "cost")

    road = [one for ref in store.refs("epic") for one in [*told([ref], "result"), *_steps_told(store, ref)]]
    decided = told(_decided_without(store, person)) if person else ()
    aside = [ref for ref in store.refs("answer") if items[ref]["state"] == "set aside"]
    return [
        _room_line(store, on),
        *_who_is_who(store),
        *(_part(f"Decided without {store.name(person)}:", decided) if person else []),
        _goal_line(store),
        *_part("Aims:", told(store.refs("aim"), "text")),
        *_part("Ground rules:", told(store.refs("axiom"), "text")),
        *_part("Words:", told(store.refs("word"), "text")),
        *_part("Agreed:", asked("agreed", "agreed")),
        *_part("Open questions:", asked("open", "proposed")),
        *_part("The road:", road),
        *_part(CAN_START, _can_start(store)),
        *_part("Facts:", told(store.refs("fact"))),
        *_part("Set aside:", told(aside)),
        *_part("Later:", told(store.refs("later"), "text")),
        *(_waits_on_them(store, person, items, on) if person else []),
    ]


def _plain_line(store: Store, ref: str) -> str:
    """An item that no rule gives a state: its title, and its status when it has one."""
    item, awaited = store.items[ref], _awaited(store.items[ref])
    says = [item.get("status"), awaited and f"waits for {quoted(awaited)}"]
    return ": ".join(filter(None, [_titles(store, [ref]), "; ".join(filter(None, says))]))


def _steps_told(store: Store, epic: str) -> Iterator[str]:
    """Each step of an epic by its order, with what it waits for and the answers it rests on that are not agreed."""
    item, following = store.items[epic], named_next(store, epic)[0]

    def is_past(step: str) -> bool:
        before = following is not None and _place(store, step) < _place(store, following)
        return item["status"] == "building" and before

    for step in _by_order(store, epic):
        held = [] if item["status"] == "done" or is_past(step) else holding(store, step)
        if item["status"] == "building" and not is_past(step):
            # A step before the next one holds nothing itself, but a fact that it waits for still does.
            past = [need for need in store.items[step]["needs"] if need in store.refs("step") and is_past(need)]
            held += [fact for need in past for fact in waiting_for(store, need) if fact not in held]
        says = (
            ["the next one"]
            if step == item["next"] and item["status"] != "done"
            else ["before the next one"]
            if is_past(step)
            else []
        )
        says += [f"waits for {_titles(store, held)}"] if held else []
        loose = [
            ref for ref in store.items[step]["rests_on"] if ref in store.refs("answer") and not _is_agreed(store, ref)
        ]
        says += [f"rests on {', '.join(loose)}, not agreed"] if loose else []
        yield f"  {_titles(store, [step])}{': ' if says else ''}{'; '.join(says)}"


def _decided_without(store: Store, person: str) -> Iterator[str]:
    """The aims and answers that a decision settled or left out for this person, who has not agreed since."""
    for ref in store.refs("aim", "question"):
        if made := decision(store, ref):
            _, on, entry = made
            if state(store, on) != entry["to"]:
                continue
            left = [who for who in entry["for"] if who not in said(store, on, "no")]
            if person in (without(store, on) if entry["to"] == "agreed" else left):
                yield on


def ended(old: Store, new: Store, me: str) -> list[str]:
    """What this batch takes an agreement from or removes though it was settled or under way, a line each."""
    lines, here = [], new.refs("aim", "question", "epic")
    for ref in old.refs("aim", "question", "epic"):
        before, now = state(old, ref), state(new, ref) if ref in here else "removed"
        gone = f"{ref} {quoted(old.items[ref]['title'])} is removed: it was {before}"
        if now == "removed" and before in ("ready", *UNDER_WAY):
            lines.append(gone)
        if before != "agreed" or now == "agreed":
            continue
        was = next((part for part in old.parts(ref) if state(old, part) == "agreed"), ref)
        if now == "removed":
            lines.append(f"{gone}, with a yes from {old.names(yeses(old, was))}")
            continue
        moved = [part for part in new.parts(ref) if part != was and me in yeses(new, part) and me in yeses(old, was)]
        cause = f": the yes of {new.name(me)} moved from {was} to {moved[0]}" if moved else ""
        lines.append(f"{ref} is {now if now == 'left out' else now + ' again'}{cause}")
    return lines


def dropped(old: Store, new: Store, ref: str) -> list[str]:
    """Whose word this question no longer needs, though they are here and have not answered."""
    heard_from = heard(old, ref) | heard(new, ref)
    gone = [who for who in needed(old, ref) if who not in needed(new, ref) and who not in heard_from]
    return [who for who in gone if new.people[who]["left"] is None]


def changed_states(old: Store, new: Store, on: str) -> list[str]:
    """What a batch does to the states: each item whose state, turn or mark is not what it was."""
    before, after = derive(old)["items"], derive(new)["items"]
    lines = ["The goal is agreed."] if new.main["goal_agreed"] != old.main["goal_agreed"] else []
    for ref, was in before.items():
        if ref not in after:
            lines.append(f"{ref} {quoted(old.items[ref]['title'])}: removed (it was {was['state']})")
        elif kind_of(ref) == "question" and (silent := new.names(dropped(old, new, ref))):
            lines.append(f"No longer asked on {ref}: {silent}, who had not answered")
    for ref, entry in after.items():
        was = before.get(ref, {})
        if any(was.get(key) != entry[key] for key in ("state", "waits_on", "without", "look")):
            moved = f" (it was {was['state']})" if was and was["state"] != entry["state"] else ""
            lines.append(line(new, ref, entry, on) + moved)
    return lines or ["No state changed."]


def lost_sources(old: Store, new: Store) -> list[str]:
    """Each fact whose `source` this batch takes text out of, which may be the id of a build."""
    was = {ref: old.items[ref]["source"] for ref in new.refs("fact") if ref in old.items}
    lost = {ref: text for ref, text in was.items() if text not in new.items[ref]["source"]}
    return [f"{ref}: its source no longer says {quoted(text)}" for ref, text in lost.items()]


# ---- records, for a plan ----


def doubts(store: Store, ref: str) -> list[str]:
    """What in the room speaks against building on this answer."""
    item = store.items.get(ref)
    if item is None or item.get("removed"):
        return ["the room has no such item" if item is None else "it is removed"]
    now, looks = state(store, ref), looks_again(store, ref)
    found = [] if now == "agreed" else [f"its state is {now}, not agreed"]
    if looks:
        names = ", ".join("the driver" if key == "driver" else store.people[key]["name"] for key in looks)
        causes = ", ".join(causes_of(active_marks(store, ref)))
        found.append(f"it is marked look again because of {causes}, for {names}")
    return found


def records(store: Store, asked: list[str], since_rev: int | None = None, builds: Iterable[str] = ()) -> Json:
    """The items asked for and what they rest on, with people by their names, and the present driver with their id.

    `changed` says which of those asked for a plan written at `since_rev` has to read again, and `builds` which facts
    hold what those builds found.
    """
    wanted = dict.fromkeys(asked)
    waiting = list(asked)
    while waiting:
        ref = waiting.pop()
        item = store.items.get(ref, {})
        brings = [home(ref), *item.get("for", []), *item.get("against", []), *item.get("rests_on", [])]
        brings += [one for one in item.get("needs", []) if kind_of(one) == "fact"]
        if item and kind_of(ref) == "epic":
            brings += [*store.parts(ref), *item.get("serves", []), *named_next(store, ref)[1]]
        waiting += [one for one in brings if one not in wanted]
        wanted |= dict.fromkeys(brings)
    derived = derive(store)["items"]
    items = [_record(store, ref, derived.get(ref)) for ref in sorted(wanted, key=_order)]
    now = store.people.get(driver(store) or "")
    found: Json = {"checked_to": store.rev, "driver": now and {"name": now["name"], "id": now["uid"]}}
    if since_rev is not None:
        changed = {ref: "; ".join(why) for ref in asked if (why := _changed_after(store, ref, since_rev))}
        found["changed"] = changed or f"nothing: none of {', '.join(asked)} changed after rev {since_rev}"
    if ids := [*builds]:
        found["builds"] = {one: _facts_of(store, one) or "not in the room" for one in ids}
    if any(ref in store.refs("epic") for ref in asked):
        found["ground_rules"] = [_record(store, ref, None) for ref in store.refs("axiom")]
    return found | {"items": items}


def _changed_after(store: Store, ref: str, rev: int) -> list[str]:
    """Why a plan that was written from the item as it was at this rev has to read it again, a phrase each."""
    item = store.items.get(ref)
    if item is None:
        return ["the room has no such item"]
    if item.get("removed"):
        return [f"it was removed at rev {item['at']}"] if item["at"] > rev else []
    found = [f"its words changed at rev {item['words']}"] if item["words"] > rev else []
    if item["kind"] == "answer" and (words := store.items[home(ref)]["words"]) > rev:
        found.append(f"the words of its question {home(ref)} changed at rev {words}")
    if item["kind"] == "step" and item["at"] > max(rev, item["words"]):
        found.append(f"it changed at rev {item['at']}")
    if item["kind"] == "answer" and state(store, ref) == "set aside":
        won = _winner(store, ref)
        if (at := store.marks["agreed"][won]) > rev:
            found.append(f"it was set aside at rev {at}: {won} is agreed instead")
    # A fact that joins or leaves an answer does not change itself: the answer's mark has the rev of that.
    named, look = [one for key in ("for", "against", "needs") for one in item.get(key, [])], store.marks["look"]
    for one in dict.fromkeys([*named, *look.get(ref, {})]):
        fact, marked = store.items.get(one, {}), look.get(ref, {}).get(one, 0)
        at = max(marked, fact.get("at", 0)) if one in named else marked
        if fact.get("status") != "checked" or at <= rev:
            continue
        if one in named:
            what = "was removed" if fact.get("removed") else "is new or changed"
            found.append(f"{one}, a checked fact that it names, {what} at rev {at}")
        else:
            found.append(f"it was marked at rev {at} because of {one}, a checked fact that it does not name now")
    return found


def _winner(store: Store, ref: str) -> str:
    """The agreed answer that set this one aside."""
    return next(one for one in store.parts(home(ref)) if _is_agreed(store, one))


def _facts_of(store: Store, build: str) -> list[Json]:
    """The facts whose `source` holds the id of this build as a whole: `PROJ-7` is not in `PROJ-70` or `PROJ-7/Q3b`."""
    whole = re.compile(rf"(?<![\w/#-]){re.escape(build)}(?![\w/#-]|\.\w)")
    answers = {ref: store.items[ref] for ref in store.refs("answer")}
    return [
        {
            "ref": ref,
            "title": store.items[ref]["title"],
            "state": store.items[ref]["status"],
            "named_by": [answer for answer, one in answers.items() if ref in (*one["for"], *one["against"])],
        }
        for ref in store.refs("fact")
        if whole.search(store.items[ref]["source"])
    ]


def _changed_under(store: Store, ref: str, marked: Collection[str]) -> Json | str:
    """What changed behind each mark of an answer, from what the first of these people to look saw until now."""
    if store.log is None:
        return "not known: this read has no log. List `log` too, every page, and read again with --log"
    saw = [yeses(store, ref), covered(store, ref)]
    seen = min(max(one.get(person, -1) for one in saw) for person in marked)
    later = [entry for _, entry in sorted(store.log.items()) if entry["rev"] > seen]
    added = {one for entry in later for one in entry["added"]}

    def shown(cause: str, items: Mapping[str, Json]) -> Json:
        item, answer = items.get(cause, {}), items[ref]
        fields = {key: item.get(key) or None for key in (*fields_of(kind_of(cause) or "word"), "removed")}
        lists = {key: answer[key] for key in ("for", "against") if isinstance(answer.get(key), list)}
        where = next((key for key, refs in lists.items() if cause in refs), "neither list")
        return _with_names(store, fields) | {f"{ref} names it in": where}

    then = store.items | {one: item for entry in reversed(later) for one, item in entry["was"].items()}
    found: Json = {}
    for cause in causes_of(active_marks(store, ref)):
        old, new = shown(cause, then), shown(cause, store.items)
        moved = [key for key in new if old[key] != new[key]]
        if cause in added:
            found[cause] = {"was": "not in the room", "now": {key: one for key, one in new.items() if one}}
        elif moved:
            found[cause] = {"was": {key: old[key] for key in moved}, "now": {key: new[key] for key in moved}}
        else:
            found[cause] = f"it reads as it did at rev {seen}, which they saw"
    return found


def words_on(store: Store, ref: str) -> list[Json]:
    """Every word of a person on the item, oldest first; those they replaced are from the log, when the read has it."""
    made, found = newest_decision(store, ref), []

    def add(who: str, word: str, entry: Json, stands: bool) -> None:
        told = {"name": store.people[who]["name"], "said": word, "words": entry["words"], "date": entry["on"]}
        found.append((entry["rev"], told | {"rev": entry["seen"], "counts": stands}))

    for entry in (store.log or {}).values():
        for old in entry["said_was"].get(ref, []):
            add(entry["who"], str(old.get("say") or old.get("to")), old, False)
    for who, doc in store.yes.items():
        if entry := doc["said"].get(ref):
            add(who, entry["say"], entry, counts(store, ref, entry))
        if entry := doc["decided"].get(ref):
            add(who, entry["to"], entry, made is not None and made[2] is entry)
        for entry in [one for one in doc["kept"] if one["ref"] == ref]:
            add(who, "kept", entry, drives(store, who, entry["rev"], entry["on"]) and counts(store, ref, entry))
    return [told for _, told in sorted(found, key=lambda one: one[0])]


def _names(store: Store) -> dict[str, str]:
    return {key: person["name"] for key, person in store.people.items()} | {"driver": "the driver"}


def _with_names(store: Store, fields: Json) -> Json:
    """The fields of an item, with names in place of the keys of people."""

    def name(one: Any) -> Any:
        return names.get(one, one) if isinstance(one, str) else one

    names, told = _names(store), {}
    for key in ("owner", "by", "affects", "waits_on", "without"):
        if value := fields.get(key):
            told[key] = [*map(name, value)] if isinstance(value, list) else name(value)
    return fields | told


def _record(store: Store, ref: str, found: Json | None) -> Json:
    item = store.items.get(ref)
    if item is None:
        return {"ref": ref, "kind": kind_of(ref), "doubts": doubts(store, ref)}
    names = _names(store)
    own = {"kind", *MAY_BE_ABSENT, *fields_of(item["kind"])}
    record: Json = {"ref": ref} | {key: value for key, value in item.items() if key in own}
    record["state"] = "removed" if item.get("removed") else item.get("status")
    if found:
        record |= {key: value for key, value in found.items() if key not in ("yes", "no", "decided", "decided_by")}
        record["why"] = store.told(found["why"], names.__getitem__)
        record["said"] = words_on(store, ref)
    if "owner" in item:
        record["owner"] = owner_of(store, ref)
    if item["kind"] == "epic":
        record["next"] = next_of(store, ref)
    if record["state"] == "set aside":
        record["why"] = f"{_winner(store, ref)} is agreed instead"
    if item["kind"] == "question":
        record["answers"] = {answer: state(store, answer) for answer in store.parts(ref)}
    record = _with_names(store, record)
    if record.get("notes"):
        record["notes"] = [
            note | {key: names[note[key]] for key in ("who", "by") if key in note} for note in record["notes"]
        ]
    if item["kind"] == "step" and (steps := _steps_to_wait_for(store, ref)):
        record["needs_from_epics_not_done"] = [
            {"ref": one, "title": store.items[one]["title"], "epic": home(one), "epic_state": state(store, home(one))}
            for one in steps
        ]
    if item["kind"] == "answer":
        record["doubts"] = doubts(store, ref)
        if found and (marked := active_marks(store, ref)):
            record["changed_under"] = _changed_under(store, ref, marked)
    return record


def settled(store: Store, epic: str, link: str, day: str) -> str:
    """The answers an epic rests on, as markdown that can be read without the room; nobody is quoted.

    The epic's state and next step stand above the line `---`, so the part below stays the same when only they move.
    """
    store = _unmarked(store)
    item, owner, (step, held) = store.items[epic], owner_of(store, epic), named_next(store, epic)
    steps = [f"- {ref} {store.items[ref]['title']}" for ref in store.parts(epic)]
    parts = [
        f"# Settled answers for {epic}",
        f"Room: {plain_line(link)}",
        f"Saved: {day}",
        f"Checked to: rev {store.rev}",
        f"Epic state: {state(store, epic)}",
        f"Next step: {step or 'missing'}{f', which waits on {", ".join(held)}' if held else ''}",
        "---",
        f"## {epic} {item['title']}",
        f"Owner: {store.people[owner]['name'] if owner else 'missing'}",
        f"Result: {item.get('result') or 'missing'}",
        "\n".join(["Steps:", "", *steps]) if steps else "Steps: none",
        f"Goal: {store.main['goal']}",
        "The rev beside a name is the room that this person was shown. Their own words are in the room.",
    ]
    for ref in rests_on(store, epic):
        parts += _titled(store, "##", home(ref)) + _settled_answer(store, ref)
    return "\n\n".join(part for part in parts if part) + "\n"


def _unmarked(store: Store) -> Store:
    """The store with every text on one line, and an item's own text as a quote, in which each line has its mark."""
    plain = deepcopy(store)
    for data in (*plain.items.values(), *plain.people.values(), plain.main):
        data |= {key: plain_line(value) for key, value in data.items() if isinstance(value, str) and key != "text"}
        if text := data.get("text"):
            data["text"] = (
                "\n".join(f"> {plain_line(line)}".rstrip() for line in text.splitlines()) if text.strip() else ""
            )
    return plain


def _settled_answer(store: Store, ref: str) -> list[str]:
    item = store.items.get(ref)
    doubt = [f"Doubt: {one}" for one in doubts(store, ref)]
    if item is None or item.get("removed"):
        return [f"### {ref}", *doubt]
    cost = f"The cost: {item['cost']}" if item.get("cost") else ""
    parts = [f"### {ref} {item['title']}", item["text"], cost, f"State: {state(store, ref)}", *doubt]
    for key in ("for", "against"):
        for named in item.get(key, []):
            parts += _titled(store, f"#### {key.capitalize()}:", named)

    def when(who: str, entry: Json) -> str:
        return f"{store.people[who]['name']}, {entry['on']}, rev {entry['seen']}"

    if yes := said(store, ref, "yes"):
        parts += ["#### Yes", "\n".join(f"- {when(who, entry)}" for who, entry in yes.items())]
    if made := agrees(store, ref):
        names = [store.people[key]["name"] for key in without(store, ref)]
        lines = [f"- Without {name}, decided by {when(*made)}" for name in names]
        parts += ["#### Decided", "\n".join(lines or [f"- Decided by {when(*made)}"])]
    return parts


def _titled(store: Store, mark: str, ref: str) -> list[str]:
    item = store.items.get(ref)
    if item is None or item.get("removed"):
        return [f"{mark} {ref}", f"Not given: {'it is removed' if item else 'the room has no such item'}"]
    status = f"State: {item['status']}" if item.get("status") in ("to find", "contested") else ""
    source = f"Source: {item['source']}" if item.get("source") else ""
    return [f"{mark} {ref} {item['title']}", item["text"], status, source]


# ---- the commands ----


def _new(args: argparse.Namespace) -> int:
    if args.whoami:
        return _first(args)
    if args.out.exists():
        raise Refused(f"{args.out} is there already: name a new folder")
    files = joined(PAGE)
    (args.out / "page").mkdir(parents=True)
    for name, text in files.items():
        atomic_write(args.out / "page" / name, text)
    atomic_write(args.out / "declaration.json", json.dumps(DECLARATION, indent=1) + "\n")
    print(f"page: {args.out / 'page'}: publish its {len(files)} files")
    print(f"declaration: {args.out / 'declaration.json'}: declare it next, whole")
    print("Then, for a new room only, save the reply that gives the person's id, and make the first store:")
    print("room new <another folder> --title TITLE --name NAME --whoami <that file>")
    return 0


def _first(args: argparse.Namespace) -> int:
    name = _plain_name(args.name)
    if not _is_line(args.title, 200):
        raise Refused("--title is one line of at most 200 characters")
    if fault := _name_fault(name):
        raise Refused(f"--name: {fault}")
    person = {"name": name, "uid": _whoami(args.whoami), "joined": 0, "left": None, "seen": 0}
    person |= {"on": today(), "spoke": None}
    main: Json = {"form": FORM, "rev": 0, "title": args.title, "goal": "", "goal_agreed": None}
    main |= {"last": {"items": 0, "sum": 0}, "counts": {"items": 0, "log": 0}, "people": {"P1": person}}
    main["drove"] = [{"who": "P1", "from": 0, "to": None, "until": None}]
    store = Store(main)
    found = {"room/main": main, "room/derived": derive(store), "room/marks": store.marks}
    manifest = write_files(args.out, found, {}, uuid.uuid4().hex)
    print(f"manifest: {manifest}: {len(found)} documents, one write. {quoted(name)} is P1 and drives")
    return 0


def _read(args: argparse.Namespace) -> int:
    if not READ.fullmatch(args.out.name):
        raise Refused(
            f"{quoted(args.out.name)} is no name for a read, which `shown` has to give: call it r1, r2 and on"
        )
    if args.out.exists():
        raise Refused(f"{args.out} is there already, and `shown` may name it: give this read the next number")
    files = {name: getattr(args, name) for name in COLLECTIONS}
    texts = {name: None if paths is None else "\n".join(map(read_text, paths)) for name, paths in files.items()}
    store = parse(texts, args.missing)
    args.out.mkdir(parents=True)
    if args.missing:
        atomic_write(args.out / "missing.txt", "\n".join(args.missing) + "\n")
    # `room.txt` is written last: a folder that has it is a whole read.
    for name in reversed(COLLECTIONS):
        if (text := texts[name]) is not None:
            atomic_write(args.out / f"{name}.txt", text)
    no_log = " It has no log, which `room since` needs for who was here before." if store.log is None else ""
    print(f"{args.out} is whole: rev {store.rev}, {len(store.items)} items, {len(store.people)} people.{no_log}")
    print("".join(f"Note: {note}\n" for note in store.ignored.values()), end="")
    return 0


def _check(args: argparse.Namespace) -> int:
    lines, wrong = check(load(args.read), today())
    print("\n".join(lines))
    return 1 if wrong else 0


def _since(args: argparse.Namespace) -> int:
    print("\n".join(since(load(args.read), args.person, today())))
    return 0


def _batch(args: argparse.Namespace) -> int:
    old = load(args.read)
    changes = read_json(read_text(args.changes), str(args.changes))
    if not isinstance(changes, dict):
        raise Refused(f"{args.changes} holds no JSON object")
    new, entry = Batch(old, changes, _whoami(args.whoami), args.read.parent, today()).run()
    found = documents(old, new, entry)
    manifest = write_files(args.out, found, old.versions, entry["id"])
    print("".join(f"{one}\n" for one in ended(old, new, entry["who"])), end="")
    print(f"manifest: {manifest}: {len(found)} documents, one write. Nothing is in the room until it lands")
    print(f"rev {entry['rev']} by {new.name(entry['who'])}: {', '.join(entry['changed']) or 'no item changed'}")
    invited = [key for key in new.people if key not in old.people]
    print("".join(f"{new.name(key)} is {key} from now on\n" for key in invited), end="")
    print("".join(f"{one}\n" for one in lost_sources(old, new)), end="")
    print("\n".join([*changed_states(old, new, today()), *show_gaps(new, old)]))
    return 0


def _records(args: argparse.Namespace) -> int:
    store, asked = load(args.read), list(dict.fromkeys(args.refs))
    if args.since is not None and args.since > store.rev:
        raise Refused(f"--since {args.since} is newer than this read, which is of rev {store.rev}: read the room again")
    if args.save:
        epic = store.items.get(asked[0], {})
        if not epic or epic.get("removed") or not rests_on(store, asked[0]):
            raise Refused(f"{asked[0]} is no epic of this room that rests on an answer, so there is nothing to save")
        args.save.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(args.save, settled(store, asked[0], args.link, today()))
    print(quoted(records(store, asked, args.since, args.builds)))
    return 0


def _whoami(path: Path) -> str:
    text = read_text(path)
    reply = read_json(text[text.find("{") : text.rfind("}") + 1], str(path))
    uid = reply.get("id") if isinstance(reply, dict) else None
    if not isinstance(uid, str) or not UID.fits(uid, {}):
        raise Refused(f"{path} does not give the person's id: save the server's who-am-I reply there, whole")
    return uid


def _reference(text: str) -> str:
    if kind_of(text) is None:
        raise argparse.ArgumentTypeError(f"not a reference: {quoted(text)}")
    return text


def _build(text: str) -> str:
    if not text.strip():
        raise argparse.ArgumentTypeError("an id of a build is not empty")
    return text.strip()


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m sy_tools.room")
    commands = parser.add_subparsers(required=True)

    def command(name: str, run: Callable[[argparse.Namespace], int], about: str) -> argparse.ArgumentParser:
        made = commands.add_parser(name, help=about)
        made.set_defaults(run=run)
        if name not in ("new", "read"):
            made.add_argument("read", type=given_path, help="the folder of a read")
        return made

    new = command("new", _new, "make the page's files, or with --whoami an empty first store")
    new.add_argument("out", type=given_path)
    new.add_argument("--title")
    new.add_argument("--name", help="the person who opens the room, and drives it")
    new.add_argument("--whoami", type=given_path, metavar="FILE")
    read = command("read", _read, "copy one read into a new folder, once it is whole")
    read.add_argument("--out", type=given_path, required=True, metavar="WORK/rN")
    read.add_argument("--room", type=given_path, nargs="+", required=True, metavar="FILE")
    read.add_argument("--items", type=given_path, nargs="*", default=[], metavar="FILE")
    read.add_argument("--yes", type=given_path, nargs="*", default=[], metavar="FILE")
    read.add_argument("--log", type=given_path, nargs="*", metavar="FILE")
    read.add_argument("--missing", nargs="*", default=[], metavar="P2", help="whose words the room has lost")
    command("check", _check, "states, turns, problems and gaps")
    news = command("since", _since, "what changed since a person's last batch")
    news.add_argument("--for", dest="person", required=True, metavar="P2", help="a person's key, or `new`")
    batch = command("batch", _batch, "make the documents of one write")
    batch.add_argument("changes", type=given_path)
    batch.add_argument("--whoami", type=given_path, required=True, metavar="FILE")
    batch.add_argument("--out", type=given_path, required=True)
    items = command("records", _records, "print items for a plan, and save an epic's answers")
    items.add_argument("refs", nargs="+", type=_reference, metavar="REF")
    items.add_argument("--since", type=int, metavar="N", help="the rev that a plan was written from")
    items.add_argument("--builds", type=_build, nargs="+", default=[], metavar="ID", help="which facts hold this id")
    items.add_argument("--save", type=given_path, metavar="FILE")
    items.add_argument("--link", metavar="URL")
    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI entry point; see the module docstring for the commands and exit codes."""
    parser = _parser()
    args = parser.parse_args(argv)
    if args.run is _new and len({bool(args.title), bool(args.name), bool(args.whoami)}) > 1:
        parser.error("--title, --name and --whoami go together: they make the first store")
    one_epic = args.run is _records and [kind_of(ref) for ref in args.refs] == ["epic"]
    if args.run is _records and (args.save or args.link) and not (args.save and args.link and one_epic):
        parser.error("--save and --link go together, with one epic")
    try:
        try:
            return args.run(args)
        except RecursionError:
            where = "something in the room, or in the changes file, is nested too deep to read"
            raise Refused(f"{where}. In the room: {BY_HAND}") from None
    except Refused as error:
        print("\n".join(["Refused, and nothing was written:", *(f"- {one}" for one in error.lines)]), file=sys.stderr)
        return 1
    except (OSError, UnicodeError) as error:
        print(f"a file cannot be read or written: {error}. Check the path, or save the file again", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

"""One table for the rule of a free step, which `room.free_steps` and the room's page each work out for themselves.

`CASES` holds (name, items, expected). `items` are the documents of the collection `items`, each with its id in `ref`.
`expected` maps an epic to its free steps by `order`, then by letter; an epic that it leaves out is not asked about.

A step is free when every fact that it needs is checked, every step of another epic that it needs is of an epic that is
done, and every step of its own epic that it needs stands before `next` in an epic that is building. What a step needs
and is removed, or not in the room, holds nothing. The rule knows no state beyond that: a step that is built already
is free too, so who shows steps to start leaves out those before `next` of an epic that is building.
"""

from __future__ import annotations

from typing import Any

Json = dict[str, Any]


def _epic(ref: str, status: str = "none", next_step: str | None = None) -> Json:
    return {"ref": ref, "kind": "epic", "title": f"Outcome {ref}", "status": status, "next": next_step}


def _step(ref: str, order: int | None, *needs: str, **more: Any) -> Json:
    return {"ref": ref, "kind": "step", "title": f"Work {ref}", "order": order, "needs": [*needs], **more}


def _fact(ref: str, status: str, **more: Any) -> Json:
    return {"ref": ref, "kind": "fact", "title": f"Finding {ref}", "status": status, **more}


CASES: list[tuple[str, list[Json], dict[str, list[str]]]] = [
    (
        "steps that need nothing are all free, by order and not by letter",
        [_epic("E1", next_step="E1b"), _step("E1a", 3), _step("E1b", 1), _step("E1c", 2)],
        {"E1": ["E1b", "E1c", "E1a"]},
    ),
    (
        "steps of one order, or of none, stand by letter",
        [_epic("E1"), _step("E1c", 1), _step("E1b", 1), _step("E1d", None), _step("E1a", 2)],
        {"E1": ["E1d", "E1b", "E1c", "E1a"]},
    ),
    ("an epic without a step has no free one", [_epic("E1")], {"E1": []}),
    (
        "a fact to find holds a step, also beside one that is checked",
        [
            _epic("E1"),
            _step("E1a", 1, "F1"),
            _step("E1b", 2, "F2"),
            _step("E1c", 3, "F1", "F2"),
            _fact("F1", "checked"),
            _fact("F2", "to find"),
        ],
        {"E1": ["E1a"]},
    ),
    (
        "a step of another epic holds until that whole epic is done",
        [
            _epic("E1", "done", "E1a"),
            _step("E1a", 1),
            _epic("E2", "building", "E2b"),
            _step("E2a", 1),
            _step("E2b", 2),
            _epic("E3"),
            _step("E3a", 1, "E1a"),
            _step("E3b", 2, "E2a"),
            _step("E3c", 3, "E1a", "E2b"),
        ],
        {"E2": ["E2a", "E2b"], "E3": ["E3a"]},
    ),
    (
        "in an epic under way, a step before the next one holds nothing, and the next one and later ones do",
        [
            _epic("E1", "building", "E1b"),
            _step("E1a", 1),
            _step("E1b", 2, "E1a"),
            _step("E1c", 3, "E1a"),
            _step("E1d", 4, "E1b"),
            _step("E1e", 5, "E1a", "E1d"),
        ],
        {"E1": ["E1a", "E1b", "E1c"]},
    ),
    (
        "before the next one is by order, and by letter when the order is the same",
        [
            _epic("E1", "building", "E1a"),
            _step("E1a", 2, "E1c"),
            _step("E1b", 2),
            _step("E1c", 1),
            _step("E1d", 3, "E1b"),
            _epic("E2", "building", "E2b"),
            _step("E2a", 1),
            _step("E2b", 1, "E2a"),
        ],
        {"E1": ["E1c", "E1a", "E1b"], "E2": ["E2a", "E2b"]},
    ),
    (
        "in an epic that is not under way, every step of its own holds",
        [_epic("E1", next_step="E1b"), _step("E1a", 1), _step("E1b", 2, "E1a"), _step("E1c", 3)],
        {"E1": ["E1a", "E1c"]},
    ),
    (
        "an epic under way that names no next step, or one that is removed, is past none of its steps",
        [
            _epic("E1", "building"),
            _step("E1a", 1),
            _step("E1b", 2, "E1a"),
            _epic("E2", "building", "E2b"),
            _step("E2a", 1),
            _step("E2b", 2, removed=True),
            _step("E2c", 3, "E2a"),
        ],
        {"E1": ["E1a"], "E2": ["E2a"]},
    ),
    (
        "a step that is removed is not free, and what is removed or not in the room holds nothing",
        [
            _epic("E1"),
            _step("E1a", 1, removed=True),
            _step("E1b", 2, "E1a"),
            _step("E1c", 3, "F1"),
            _step("E1d", 4, "F9"),
            _fact("F1", "to find", removed=True),
        ],
        {"E1": ["E1b", "E1c", "E1d"]},
    ),
]

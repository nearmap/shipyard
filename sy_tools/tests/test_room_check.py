"""The room check: one clean invented room, one planted fault a test, and the whole output written out by hand."""

from __future__ import annotations

from datetime import UTC, datetime
import json
from pathlib import Path
import time
from typing import Any
import unicodedata

import pytest

from sy_tools import room_check

FIXTURES = Path(__file__).parent / "fixtures" / "room"
ROOM = (FIXTURES / "room.md").read_text(encoding="utf-8")
ROWS = (FIXTURES / "map-rows.txt").read_text(encoding="utf-8")
ANSWERS = (FIXTURES / "answers.md").read_text(encoding="utf-8")
SAVED = (FIXTURES / "answers-E1.md").read_text(encoding="utf-8")
FORM = Path(__file__).resolve().parents[2] / "skills" / "colab" / "references"
CLEAN = "0 errors, 0 warnings\n"


@pytest.fixture
def run(tmp_path, capsys):
    """Run the command on a room and its rows; the exit code and what it printed."""

    def run_check(room: str = ROOM, rows: str = ROWS) -> tuple[int, str]:
        room_file, rows_file = tmp_path / "room.md", tmp_path / "rows.txt"
        room_file.write_bytes(room.encode())
        rows_file.write_bytes(rows.encode())
        code = room_check.main([str(room_file), "--rows", str(rows_file)])
        printed = capsys.readouterr()
        assert printed.err == ""
        return code, printed.out

    return run_check


def change(text: str, *edits: tuple[str, str]) -> str:
    for old, new in edits:
        assert text.count(old) == 1, f"{old!r} must be in the text once"
        text = text.replace(old, new)
    return text


def test_the_clean_room_has_every_form_the_export_gives_and_no_problem(run):
    assert run() == (0, CLEAN)


def test_the_example_in_the_form_and_the_rows_in_the_map_s_code_pass(run):
    example = (FORM / "item-form.md").read_text(encoding="utf-8").split("```markdown\n", 1)[1].split("\n```", 1)[0]
    rows = (FORM / "map-code.md").read_text(encoding="utf-8")
    assert "### Q1a One shared calendar" in example
    assert '"id": "Q1a"' in rows
    assert run(example, rows) == (0, CLEAN)


@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("### Q2 Who", "###\u00a0Q2\u00a0Who", id="no-break spaces"),
        pytest.param("- State: open", "- state: Open", id="letter case"),
        pytest.param("- Affects: none", "- Affects: None", id="none with a capital"),
        pytest.param("- State: open\n- Owner: Ben", "- Owner: Ben\n\n- State: open", id="order and a blank line"),
        pytest.param("- Owner: Ana\n- Affects: @Ben", "- Owner: ANA\n- Affects: ben, Ana", id="names in any case"),
        pytest.param("## Later\n", "## Later\n\n#### E2E tests\n", id="a level 4 heading is free text"),
        pytest.param("## Later\n", "## Later\n\n#A5 is a paper size.\n", id="a hash that starts no heading"),
        pytest.param("# Book a", "# Q1 2027: book a", id="a title that starts like a quarter"),
        pytest.param("### F3 Removed", "### F3 removed.", id="a removed item written another way"),
        pytest.param("  - Ben counted", "  - F1\n    Ben counted", id="a note under a reference the field has"),
        pytest.param("  - Ben counted", "  - none\n  -\n  - see F2\n  - Ben counted", id="notes that name nothing new"),
        pytest.param("Four branches keep", "- ```\n\nFour branches keep", id="a fence mark alone on a bullet"),
        pytest.param(
            "```text\n### F9 Not an item\n", "````\n```\n### F9 No\n````\n\n```\n", id="a shorter fence closes nothing"
        ),
        pytest.param("```text\n", "```text\n~~~\n", id="another mark closes nothing"),
        pytest.param("```text\n", "```text\n```text\n", id="an opening mark closes nothing"),
        pytest.param("booking\n\n- State: open", "booking\n\n- Why: ask\n\nSo:\n\n- State: open", id="a list before"),
        pytest.param("week\n\n- State", "week\n\n- Waits on: us\n\nSo:\n\n- State", id="a list before a fact"),
        pytest.param("same diary.\n\n-", "same diary.\n\n- Waits on: us\n\nSo:\n\n-", id="a list before an answer"),
        pytest.param("- State: ready", "- Waits on: us\n\nSo:\n\n- State: ready", id="a list before an epic"),
        pytest.param("- Size: any", "- State: any", id="a word has no fields"),
        pytest.param("### F3 Removed", "### F3 Removed\n\n- State: gone", id="a removed item has no fields"),
        pytest.param("- Against: none\n", "- Against: none\n\nYes: maybe\n", id="prose that starts like a Yes"),
        pytest.param("- Against: none\n", "- Against: none\n- Look again: none\n", id="a mark that names nothing"),
        pytest.param("booking\n\n- State: open", "booking\n\n#### Why\n\n- State: open", id="fields under level 4"),
        pytest.param("  This rules out", "  ### Background\n\n  This rules out", id="a heading in a toggle"),
        pytest.param(
            "## What we know\n", '## What we know\n\nYes: Ben, 14 March, rev 50: "fine"\n', id="a group ends the item"
        ),
        pytest.param("[Q1a](#p4.14)", "[Q1a](https://docs.example/a,b#p4.14)", id="a comma in a link"),
        pytest.param("- Affects: @Ben", "- Affects: none", id="a yes that nobody needed"),
        pytest.param("### Q2 Who", "### Q1c Removed\n\n### Q2 Who", id="a removed answer of an agreed question"),
    ],
)
def test_the_same_room_written_another_way_passes(run, old, new):
    assert run(change(ROOM, (old, new))) == (0, CLEAN)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            "### W1 Branch",
            "### L1 Branch",
            """\
L1: error: this reference is on more than one heading
1 error, 0 warnings
""",
            id="a reference used twice",
        ),
        pytest.param(
            "### L1 Bookings by phone",
            "### F3 Bookings by phone",
            """\
F3: error: this reference is on more than one heading
1 error, 0 warnings
""",
            id="a removed reference used again",
        ),
        pytest.param(
            "### W1 Branch\n",
            "### F1 Branch\n\n- State: to find\n\n### Q1b Another\n\n- State: agreed\n- For: F2\n- Against: none\n",
            """\
F1: error: this reference is on more than one heading
Q1b: error: this reference is on more than one heading
2 errors, 0 warnings
""",
            id="references used twice are not compared or judged by state",
        ),
        pytest.param(
            "- Against: none",
            "- Against: F9",
            """\
Q2a: error: the map has no link from F9 as "against"
Q2a: error: Against names F9, which no heading has
add: {"from": "F9", "to": "Q2a", "how": "against"}
2 errors, 0 warnings
""",
            id="a link to a missing item",
        ),
        pytest.param(
            "[E1a](#p4.15)",
            "E1c",
            """\
E1: error: Next step names E1c, which no heading has
1 error, 0 warnings
""",
            id="a missing next step",
        ),
        pytest.param(
            "[E1a](#p4.15)",
            "Q2a",
            """\
E1: error: Next step names Q2a, which it does not take
1 error, 0 warnings
""",
            id="a next step that is not a step",
        ),
        pytest.param(
            "### L1 Bookings by phone",
            "### E3a Bookings by phone",
            """\
E3a: error: its epic E3 has no heading
1 error, 0 warnings
""",
            id="a step with no epic",
        ),
        pytest.param(
            "### F3 Removed",
            "### Q5a Removed",
            """\
Q5a: error: its question Q5 has no heading
1 error, 0 warnings
""",
            id="an answer with no question",
        ),
        pytest.param(
            "- State: to find",
            "- State: to find\n- Sauce: a guess",
            """\
F2: error: a line in the fields that cannot be read: "Sauce: a guess"
1 error, 0 warnings
""",
            id="a label no kind has",
        ),
        pytest.param(
            "- State: to find",
            "- State: to find\n- Owner: Ana",
            """\
F2: error: a line in the fields that cannot be read: "Owner: Ana"
1 error, 0 warnings
""",
            id="a label of another kind",
        ),
        pytest.param(
            "- State: to find",
            "- State: to find\n\n  A note.\n\n- For agents",
            """\
F2: error: a line in the fields that cannot be read: "For agents"
1 error, 0 warnings
""",
            id="a line with no label, after blank and indented lines",
        ),
        pytest.param(
            "- State: to find",
            "- Stat: to find",
            """\
F2: warning: State is missing
F2: error: a line in the fields that cannot be read: "Stat: to find"
1 error, 1 warning
""",
            id="a misspelt label on the only line",
        ),
        pytest.param(
            "- State: to find",
            "- State: to find\n- State: checked",
            """\
F2: error: State is given more than once
1 error, 0 warnings
""",
            id="a repeated label",
        ),
        pytest.param(
            "- Owner: Ana\n- Affects",
            "- Owner: Ana\n- Owner: Cara\n- Affects",
            """\
Q1: error: Owner is given more than once
1 error, 0 warnings
""",
            id="a repeated label, whose first value counts",
        ),
        pytest.param(
            "- For: [F1](#p4.11), [A1](#p4.12)\n",
            "- For: [F1](#p4.11)\n- For: [A1](#p4.12)\n",
            """\
Q1a: error: For is given more than once
1 error, 0 warnings
""",
            id="a list of references on two lines, both read",
        ),
        pytest.param(
            "### Q1a One shared diary",
            "### q1a One shared diary",
            """\
line 21: error: an item heading that cannot be read: "### q1a One shared diary"
1 error, 0 warnings
""",
            id="the agreed answer cannot be read, so its question is not judged",
        ),
        pytest.param(
            "### E1b Write to the diary",
            "### E1b: Write to the diary",
            """\
line 109: error: an item heading that cannot be read: "### E1b: Write to the diary"
1 error, 0 warnings
""",
            id="a step that cannot be read still counts",
        ),
        pytest.param(
            "- For: [F1](#p4.11), [A1](#p4.12)\n",
            "- For:\n  - [F1](#p4.11)\n  - [A1](#p4.12)\n",
            """\
Q1a: error: For has references on a line of their own: "[F1](#p4.11)"
Q1a: error: For has references on a line of their own: "[A1](#p4.12)"
2 errors, 0 warnings
""",
            id="references nested under their field",
        ),
        pytest.param(
            "- For: [F1](#p4.11), [A1](#p4.12)\n",
            "- For: [F1](#p4.11)\n\n  [A1](#p4.12)\n",
            """\
Q1a: error: For has references on a line of their own: "[A1](#p4.12)"
1 error, 0 warnings
""",
            id="one more reference in a paragraph under its field",
        ),
        pytest.param(
            "- For: [F1](#p4.11), [A1](#p4.12)\n",
            "- **For:** [F1](#p4.11), [A1](#p4.12)\n",
            """\
Q1a: warning: For is missing
Q1a: error: a line in the fields that cannot be read: "**For:** [F1](#p4.11), [A1](#p4.12)"
1 error, 1 warning
""",
            id="a bold label gives no advice to remove its links",
        ),
        pytest.param(
            "- State: set aside\n",
            "- State: set aside\n\nBen likes this.\n\n",
            """\
Q1b: warning: For is missing
Q1b: warning: Against is missing
Q1b: error: a line outside the fields: "For: [F2](#p4.13)"
Q1b: error: a line outside the fields: "Against: [A1](#p4.12)"
2 errors, 2 warnings
""",
            id="a paragraph inside the fields of an answer",
        ),
        pytest.param(
            "- Rests on:",
            "\nA note.\n\n- Rests on:",
            """\
E1: warning: Rests on is missing
E1: warning: Next step is missing
E1: error: a line outside the fields: "Rests on: [Q1a](#p4.14)"
1 error, 2 warnings
""",
            id="a paragraph inside the fields of an epic",
        ),
        pytest.param(
            "- State: to find",
            "- State: held",
            """\
F2: error: "held" is not a state of this kind of item
1 error, 0 warnings
""",
            id="a state of another kind, not compared with the map",
        ),
        pytest.param(
            "### F9 Not an item\n```\n",
            "### F9 Not an item\n",
            """\
line 103: error: a code fence that is never closed
F9: warning: State is missing
F9: error: the map has no row for it
add: {"id": "F9", "kind": "fact", "state": "", "again": "", "label": "Not an item"}
2 errors, 1 warning
""",
            id="a fence that never closes hides nothing",
        ),
        pytest.param(
            "## Later\n",
            "## Later\n\n```inline``` code\n\n### Q9: Lost\n\n```\ncode\n```\n",
            """\
line 115: error: an item heading that cannot be read: "### Q9: Lost"
1 error, 0 warnings
""",
            id="inline code opens no fence",
        ),
        pytest.param(
            "Checked to: rev 44\n\n",
            "",
            """\
line 113: error: the line above "End of room." is not "Checked to: rev <number>": "### L1 Bookings by phone"
1 error, 0 warnings
""",
            id="no checked-to line",
        ),
        pytest.param(
            "Checked to: rev 44",
            "Checked to: rev forty",
            """\
line 115: error: the line above "End of room." is not "Checked to: rev <number>": "Checked to: rev forty"
1 error, 0 warnings
""",
            id="a checked-to line that cannot be read",
        ),
    ],
)
def test_an_error_in_the_text(run, old, new, expected):
    assert run(change(ROOM, (old, new))) == (1, expected)


@pytest.mark.parametrize(
    ("heading", "quoted"),
    [
        ("### q2 Who fixes it", "### q2 Who fixes it"),
        ("### Q2: Who fixes it", "### Q2: Who fixes it"),
        ("### Q02 Who fixes it", "### Q02 Who fixes it"),
        ("### **Q2** Who fixes it", "### **Q2** Who fixes it"),
        ("### [Q2](#p4.9) Who fixes it", "### [Q2](#p4.9) Who fixes it"),
        ("### Q2", "### Q2"),
        ("###  Q2 Who fixes it", "### Q2 Who fixes it"),
        ("###Q2 Who fixes it", "###Q2 Who fixes it"),
        ("# Q2 Who fixes it", "# Q2 Who fixes it"),
        ("#### Q2 Who fixes it", "#### Q2 Who fixes it"),
    ],
)
def test_a_heading_that_is_nearly_an_item_counts_as_that_item(run, heading, quoted):
    room = change(ROOM, ("### Q2 Who fixes a double booking", heading))
    assert run(room) == (
        1,
        f"""\
line 40: error: an item heading that cannot be read: "{quoted}"
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    "heading",
    [
        "  ### F8 In a toggle",
        "### Q1B In capitals",
        "- ### L2 On a bullet",
        "> 1. ### L2 In a quote",
        "\u3000### F8 Indented wide",
    ],
)
def test_a_heading_that_is_nearly_an_item_is_an_error_at_any_depth(run, heading):
    room = change(ROOM, ("  The North branch has a wall chart.", heading))
    assert run(room) == (
        1,
        f"""\
line 71: error: an item heading that cannot be read: "{heading.strip()}"
1 error, 0 warnings
""",
    )


def test_an_item_with_no_fields_at_another_level_is_a_warning_and_not_there(run):
    room = change(ROOM, ("## What we know", "## F7 goals"), ("- Against: none", "- Against: F7"))
    assert run(room, ROWS + '{"from": "F7", "to": "Q2a", "how": "against"}') == (
        1,
        """\
Q2a: error: Against names F7, which no heading has
line 52: warning: a heading that starts like an item: "F7 goals"
1 error, 1 warning
""",
    )


def test_a_mark_that_cannot_be_read_gives_no_advice_to_clear_it(run):
    room = change(ROOM, ("- Yes: Ana,", "- **Look again:** F1\n- Yes: Ana,"))
    rows = change(ROWS, ('"answer", "state": "agreed", "again": ""', '"answer", "state": "agreed", "again": "yes"'))
    assert run(room, rows) == (
        1,
        """\
Q1a: error: a line in the fields that cannot be read: "**Look again:** F1"
1 error, 0 warnings
""",
    )


def test_the_map_is_compared_on_an_item_with_a_field_word_in_its_free_text(run):
    room = change(ROOM, ("- Against: [A1](#p4.12)\n", "- Against: [A1](#p4.12)\n\nFound:\n\n- Source: a chart\n"))
    assert run(room) == (0, CLEAN)
    assert run(room, change(ROWS, ('"set aside", "again": ""', '"set aside", "again": "yes"'))) == (
        1,
        """\
Q1b: error: the map has again "yes", the text has ""
change: {"id": "Q1b", "kind": "answer", "state": "set aside", "again": "", "label": "A diary for each branch"}
1 error, 0 warnings
""",
    )


def test_the_map_s_links_to_an_answer_that_cannot_be_read_are_not_reported(run):
    assert run(change(ROOM, ("### Q1b A diary", "### Q1b. A diary"))) == (
        1,
        """\
line 34: error: an item heading that cannot be read: "### Q1b. A diary for each branch"
1 error, 0 warnings
""",
    )


def test_a_list_that_cannot_be_read_gives_no_advice_to_remove_its_links(run):
    room = change(ROOM, ("- Against: [A1](#p4.12)", "- Against: A1 and F1"))
    assert run(room, ROWS) == (
        1,
        """\
Q1b: error: Against is not a list of references: "A1 and F1"
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    "value",
    ["F1 and A1", "F1; A1", "f1", "[F1 the rooms](#p4.11)", "[F1](#p4.11),", "none, F1", "[F1](#p4.11", "[F1]()"],
)
def test_a_value_that_is_not_a_list_of_references(run, value):
    room = change(ROOM, ("- Against: [A1](#p4.12)", f"- Against: [A1](#p4.12)\n- Look again: {value}"))
    rows = change(ROWS, ('"set aside", "again": ""', '"set aside", "again": "yes"'))
    assert run(room, rows) == (
        1,
        f"""\
Q1b: error: Look again is not a list of references: "{value}"
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    "value",
    [
        "Cara",
        'Cara, rev 12: "yes"',
        'Cara, 14 March, rev twelve: "yes"',
        "Cara, 14 March, rev 12: yes",
        'Cara, 14 March, rev 12: "yes" I think',
        'Cara, 14 March, rev 12: ""',
        ', 14 March, rev 12: "yes"',
        'Cara, , rev 12: "yes"',
        'Cara, 14 March, rev 12: yes"',
        "",
    ],
)
def test_a_yes_that_cannot_be_read(run, value):
    assert run(change(ROOM, ("- Against: none", f"- Against: none\n- Yes: {value}"))) == (
        1,
        f"""\
Q2a: error: a Yes that cannot be read: "{value}"
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    ("field", "link", "expected"),
    [
        ("- For: Q2\n- Against: none", '"from": "Q2", "to": "Q2a", "how": "for"', "For names Q2"),
        ("- For:\n- Against: E1", '"from": "E1", "to": "Q2a", "how": "against"', "Against names E1"),
        ("- For:\n- Against: none\n- Look again: W1", None, "Look again names W1"),
    ],
)
def test_an_answer_that_names_a_kind_its_field_does_not_take(run, field, link, expected):
    rows = f"{ROWS}{{{link}}}" if link else change(ROWS, ('"proposed", "again": ""', '"proposed", "again": "yes"'))
    assert run(change(ROOM, ("- For:\n- Against: none", field)), rows) == (
        1,
        f"""\
Q2a: error: {expected}, which it does not take
1 error, 0 warnings
""",
    )


def test_an_epic_that_rests_on_a_fact(run):
    room = change(ROOM, ("[Q1a](#p4.14)", "[Q1a](#p4.14), F1"))
    assert run(room, ROWS + '{"from": "F1", "to": "E1", "how": "rests on"}') == (
        1,
        """\
E1: error: Rests on names F1, which it does not take
1 error, 0 warnings
""",
    )


def test_a_next_step_of_another_epic(run):
    epic = "### E2 Bookings by phone\n\n- State: not ready\n- Owner: Ben\n- Result: a call books a room\n"
    epic += "- Rests on: none\n- Next step: E1a\n"
    row = '{"id": "E2", "kind": "epic", "state": "not ready", "again": "", "label": "Bookings by phone"}'
    assert run(change(ROOM, ("### L1 Bookings by phone\n", epic)), ROWS + row) == (
        1,
        """\
E2: error: Next step names E1a, a step of another epic
1 error, 0 warnings
""",
    )


def test_a_room_cut_after_any_line_before_the_last_is_one_error(run):
    lines = ROOM.split("\n")
    assert lines[116] == "End of room."
    for kept in range(116):
        code, printed = run("\n".join(lines[:kept]))
        assert code == 1, kept
        assert printed.count("\n") == 2, printed
        assert printed.endswith(
            """\
: error: the text stops before "End of room.", so the export was cut
1 error, 0 warnings
"""
        )


@pytest.mark.parametrize("text", ["", "End of room. Almost."])
def test_a_room_with_no_last_line_is_one_error(run, text):
    assert run(text) == (
        1,
        """\
line 1: error: the text stops before "End of room.", so the export was cut
1 error, 0 warnings
""",
    )


def test_the_last_line_counts_inside_a_fence_too(run):
    assert run(change(ROOM, ("Checked to: rev 44", "```\nChecked to: rev 44"))) == (
        1,
        """\
line 115: error: a code fence that is never closed
1 error, 0 warnings
""",
    )


def test_a_byte_order_mark_does_not_hide_the_first_item(run):
    assert run("\ufeff### L1 Lockers\n\n" + ROOM) == (
        1,
        """\
L1: error: this reference is on more than one heading
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param("- State: to find\n", "", "F2: warning: State is missing", id="no state"),
        pytest.param(
            "- State: to find", "- What Ben said first: ask", "F2: warning: State is missing", id="a list of free text"
        ),
        pytest.param(
            "- State: to find", "- https://docs.example/list", "F2: warning: State is missing", id="a list of links"
        ),
        pytest.param("- State: to find\n", "- State:\n", "F2: warning: State is empty", id="an empty state"),
        pytest.param(
            "- Source: the branch list, 10 March\n", "", "F1: warning: Source is missing", id="checked, no source"
        ),
        pytest.param(
            "- Source: the branch list, 10 March", "- Source: none", 'F1: warning: Source is "none"', id="source none"
        ),
        pytest.param("- Owner: Ben\n", "", "Q2: warning: Owner is missing", id="a question with no owner"),
        pytest.param("- Owner: Ben", "- Owner: none", 'Q2: warning: Owner is "none"', id="a question owned by none"),
        pytest.param("- Affects: none\n", "", "Q2: warning: Affects is missing", id="a question with no Affects"),
        pytest.param("- For:\n", "", "Q2a: warning: For is missing", id="an answer with no For line"),
        pytest.param("- For:\n- Against: none\n", "- For:\n", "Q2a: warning: Against is missing", id="no Against line"),
        pytest.param(
            "- Against: none\n",
            "- Against: none\n- Look again:\n",
            "Q2a: warning: Look again is empty",
            id="an empty mark",
        ),
        pytest.param(
            "- Owner: Ana\n- Result", "- Owner:\n- Result", "E1: warning: Owner is empty", id="an epic with no owner"
        ),
        pytest.param(
            "- Result: a booking shows in the diary within a minute",
            "- Result: none",
            'E1: warning: Result is "none"',
            id="an epic with no result",
        ),
        pytest.param("- Next step: [E1a](#p4.15)\n", "", "E1: warning: Next step is missing", id="no next step"),
        pytest.param(
            '- Yes: @Ben, 13 March, rev 44: "yes, one diary: it works"\n',
            "",
            "Q1a: warning: agreed without a Yes from Ben",
            id="agreed without a needed yes",
        ),
        pytest.param(
            "- Yes: Ana, Mar 12, 2026, rev 41: “one diary is fine, we\u2019ll stop keeping ours”\n",
            "",
            "Q1a: warning: agreed without a Yes from Ana",
            id="agreed without its owner's yes",
        ),
        pytest.param(
            "- Against: [A1](#p4.12)",
            '- Against: [A1](#p4.12)\n- Yes: ben, 1 March, rev 9: "each its own"',
            "Q1b: warning: a second Yes from ben under Q1",
            id="one person with two yes lines under one question",
        ),
        pytest.param(
            "- Against: [A1](#p4.12)",
            "- Against: [A1](#p4.77)",
            "A1: warning: linked to two different headings",
            id="one reference linked to two ids",
        ),
        pytest.param(
            "[E1a](#p4.15)",
            "[E1a](https://docs.example/room#p4.14)",
            "E1a: warning: linked to the same heading as Q1a",
            id="two references linked to one id",
        ),
        pytest.param(
            "## Later\n",
            "## Later\n\n### What about vans?\n",
            'line 113: warning: a heading with no reference: "What about vans?"',
            id="a heading with no reference",
        ),
        pytest.param(
            "## Later\n",
            "## Later\n\n### E2E tests\n",
            'line 113: warning: a heading with no reference: "E2E tests"',
            id="a word that only looks like a reference",
        ),
        pytest.param(
            "## Later\n",
            "## Later\n\n### Q2nd floor rooms\n",
            'line 113: warning: a heading with no reference: "Q2nd floor rooms"',
            id="a word that starts like a reference",
        ),
        pytest.param(
            "## What we know",
            "## Q3 goals\n\n- Owner: Ana",
            'line 52: warning: a heading that starts like an item: "Q3 goals"',
            id="a group named after a quarter",
        ),
        pytest.param(
            "  The North branch has a wall chart.",
            "#### Q1 2027",
            'line 71: warning: a heading that starts like an item: "Q1 2027"',
            id="a level 4 heading named after a quarter",
        ),
        pytest.param(
            "### W1 Branch",
            "# W1 Branch",
            'line 85: warning: a heading that starts like an item: "W1 Branch"',
            id="a word at level 1, below the title",
        ),
        pytest.param(
            "End of room.\n",
            "End of room.\n\nOne more thing\nand another\n",
            'line 119: warning: text below "End of room."',
            id="text below the end",
        ),
        pytest.param(
            "- Against: none\n",
            '- Against: none\n\nLater:\n\n- Yes: Ben, 14 March, rev 50: "fine"\n',
            'Q2a: warning: a line outside the fields: "Yes: Ben, 14 March, rev 50: "fine""',
            id="a yes outside the fields",
        ),
        pytest.param(
            "- Against: none\n",
            "- Against: none\n  - Look again: F2\n",
            'Q2a: warning: a line outside the fields: "Look again: F2"',
            id="a mark nested under a field",
        ),
        pytest.param(
            "- Next step: [E1a](#p4.15)\n",
            "- Next step: E1c\n\n### E1c Removed\n",
            "E1: warning: Next step names E1c, which is removed",
            id="a removed next step",
        ),
        pytest.param(
            "### L1 Bookings by phone",
            "### E2 Removed\n\n### E2a Bookings by phone",
            "E2a: warning: its epic E2 is removed",
            id="a step of a removed epic",
        ),
        pytest.param(
            "### E1b Write to the diary",
            "### E1b Removed",
            "E1: warning: an epic has 2 to 7 steps, this one has 1",
            id="an epic with one step",
        ),
        pytest.param(
            "### E1b Write to the diary",
            "### E1b B\n### E1c C\n### E1d D\n### E1e E\n### E1f F\n### E1g G\n### E1h H",
            "E1: warning: an epic has 2 to 7 steps, this one has 8",
            id="an epic with eight steps",
        ),
    ],
)
def test_a_warning_in_the_text(run, old, new, expected):
    assert run(change(ROOM, (old, new))) == (0, f"{expected}\n0 errors, 1 warning\n")


def test_an_item_below_the_end_is_read(run):
    room = change(ROOM, ("End of room.\n", "End of room.\n\n### F4 The van has no room\n\n- State: to find\n"))
    assert run(room) == (
        1,
        """\
line 119: warning: text below "End of room."
F4: error: the map has no row for it
add: {"id": "F4", "kind": "fact", "state": "to find", "again": "", "label": "The van has no room"}
1 error, 1 warning
""",
    )


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        ("- Affects: @Ben\n", "", "Affects"),
        ("- Owner: Ana\n- Affects: @Ben", "- Owner: none\n- Affects: @Ben", "Owner"),
    ],
)
def test_an_agreed_answer_when_nobody_can_tell_whose_yes_it_needs(run, old, new, expected):
    code, printed = run(change(ROOM, (old, new)))
    assert code == 0
    assert printed.splitlines()[1:] == [
        f"Q1a: warning: agreed, but cannot tell whose yes is needed: Q1 has no {expected}",
        "0 errors, 2 warnings",
    ]


def test_an_agreed_answer_on_a_contested_axiom(run):
    room, rows = change(ROOM, ("* State: held", "* State: contested")), change(ROWS, ('"held"', '"contested"'))
    assert run(room, rows) == (
        0,
        """\
Q1a: warning: agreed, but A1 is contested
0 errors, 1 warning
""",
    )


def test_an_agreed_answer_on_a_fact_to_find(run):
    room, rows = change(ROOM, ("- State: checked", "- State: to find")), change(ROWS, ('"checked"', '"to find"'))
    assert run(room, rows) == (
        0,
        """\
Q1a: warning: agreed, but F1 is to find
0 errors, 1 warning
""",
    )


def test_an_agreed_question_with_an_answer_still_proposed(run):
    room, rows = change(ROOM, ("- State: set aside", "- State: proposed")), change(ROWS, ('"set aside"', '"proposed"'))
    assert run(room, rows) == (
        0,
        """\
Q1: warning: agreed, but not with exactly one agreed answer and every other set aside
0 errors, 1 warning
""",
    )


def test_an_agreed_question_with_no_agreed_answer(run):
    room = change(ROOM, ("- State: open", "- State: agreed"))
    assert run(room, change(ROWS, ('"open"', '"agreed"'))) == (
        0,
        """\
Q2: warning: agreed, but not with exactly one agreed answer and every other set aside
0 errors, 1 warning
""",
    )


def test_an_open_question_with_an_agreed_answer(run):
    room = change(ROOM, ("- State: agreed\n- Owner", "- State: open\n- Owner"))
    rows = change(ROWS, ('"question", "state": "agreed"', '"question", "state": "open"'))
    assert run(room, rows) == (
        0,
        """\
Q1: warning: open, but it has an agreed answer
0 errors, 1 warning
""",
    )


def test_a_ready_epic_on_an_answer_not_agreed(run):
    room = change(ROOM, ("[Q1a](#p4.14)", "[Q1a](#p4.14), Q2a"))
    assert run(room, ROWS + '{"from": "Q2a", "to": "E1", "how": "rests on"}') == (
        0,
        """\
E1: warning: ready, but Q2a is not agreed
0 errors, 1 warning
""",
    )


def test_a_ready_epic_on_a_marked_answer(run):
    room = change(ROOM, ("- Yes: Ana,", "- Look again: F1\n- Waits on: Ana, Ben\n- Yes: Ana,"))
    rows = change(ROWS, ('"answer", "state": "agreed", "again": ""', '"answer", "state": "agreed", "again": "yes"'))
    assert run(room, rows) == (
        0,
        """\
E1: warning: ready, but Q1a is marked look again
0 errors, 1 warning
""",
    )


LAST_YES = '- Yes: @Ben, 13 March, rev 44: "yes, one diary: it works"\n'
# With its epic under way, a mark on Q1a is no problem of the epic.
UNDER_WAY = ("- State: ready", "- State: building")
UNDER_WAY_ROWS = change(ROWS, ('"ready"', '"building"'))
Q1A_MARKED = ('"answer", "state": "agreed", "again": ""', '"answer", "state": "agreed", "again": "yes"')
Q1B_MARKED = ('"set aside", "again": ""', '"set aside", "again": "yes"')
Q2A_MARKED = ('"proposed", "again": ""', '"proposed", "again": "yes"')


@pytest.mark.parametrize(
    ("mark", "expected"),
    [
        pytest.param(
            "- Look again: F1\n", ["Q1a: warning: marked look again, but Waits on names nobody"], id="the old form"
        ),
        pytest.param(
            "- Look again: F1\n- Waits on: none\n",
            ["Q1a: warning: marked look again, but Waits on names nobody"],
            id="none",
        ),
        pytest.param(
            "- Look again: F1\n- Waits on:\n",
            ["Q1a: warning: marked look again, but Waits on names nobody"],
            id="an empty line",
        ),
        pytest.param(
            "- Look again: F1\n- Waits on: Bem\n",
            ["Q1a: warning: Waits on names Bem, who is not in Owner or Affects of Q1"],
            id="a misspelt name",
        ),
        pytest.param(
            "- Look again: F1\n- Waits on: Bem, Ben, @Cara\n",
            [
                "Q1a: warning: Waits on names Bem, who is not in Owner or Affects of Q1",
                "Q1a: warning: Waits on names Cara, who is not in Owner or Affects of Q1",
            ],
            id="each name that is not there",
        ),
        pytest.param("- Look again: F1\n- Waits on: Ben\n", [], id="one name"),
        pytest.param("- Look again: F1\n- Waits on: @Ben\n", [], id="a name with its at sign"),
        pytest.param("- Look again: F1\n- Waits on: BEN, ana\n", [], id="names in any case"),
    ],
)
def test_a_marked_answer_names_who_has_to_look(run, mark, expected):
    room = change(ROOM, UNDER_WAY, (LAST_YES, LAST_YES + mark))
    code, printed = run(room, change(UNDER_WAY_ROWS, Q1A_MARKED))
    count = {0: "0 errors, 0 warnings", 1: "0 errors, 1 warning", 2: "0 errors, 2 warnings"}[len(expected)]
    assert (code, printed.splitlines()) == (0, [*expected, count])


@pytest.mark.parametrize(
    ("lines", "names"),
    [
        ("- Waits on: Ben\n", "Ben"),
        ("- Waits on: @Ben, Ana\n", "Ben, Ana"),
        ("- Look again: none\n- Waits on: Ben\n", "Ben"),
    ],
)
def test_names_that_wait_on_an_answer_with_no_mark(run, lines, names):
    assert run(change(ROOM, (LAST_YES, LAST_YES + lines))) == (
        0,
        f"""\
Q1a: warning: Waits on names {names}, but nothing is marked look again
0 errors, 1 warning
""",
    )


@pytest.mark.parametrize(
    ("edit", "row"),
    [
        pytest.param(
            ("- For:\n- Against: none\n", "- For:\n- Against: none\n- Look again: F2\n"), Q2A_MARKED, id="no yes"
        ),
        pytest.param(
            (
                "- For:\n- Against: none\n",
                '- For:\n- Against: none\n- Yes: Cara, 9 March, rev 30: "fine"\n- Look again: F2\n',
            ),
            Q2A_MARKED,
            id="only a yes of a person who left the question",
        ),
        pytest.param(
            (
                "- Against: [A1](#p4.12)\n",
                '- Against: [A1](#p4.12)\n- Yes: Cara, 9 March, rev 30: "fine"\n- Look again: F2\n',
            ),
            Q1B_MARKED,
            id="a mark on a set-aside answer",
        ),
        pytest.param(
            ("- Against: [A1](#p4.12)\n", "- Against: [A1](#p4.12)\n- Waits on: Bem\n"),
            None,
            id="names on a set-aside answer",
        ),
    ],
)
def test_a_mark_or_names_that_need_nothing_more(run, edit, row):
    assert run(change(ROOM, edit), change(ROWS, row) if row else ROWS) == (0, CLEAN)


@pytest.mark.parametrize(
    ("mark", "again", "expected"),
    [
        pytest.param(
            "- **Look again:** F1\n- Waits on: Ben\n",
            False,
            'a line in the fields that cannot be read: "**Look again:** F1"',
            id="a bold mark",
        ),
        pytest.param(
            "- Look again: F1 and A1\n- Waits on: Ben\n",
            True,
            'Look again is not a list of references: "F1 and A1"',
            id="a mark that is no list of references",
        ),
        pytest.param(
            "- Look again: F1\n- **Waits on:** Ben\n",
            True,
            'a line in the fields that cannot be read: "**Waits on:** Ben"',
            id="names in bold",
        ),
        pytest.param(
            "- Look again: F1\n- Waits for: Ben\n",
            True,
            'a line in the fields that cannot be read: "Waits for: Ben"',
            id="names under another label",
        ),
    ],
)
def test_a_mark_or_names_that_cannot_be_read_are_one_error_only(run, mark, again, expected):
    room = change(ROOM, UNDER_WAY, (LAST_YES, LAST_YES + mark))
    rows = change(UNDER_WAY_ROWS, Q1A_MARKED) if again else UNDER_WAY_ROWS
    assert run(room, rows) == (1, f"Q1a: error: {expected}\n1 error, 0 warnings\n")


Q2_FIELDS = "### Q2 Who fixes a double booking\n\n- State: open\n- Owner: Ben\n- Affects: none\n"
Q2_ROW = '{"id": "Q2", "kind": "question", "state": "open", "again": "", "label": "Who fixes a double booking"},'


@pytest.mark.parametrize(
    ("edit", "row", "expected"),
    [
        pytest.param(
            (Q2_FIELDS, "### Q2 Removed\n"),
            "",
            (0, "Q2a: warning: its question Q2 is removed\n0 errors, 1 warning\n"),
            id="removed",
        ),
        pytest.param(
            (Q2_FIELDS, f"{Q2_FIELDS}\n### Q2 Removed\n"),
            Q2_ROW,
            (1, "Q2: error: this reference is on more than one heading\n1 error, 0 warnings\n"),
            id="on two headings",
        ),
        pytest.param(
            ("- Owner: Ben\n", ""), Q2_ROW, (0, "Q2: warning: Owner is missing\n0 errors, 1 warning\n"), id="no owner"
        ),
        pytest.param(
            ("- Affects: none\n", ""),
            Q2_ROW,
            (0, "Q2: warning: Affects is missing\n0 errors, 1 warning\n"),
            id="no Affects",
        ),
    ],
)
def test_a_name_is_not_judged_when_nobody_can_tell_who_the_question_is_for(run, edit, row, expected):
    marked = ("- For:\n- Against: none\n", "- For:\n- Against: none\n- Look again: F2\n- Waits on: Bem\n")
    assert run(change(ROOM, edit, marked), change(ROWS, (Q2_ROW, row), Q2A_MARKED)) == expected


def test_any_yes_counts_when_nobody_can_tell_who_the_question_is_for(run):
    marked = '- For:\n- Against: none\n- Yes: Cara, 9 March, rev 30: "fine"\n- Look again: F2\n'
    room = change(ROOM, ("- Affects: none\n", ""), ("- For:\n- Against: none\n", marked))
    assert run(room, change(ROWS, Q2A_MARKED)) == (
        0,
        """\
Q2: warning: Affects is missing
Q2a: warning: marked look again, but Waits on names nobody
0 errors, 2 warnings
""",
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            "- Rests on: the new contract",
            'L1: warning: Rests on is not a list of references: "the new contract"',
            id="no list of references",
        ),
        pytest.param("- Rests on: F1", "L1: warning: Rests on names F1, which it does not take", id="a fact"),
        pytest.param("- Rests on: Q9a", "L1: warning: Rests on names Q9a, which no heading has", id="no such answer"),
        pytest.param(
            "- Rests on: Q2b\n\n### Q2b Removed",
            "L1: warning: Rests on names Q2b, which is removed",
            id="a removed answer",
        ),
        pytest.param(
            "Rests on: [Q1a](#p4.14)",
            'L1: warning: a line outside the fields: "Rests on: [Q1a](#p4.14)"',
            id="a paragraph",
        ),
        pytest.param(
            "- **Rests on:** Q1a",
            'L1: warning: a line in the fields that cannot be read: "**Rests on:** Q1a"',
            id="a bold label",
        ),
        pytest.param(
            "- Rests on: Q1a\n- Rests on: Q2a", "L1: warning: Rests on is given more than once", id="a second line"
        ),
    ],
)
def test_a_fault_in_what_a_later_item_rests_on_is_a_warning(run, lines, expected):
    room = change(ROOM, ("### L1 Bookings by phone\n", f"### L1 Bookings by phone\n\n{lines}\n"))
    assert run(room) == (0, f"{expected}\n0 errors, 1 warning\n")


@pytest.mark.parametrize(
    "lines",
    [
        pytest.param("- Rests on: [Q1a](#p4.14), Q2a", id="the field, which wants no row in the map"),
        pytest.param("- Rests on:", id="an empty field"),
        pytest.param("- Rests on: none", id="none"),
        pytest.param("- Ben: asks\n- Rests on: Q1a\n- see F9", id="the field in a list of its own words"),
        pytest.param("- Owner: nobody yet\n- Sauce: a guess", id="a list that looks like fields"),
        pytest.param("- State: ready\n- State: soon\n- For: a van", id="labels of other kinds"),
        pytest.param("- The van\n  - Rests on: the new contract", id="a line under a list entry"),
        pytest.param('Look again: F9\n\nYes: Ben, 14 March, rev 50: "fine"', id="lines of an answer"),
        pytest.param("It rests on: the new contract.", id="a sentence"),
    ],
)
def test_the_other_lines_of_a_later_item_are_free(run, lines):
    room = change(ROOM, ("### L1 Bookings by phone\n", f"### L1 Bookings by phone\n\n{lines}\n"))
    assert run(room) == (0, CLEAN)


# The People part as the form has it, above the chart.
PEOPLE = """\
## People

A question is settled when everyone it affects has said yes in their own typed words. When you cannot agree, or
somebody is away, the driver decides, and the answer says who had not agreed.

- Driver: Ana
- Acting: Ben, until 14 March
- Here: Ana (@Ana), 12 March, rev 41: Q1, E1
- Here: Ben (@Ben, Library), 13 March, rev 44: Q1

Ana, 10 March: "Ben acts for me until the 14th"

"""
CHART = "*Chart: What rests on what"


def with_people(*edits: tuple[str, str], room: str = ROOM) -> str:
    return change(room, (CHART, change(PEOPLE, *edits) + CHART))


def test_a_room_with_its_people_passes(run):
    assert run(with_people()) == (0, CLEAN)


@pytest.mark.parametrize(
    ("room", "driver", "acting"),
    [
        pytest.param(with_people(), "Ana", ("Ben", "14 March"), id="the form"),
        pytest.param(ROOM, "", None, id="no People part"),
        pytest.param(with_people(("Driver: Ana", "driver:  @Ana  Lee")), "Ana Lee", ("Ben", "14 March"), id="spacing"),
        pytest.param(with_people((", until 14 March", "")), "Ana", ("Ben", ""), id="no period"),
        pytest.param(with_people((", until 14 March", ", until")), "Ana", ("Ben", ""), id="an empty period"),
        pytest.param(
            with_people(("until 14 March", "until Mar 14, 2026")), "Ana", ("Ben", "Mar 14, 2026"), id="a comma in it"
        ),
        pytest.param(with_people(("- Driver: Ana\n", "- Driver: Ana\n\nSo:\n\n")), "Ana", None, id="a second list"),
        pytest.param(with_people(("- Driver", "* Tea: at ten\n\n- Driver")), "", None, id="another list first"),
        pytest.param(with_people(("## People", "## Rooms")), "", None, id="another part"),
        pytest.param(with_people(("## People", "### People")), "", None, id="a heading at another level"),
        pytest.param(with_people(("## People", "## people")), "Ana", ("Ben", "14 March"), id="letter case"),
        pytest.param(with_people(("- Driver", "## Rooms\n\n- Driver")), "", None, id="below the next heading"),
        pytest.param(with_people(("- Driver", "### Q3 Vans\n\n- Driver")), "", None, id="below an item"),
        pytest.param(with_people(("- Driver", "#### Who\n\n- Driver")), "Ana", ("Ben", "14 March"), id="level 4"),
    ],
)
def test_who_drives_is_read_from_the_first_list_under_people(room, driver, acting):
    read = room_check.parse_room(room)
    assert read.driver == driver
    assert read.acting == (acting and room_check.Acting(*acting))


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param("- Driver: Ana\n", "- Driver: Ana\n- Driver: Cal\n", "more than one Driver", id="two drivers"),
        pytest.param("- Here: Ana", "- Acting: Cal\n- Here: Ana", "more than one Acting", id="two acting drivers"),
        pytest.param(
            "Driver: Ana", "Driver: Ana, Cal", 'a Driver that cannot be read: "Ana, Cal"', id="two names for one driver"
        ),
        pytest.param(
            "Driver: Ana",
            "Driver: Ana, until 9 March",
            'a Driver that cannot be read: "Ana, until 9 March"',
            id="a period for the driver",
        ),
        pytest.param("Driver: Ana", "Driver:", 'a Driver that cannot be read: ""', id="no name"),
        pytest.param("Driver: Ana", "Driver: none", 'a Driver that cannot be read: "none"', id="none"),
        pytest.param("Driver: Ana", "**Driver:** Ana", 'a Driver that cannot be read: "** Ana"', id="a bold label"),
        pytest.param(
            "Acting: Ben, until",
            "Acting: Ben, Cal, until",
            'an Acting that cannot be read: "Ben, Cal, until 14 March"',
            id="two names for one acting driver",
        ),
        pytest.param(
            "Acting: Ben, until",
            "Acting: until",
            'an Acting that cannot be read: "until 14 March"',
            id="a period and no name",
        ),
    ],
)
def test_a_fault_in_who_drives_is_a_warning_and_names_nobody(run, old, new, expected):
    room = with_people((old, new))
    assert run(room) == (0, f"room: warning: {expected}\n0 errors, 1 warning\n")
    read = room_check.parse_room(room)
    assert (read.driver, read.acting) == (
        ("", room_check.Acting("Ben", "14 March")) if "Driver" in expected else ("Ana", None)
    )


def test_a_driver_in_each_of_two_people_parts_is_more_than_one(run):
    room = change(with_people(), ("## Later\n", "## Later\n\n## People\n\n- Driver: Cal\n"))
    assert run(room) == (0, "room: warning: more than one Driver\n0 errors, 1 warning\n")


# Q1a decided by Ana, with Ben still against it or away; the map says so.
WITHOUT_BEN = "- Without: Ben, decided by Ana, 14 March, rev 51: “I\u2019ll decide this one: one diary”\n"
DECIDED = change(ROOM, (LAST_YES, WITHOUT_BEN))
DECIDED_ROWS = change(ROWS, ('"answer", "state": "agreed"', '"answer", "state": "decided"'))


def test_an_answer_the_driver_decided_passes_and_the_map_says_decided(run):
    assert run(DECIDED, DECIDED_ROWS) == (0, CLEAN)
    row = '{"id": "Q1a", "kind": "answer", "state": "decided", "again": "", "label": "One shared diary"}'
    assert run(DECIDED) == (
        1,
        f"""\
Q1a: error: the map has state "agreed", the text has "decided"
change: {row}
1 error, 0 warnings
""",
    )
    assert run(DECIDED, change(DECIDED_ROWS, (f"      {row},\n", ""))) == (
        1,
        f"""\
Q1a: error: the map has no row for it
add: {row}
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize("state", ["proposed", "set aside"])
def test_the_map_says_decided_only_of_an_agreed_answer(run, state):
    room = change(DECIDED, ("- State: agreed\n- For", f"- State: {state}\n- For"))
    _, printed = run(room, DECIDED_ROWS)
    assert f'Q1a: error: the map has state "decided", the text has "{state}"' in printed.splitlines()


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param(
            f'- Yes: Ben, 15 March, rev 52: "fine"\n{WITHOUT_BEN}',
            ["Q1a: warning: Without names Ben, who has a Yes on it"],
            id="somebody who said yes",
        ),
        pytest.param(
            WITHOUT_BEN + '- Without: Dan, decided by Ana, 14 March, rev 51: "one diary"\n',
            ["Q1a: warning: Without names Dan, who is not in Owner or Affects of Q1"],
            id="somebody it does not affect",
        ),
        pytest.param(
            WITHOUT_BEN + '- Without: @BEN, decided by Ana, 16 March, rev 53: "one diary"\n',
            ["Q1a: warning: a second Without for BEN"],
            id="one person twice",
        ),
        pytest.param(
            WITHOUT_BEN + '- No: ben, 20 March: "it breaks our rota"\n',
            ["Q1a: warning: ben disagrees with what Ana decided, and waits for an answer"],
            id="a no from the person it names",
        ),
        pytest.param(
            WITHOUT_BEN + "- No: Cal, Mar 20, 2026: “as in the plan, rev 9: it breaks our rota”\n",
            ["Q1a: warning: Cal disagrees, and waits for an answer"],
            id="a no from somebody else",
        ),
        pytest.param(
            WITHOUT_BEN
            + '- No: Cal, 20 March: "no"\n- Without: Dan, decided by Ana\n'
            + '- Without: Cara, Decided By Ana, 14 March, rev 51: "x"\n- No: Ben\n- No: Dan, 21 March: "no"\n',
            [
                "Q1a: warning: Cal disagrees, and waits for an answer",
                'Q1a: warning: a Without that cannot be read: "Dan, decided by Ana"',
                "Q1a: warning: Without names Cara, who is not in Owner or Affects of Q1",
                'Q1a: warning: a No that cannot be read: "Ben"',
                "Q1a: warning: Dan disagrees, and waits for an answer",
            ],
            id="each in the order of the lines",
        ),
    ],
)
def test_a_warning_on_a_decided_answer(run, lines, expected):
    count = {1: "0 errors, 1 warning", 5: "0 errors, 5 warnings"}[len(expected)]
    code, printed = run(change(ROOM, (LAST_YES, lines)), DECIDED_ROWS)
    assert (code, printed.splitlines()) == (0, [*expected, count])


def test_a_without_is_not_judged_by_name_when_nobody_can_tell_who_the_question_is_for(run):
    code, printed = run(change(DECIDED, ("- Affects: @Ben\n", "")), DECIDED_ROWS)
    assert (code, printed.splitlines()) == (
        0,
        [
            "Q1: warning: Affects is missing",
            "Q1a: warning: agreed, but cannot tell whose yes is needed: Q1 has no Affects",
            "0 errors, 2 warnings",
        ],
    )


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('Without: Ben, 14 March, rev 51: "mine"', 'a Without that cannot be read: "Ben, 14 March, rev 51: "mine""'),
        (
            'Without: Ben, Ana, 14 March, rev 51: "x"',
            'a Without that cannot be read: "Ben, Ana, 14 March, rev 51: "x""',
        ),
        (
            'Without: Ben, decided by Ana, 14 March: "x"',
            'a Without that cannot be read: "Ben, decided by Ana, 14 March: "x""',
        ),
        (
            "Without: Ben, decided by Ana, 14 March, rev 51: x",
            'a Without that cannot be read: "Ben, decided by Ana, 14 March, rev 51: x"',
        ),
        (
            'Without: Ben, decided by , 14 March, rev 51: "x"',
            'a Without that cannot be read: "Ben, decided by , 14 March, rev 51: "x""',
        ),
        (
            'Without: , decided by Ana, 14 March, rev 51: "x"',
            'a Without that cannot be read: ", decided by Ana, 14 March, rev 51: "x""',
        ),
        ("Without:", 'a Without that cannot be read: ""'),
        (
            'Without: Ben, decided by Ana, as Ben is ill, 14 March, rev 51: "x"',
            'a Without that cannot be read: "Ben, decided by Ana, as Ben is ill, 14 March, rev 51: "x""',
        ),
        (
            'Without: Ben, decided by Ana, 14 March, as Ben is ill, rev 51: "x"',
            'a Without that cannot be read: "Ben, decided by Ana, 14 March, as Ben is ill, rev 51: "x""',
        ),
        (
            'Without: Ben, decided by Ana, "enough", 14 March, rev 51: "x"',
            'a Without that cannot be read: "Ben, decided by Ana, "enough", 14 March, rev 51: "x""',
        ),
        (
            'Without: Ben, decided by Ana "enough", 14 March, rev 51: "x"',
            'a Without that cannot be read: "Ben, decided by Ana "enough", 14 March, rev 51: "x""',
        ),
        ("No: Cal", 'a No that cannot be read: "Cal"'),
        ('No: "it breaks our rota"', 'a No that cannot be read: ""it breaks our rota""'),
        ("No: Cal, 20 March: it breaks", 'a No that cannot be read: "Cal, 20 March: it breaks"'),
        ('No: Cal, 20 March: "it breaks" he said', 'a No that cannot be read: "Cal, 20 March: "it breaks" he said"'),
        ('No: Cal, : "it breaks"', 'a No that cannot be read: "Cal, : "it breaks""'),
        ('No: , 20 March: "it breaks"', 'a No that cannot be read: ", 20 March: "it breaks""'),
        ('No: Cal, 20 March: ""', 'a No that cannot be read: "Cal, 20 March: """'),
        ('No: Cal, 20 March, rev 60: "no"', 'a No that cannot be read: "Cal, 20 March, rev 60: "no""'),
    ],
)
def test_a_without_or_a_no_that_cannot_be_read_is_a_warning(run, line, expected):
    room = change(ROOM, ("- Against: none", f"- Against: none\n- {line}"))
    assert run(room) == (0, f"Q2a: warning: {expected}\n0 errors, 1 warning\n")


# Every fault that a Without can have on an agreed answer.
FAULTY = """\
- Without: Ben, decided by Dan, 14 March, rev 51: "one diary"
- Without: Cal, decided by Dan, 14 March, rev 51: "one diary"
- Without: Cal, decided by Dan, 14 March, rev 51: "one diary"
- No: Ben, 20 March: "it breaks our rota"
"""


def test_only_the_no_is_named_on_a_proposed_answer(run):
    lines = f'- Against: none\n- Yes: Ben, 9 March, rev 30: "mine"\n{FAULTY}'
    assert run(change(ROOM, ("- Against: none\n", lines))) == (
        0,
        """\
Q2a: warning: Ben disagrees with what Dan decided, and waits for an answer
0 errors, 1 warning
""",
    )


def test_each_without_and_no_on_a_set_aside_answer_is_named_once(run):
    assert run(change(ROOM, ("- Against: [A1](#p4.12)\n", f"- Against: [A1](#p4.12)\n{FAULTY}"))) == (
        0,
        """\
Q1b: warning: Without names Ben, but it is set aside
Q1b: warning: Without names Cal, but it is set aside
Q1b: warning: Without names Cal, but it is set aside
Q1b: warning: No from Ben, but it is set aside
0 errors, 4 warnings
""",
    )


@pytest.mark.parametrize(
    "line",
    ['Without: Ben, decided by Ana, 14 March, rev 51: "one diary"', 'No: Ben, 20 March: "it breaks our rota"'],
)
@pytest.mark.parametrize(
    ("old", "new"),
    [
        pytest.param("- Against: none\n", "- Against: none\n\nLater:\n\n- {}\n", id="below the fields"),
        pytest.param("- State: proposed\n", "- {}\n\nSo:\n\n- State: proposed\n", id="in a list above them"),
    ],
)
def test_a_without_or_a_no_outside_the_fields_is_a_warning(run, line, old, new):
    assert run(change(ROOM, (old, new.format(line)))) == (
        0,
        f'Q2a: warning: a line outside the fields: "{line}"\n0 errors, 1 warning\n',
    )


@pytest.mark.parametrize(
    ("lines", "expected"),
    [
        pytest.param("- Look again: F1\n", ["Q1a: warning: marked look again, but Waits on names nobody"], id="nobody"),
        pytest.param("- Look again: F1\n- Waits on: Dan\n", [], id="the driver"),
        pytest.param("- Look again: F1\n- Waits on: cal, Dan\n", [], id="the acting driver too"),
        pytest.param(
            "- Look again: F1\n- Waits on: Dan, Cara\n",
            ["Q1a: warning: Waits on names Cara, who is not in Owner or Affects of Q1"],
            id="somebody else",
        ),
    ],
)
def test_a_marked_answer_with_only_a_without_waits_on_who_drives(run, lines, expected):
    ana = "- Yes: Ana, Mar 12, 2026, rev 41: “one diary is fine, we\u2019ll stop keeping ours”\n"
    both = """\
- Without: Ana, decided by Dan, 14 March, rev 51: "one diary"
- Without: Ben, decided by Dan, 14 March, rev 51: "one diary"
"""
    room = with_people(
        ("Driver: Ana", "Driver: Dan"),
        ("Acting: Ben", "Acting: Cal"),
        room=change(ROOM, UNDER_WAY, (ana, ""), (LAST_YES, both + lines)),
    )
    marked = ('"state": "decided", "again": ""', '"state": "decided", "again": "yes"')
    code, printed = run(room, change(DECIDED_ROWS, ('"ready"', '"building"'), marked))
    count = {0: "0 errors, 0 warnings", 1: "0 errors, 1 warning"}[len(expected)]
    assert (code, printed.splitlines()) == (0, [*expected, count])


@pytest.mark.parametrize(
    ("affects", "expected"),
    [
        pytest.param("Ben, Cal, @ben", ["Q2: warning: Affects names ben more than once"], id="one name twice"),
        pytest.param("Ben, Cal", [], id="the owner's name too"),
    ],
)
def test_a_name_that_stands_twice_in_affects(run, affects, expected):
    code, printed = run(change(ROOM, ("- Affects: none", f"- Affects: {affects}")))
    count = {0: "0 errors, 0 warnings", 1: "0 errors, 1 warning"}[len(expected)]
    assert (code, printed.splitlines()) == (0, [*expected, count])


@pytest.mark.parametrize(
    ("one", "other"),
    [
        pytest.param("Ben O'Hara", "Ben O\u2019Hara", id="a quote"),
        pytest.param("Bén", unicodedata.normalize("NFD", "Bén"), id="an accent"),
    ],
)
def test_a_name_in_two_spellings_is_one_name(run, one, other):
    room = with_people(
        ("Driver: Ana", f"Driver: {one}"),
        ("Acting: Ben", f"Acting: {one}"),
        room=change(
            ROOM,
            UNDER_WAY,
            ("- Affects: @Ben", f"- Affects: {one}"),
            (LAST_YES, f"{LAST_YES.replace('Ben', other)}- Look again: F1\n- Waits on: {other}\n"),
        ),
    )
    assert run(room, change(UNDER_WAY_ROWS, Q1A_MARKED)) == (0, CLEAN)
    lines = f"""\
- Without: {other}, decided by Ana, 14 March, rev 51: "one diary"
- No: {one}, 20 March: "it breaks our rota"
"""
    decided = change(ROOM, ("- Affects: @Ben", f"- Affects: {one}"), (LAST_YES, lines))
    assert run(decided, DECIDED_ROWS) == (
        0,
        f"""\
Q1a: warning: {one} disagrees with what Ana decided, and waits for an answer
0 errors, 1 warning
""",
    )
    # Neither is in Owner or Affects of Q2, but both are the driver.
    waits = ("- Against: none\n", f"- Against: none\n- Look again: F2\n- Waits on: {other}\n")
    drives = with_people(("Driver: Ana", f"Driver: {one}"), room=change(ROOM, waits))
    assert run(drives, change(ROWS, Q2A_MARKED)) == (0, CLEAN)


# E1 rests on nothing here, so nothing carries Q1a.
LOOSE = change(ROOM, ("- Rests on: [Q1a](#p4.14)", "- Rests on: none"))
LOOSE_ROWS = change(ROWS, (',\n      {"from": "Q1a", "to": "E1", "how": "rests on"}', ""))
NOT_CARRIED = "room: warning: agreed, but no epic or Later item rests on: Q1a\n0 errors, 1 warning\n"
E1_ROW = ',\n      {"id": "E1", "kind": "epic", "state": "ready", "again": "", "label": "The site books a room"}'


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param("## Later\n", "## Later\n", NOT_CARRIED, id="nothing"),
        pytest.param("### E1b Write to the diary", "### E1b Write to the diary, per Q1a", NOT_CARRIED, id="a step"),
        pytest.param(
            "by phone\n", "by phone\n\nWaits for Q1a.\n\n- [Q1a](#p4.14)\n", NOT_CARRIED, id="a Later item's text"
        ),
        pytest.param("by phone\n", "by phone\n\n- Rests on: Q2a\n", NOT_CARRIED, id="a Later item on another"),
        pytest.param("by phone\n", "by phone\n\n- Rests on: Q2a, Q1a\n", CLEAN, id="a Later item on it"),
        pytest.param(
            "by phone\n",
            "by phone\n\n- **Rests on:** Q1a\n",
            """\
L1: warning: a line in the fields that cannot be read: "**Rests on:** Q1a"
0 errors, 1 warning
""",
            id="a Later item that cannot be read",
        ),
    ],
)
def test_an_agreed_answer_is_carried_by_an_epic_or_a_later_item(run, old, new, expected):
    assert run(change(LOOSE, (old, new)), LOOSE_ROWS) == (0, expected)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            "### E1b Write to the diary\n",
            "### E1b Write to the diary\n\n### E2: Vans\n",
            'line 111: error: an item heading that cannot be read: "### E2: Vans"\n1 error, 0 warnings\n',
            id="an epic's heading",
        ),
        pytest.param(
            "### L1 Bookings by phone",
            "### L1: Bookings by phone",
            'line 113: error: an item heading that cannot be read: "### L1: Bookings by phone"\n1 error, 0 warnings\n',
            id="a Later item's heading",
        ),
        pytest.param(
            "- Rests on: none",
            "- Rests on: the shared diary",
            'E1: error: Rests on is not a list of references: "the shared diary"\n1 error, 0 warnings\n',
            id="an epic's Rests on",
        ),
        pytest.param(
            "### F3 Removed",
            "### L1 Removed",
            "L1: error: this reference is on more than one heading\n1 error, 0 warnings\n",
            id="a Later item on two headings",
        ),
        pytest.param(
            "### F3 Removed",
            "### E1 Removed",
            "E1: error: this reference is on more than one heading\n1 error, 0 warnings\n",
            id="an epic on two headings",
        ),
    ],
)
def test_no_answer_is_called_not_carried_while_a_part_cannot_be_read(run, old, new, expected):
    assert run(change(LOOSE, (old, new)), LOOSE_ROWS) == (1, expected)


@pytest.mark.parametrize("mark", ["##", "####"])
def test_a_later_item_at_another_level_holds_the_warning_back_only_with_its_field(run, mark):
    old, new = "### L1 Bookings by phone\n", f"{mark} L1 Bookings by phone\n"
    near = 'line 113: warning: a heading that starts like an item: "L1 Bookings by phone"\n'
    carried = change(LOOSE, (old, f"{new}\n- Rests on: [Q1a](#p4.14)\n"))
    assert run(carried, LOOSE_ROWS) == (0, f"{near}0 errors, 1 warning\n")
    assert run(change(LOOSE, (old, new)), LOOSE_ROWS) == (0, near + NOT_CARRIED.replace("1 warning", "2 warnings"))


@pytest.mark.parametrize("epics", ["", "### E1 Removed\n\n"], ids=["none", "a removed one"])
def test_no_answer_has_to_be_carried_before_there_is_an_epic(run, epics):
    before, rest = ROOM.split("### E1 The site books a room", 1)
    room = f"{before}{epics}## Later{rest.split('## Later', 1)[1]}"
    assert run(room, change(LOOSE_ROWS, (E1_ROW, ""))) == (0, CLEAN)


def test_an_epic_that_is_done_still_carries_its_answers_and_still_asks_for_the_others(run):
    done, row = ("- State: ready", "- State: done"), ('"ready"', '"done"')
    assert run(change(ROOM, done), change(ROWS, row)) == (0, CLEAN)
    assert run(change(LOOSE, done), change(LOOSE_ROWS, row)) == (0, NOT_CARRIED)


def test_the_answers_nothing_carries_are_on_one_line_after_every_other_problem(run):
    room = change(
        LOOSE,
        ("- State: open", "- State: agreed"),
        (
            "- State: proposed\n- For:\n- Against: none\n",
            '- State: agreed\n- For:\n- Against: none\n- Yes: Ben, 9 March, rev 30: "mine"\n',
        ),
    )
    rows = change(LOOSE_ROWS, ('"open"', '"agreed"'), ('"proposed"', '"agreed"'))
    extra = '{"id": "Q7", "kind": "question", "state": "open", "again": "", "label": "Old"}'
    assert run(room, rows + extra) == (
        1,
        f"""\
Q7: error: the map has a row that the text does not call for
room: warning: agreed, but no epic or Later item rests on: Q1a, Q2a
remove: {extra}
1 error, 1 warning
""",
    )


def test_a_fault_in_who_drives_comes_before_the_answers_nothing_carries(run):
    room = with_people(("Driver: Ana", "Driver: Ana, Cal"), room=LOOSE)
    assert run(room, LOOSE_ROWS) == (
        0,
        """\
room: warning: a Driver that cannot be read: "Ana, Cal"
room: warning: agreed, but no epic or Later item rests on: Q1a
0 errors, 2 warnings
""",
    )


def test_an_epic_that_is_not_ready_may_rest_on_an_open_answer(run):
    room = change(ROOM, ("[Q1a](#p4.14)", "[Q1a](#p4.14), Q2a"), ("- State: ready", "- State: not ready"))
    rows = change(ROWS, ('"ready"', '"not ready"')) + '{"from": "Q2a", "to": "E1", "how": "rests on"}'
    assert run(room, rows) == (0, CLEAN)


E1_ON_Q1B = ("[Q1a](#p4.14)", "[Q1a](#p4.14), Q1b")
E1_ON_Q1B_ROW = '{"from": "Q1b", "to": "E1", "how": "rests on"}'
L1_ON_Q1B = ("by phone\n", "by phone\n\n- Rests on: [Q1b](#p4.16)\n")


@pytest.mark.parametrize("state", ["not ready", "building"])
def test_a_set_aside_answer_under_an_epic_that_is_not_ready_or_is_building(run, state):
    room = change(ROOM, E1_ON_Q1B, ("- State: ready", f"- State: {state}"))
    assert run(room, change(ROWS, ('"ready"', f'"{state}"')) + E1_ON_Q1B_ROW) == (
        0,
        """\
Q1b: warning: set aside, but E1 still rests on it
0 errors, 1 warning
""",
    )


@pytest.mark.parametrize(
    ("later", "expected"),
    [
        pytest.param(
            "### L1 Bookings by phone\n\n- Rests on: Q1b\n",
            "Q1b: warning: set aside, but L1 still rests on it",
            id="one",
        ),
        pytest.param(
            "### L2 A van\n\n- Rests on: Q1b\n\n### L1 Bookings by phone\n\n- Rests on: Q1a, Q1b\n",
            "Q1b: warning: set aside, but L2 and L1 still rest on it",
            id="two, in the order of the text",
        ),
    ],
)
def test_a_set_aside_answer_under_later_items(run, later, expected):
    assert run(change(ROOM, ("### L1 Bookings by phone\n", later))) == (0, f"{expected}\n0 errors, 1 warning\n")


def test_a_set_aside_answer_names_each_epic_and_later_item_in_one_warning(run):
    more = ("by phone\n", "by phone\n\n- Rests on: Q1b\n\n### L2 A van\n\n- Rests on: Q1b\n")
    room = change(ROOM, E1_ON_Q1B, UNDER_WAY, more)
    assert run(room, UNDER_WAY_ROWS + E1_ON_Q1B_ROW) == (
        0,
        """\
Q1b: warning: set aside, but E1, L1 and L2 still rest on it
0 errors, 1 warning
""",
    )


def test_a_ready_epic_on_a_set_aside_answer_has_only_its_own_warning(run):
    assert run(change(ROOM, E1_ON_Q1B), ROWS + E1_ON_Q1B_ROW) == (
        0,
        """\
E1: warning: ready, but Q1b is not agreed
0 errors, 1 warning
""",
    )


def test_a_ready_epic_is_not_named_beside_a_later_item_that_rests_on_the_same_answer(run):
    assert run(change(ROOM, E1_ON_Q1B, L1_ON_Q1B), ROWS + E1_ON_Q1B_ROW) == (
        0,
        """\
Q1b: warning: set aside, but L1 still rests on it
E1: warning: ready, but Q1b is not agreed
0 errors, 2 warnings
""",
    )


def test_a_done_epic_may_rest_on_a_set_aside_answer(run):
    room = change(ROOM, E1_ON_Q1B, ("- State: ready", "- State: done"))
    assert run(room, change(ROWS, ('"ready"', '"done"')) + E1_ON_Q1B_ROW) == (0, CLEAN)


@pytest.mark.parametrize(
    ("edit", "expected"),
    [
        pytest.param(("### L1 Bookings by phone", "### L1 Removed"), (0, CLEAN), id="a removed holder"),
        pytest.param(
            ("## Later\n", "## Later\n\n### L1 A van\n"),
            (1, "L1: error: this reference is on more than one heading\n1 error, 0 warnings\n"),
            id="a holder that stands twice",
        ),
        pytest.param(
            ("### L1 Bookings", "### L1: Bookings"),
            (
                1,
                """\
line 113: error: an item heading that cannot be read: "### L1: Bookings by phone"
1 error, 0 warnings
""",
            ),
            id="a holder that cannot be read",
        ),
        pytest.param(
            ("### F3 Removed", "### Q1b Removed"),
            (1, "Q1b: error: this reference is on more than one heading\n1 error, 0 warnings\n"),
            id="an answer that stands twice",
        ),
        pytest.param(
            ("### Q1b A diary", "### Q1b: A diary"),
            (
                1,
                """\
line 34: error: an item heading that cannot be read: "### Q1b: A diary for each branch"
1 error, 0 warnings
""",
            ),
            id="an answer that cannot be read",
        ),
    ],
)
def test_a_set_aside_answer_is_not_reported_when_it_or_its_holder_is_removed_or_unclear(run, edit, expected):
    assert run(change(ROOM, L1_ON_Q1B, edit)) == expected


def test_a_removed_item_still_named_in_for(run):
    link = '{"from": "F3", "to": "Q2a", "how": "for"}'
    assert run(change(ROOM, ("- For:\n", "- For: F3\n")), ROWS + link) == (
        0,
        """\
Q2a: warning: For names F3, which is removed
0 errors, 1 warning
""",
    )


def test_a_removed_item_in_for_is_right_beside_its_mark_and_always_in_against(run):
    room = change(ROOM, ("- For:\n- Against: none\n", "- For: F3\n- Against: F3\n- Look again: F3\n"))
    rows = change(ROWS, ('"proposed", "again": ""', '"proposed", "again": "yes"'))
    links = '{"from": "F3", "to": "Q2a", "how": "for"}, {"from": "F3", "to": "Q2a", "how": "against"}'
    assert run(room, rows + links) == (0, CLEAN)


def test_a_removed_answer_still_under_an_epic(run):
    room = change(ROOM, ("[Q1a](#p4.14)", "[Q1a](#p4.14), Q2b"), ("## What we know", "### Q2b Removed\n\n## Known"))
    assert run(room, ROWS + '{"from": "Q2b", "to": "E1", "how": "rests on"}') == (
        0,
        """\
E1: warning: Rests on names Q2b, which is removed
0 errors, 1 warning
""",
    )


def test_an_answer_of_a_removed_question(run):
    question = "### Q2 Who fixes a double booking\n\n- State: open\n- Owner: Ben\n- Affects: none\n"
    row = '{"id": "Q2", "kind": "question", "state": "open", "again": "", "label": "Who fixes a double booking"},'
    assert run(change(ROOM, (question, "### Q2 Removed\n")), change(ROWS, (row, ""))) == (
        0,
        """\
Q2a: warning: its question Q2 is removed
0 errors, 1 warning
""",
    )


def test_the_agreed_answer_of_a_removed_question(run):
    question = "### Q1 Where bookings live\n\nFour branches keep four paper diaries.\n\n"
    question += "- State: agreed\n- Owner: Ana\n- Affects: @Ben\n"
    row = '{"id": "Q1", "kind": "question", "state": "agreed", "again": "", "label": "Where bookings live"},'
    assert run(change(ROOM, (question, "### Q1 Removed\n")), change(ROWS, (row, ""))) == (
        0,
        """\
Q1a: warning: its question Q1 is removed
Q1b: warning: its question Q1 is removed
0 errors, 2 warnings
""",
    )


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("building", "E3: warning: a third epic for Ana that is not done\n0 errors, 1 warning\n"),
        ("done", "0 errors, 0 warnings\n"),
    ],
)
def test_two_epics_not_done_are_the_most_one_owner_has(run, state, expected):
    fields = "- Owner: Ana\n- Result: a list\n- Rests on: none\n- Next step: none\n"
    epics = f"### E2 Lists\n\n- State: building\n{fields}\n### E3 More lists\n\n- State: {state}\n{fields}"
    rows = f"""
      {{"id": "E2", "kind": "epic", "state": "building", "again": "", "label": "Lists"}},
      {{"id": "E3", "kind": "epic", "state": "{state}", "again": "", "label": "More lists"}}
    """
    assert run(change(ROOM, ("### L1 Bookings by phone\n", epics)), ROWS + rows) == (0, expected)


def test_a_map_label_that_differs_from_its_title(run):
    assert run(rows=change(ROWS, ("One shared diary", "One diary"))) == (
        0,
        """\
Q1a: warning: the map's label is "One diary", the title is "One shared diary"
0 errors, 1 warning
""",
    )


@pytest.mark.parametrize(
    ("title", "label"),
    [
        pytest.param("ONE SHARED DIARY FOR ALL", "ONE SHARED DIARY", id="capitals"),
        pytest.param("共有の日誌", "共有", id="wide characters"),
        pytest.param("One *shared* diary", "One shared diary", id="markdown marks"),
        pytest.param("One diary, everyone\u2019s own", "One diary, everyone's own", id="curly quotes"),
        pytest.param("One shared diary for branches", "One shared diary", id="29 characters"),
    ],
)
def test_a_map_label_that_may_differ_from_its_title(run, title, label):
    room, rows = (
        change(ROOM, ("### Q1a One shared diary", f"### Q1a {title}")),
        change(ROWS, ("One shared diary", label)),
    )
    assert run(room, rows) == (0, CLEAN)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(
            '"state": "open", "again": "", "label"',
            '"state": "agreed", "colour": "red", "again": "", "label"',
            """\
Q2: error: the map has state "agreed", the text has "open"
change: {"id": "Q2", "kind": "question", "state": "open", "colour": "red", "again": "", \
"label": "Who fixes a double booking"}
1 error, 0 warnings
""",
            id="state, and the rest of the row stays",
        ),
        pytest.param(
            '"kind": "axiom"',
            '"kind": "fact"',
            """\
A1: error: the map has kind "fact", the text has "axiom"
change: {"id": "A1", "kind": "axiom", "state": "held", "again": "", "label": "A room is booked once"}
1 error, 0 warnings
""",
            id="kind",
        ),
        pytest.param(
            '"proposed", "again": ""',
            '"proposed", "again": "yes"',
            """\
Q2a: error: the map has again "yes", the text has ""
change: {"id": "Q2a", "kind": "answer", "state": "proposed", "again": "", "label": "The branch that took it"}
1 error, 0 warnings
""",
            id="again",
        ),
        pytest.param(
            '{"id": "F1", "kind": "fact", "state": "checked", "again": "", "label": "All four have a room"},',
            "",
            """\
F1: error: the map has no row for it
add: {"id": "F1", "kind": "fact", "state": "checked", "again": "", "label": "All four branches have a reading room"}
1 error, 0 warnings
""",
            id="a missing row",
        ),
        pytest.param(
            "    ]},\n    links",
            '      ,{"id": "Q7", "kind": "question", "state": "open", "again": "", "label": "Old"}\n    ]},\n    links',
            """\
Q7: error: the map has a row that the text does not call for
remove: {"id": "Q7", "kind": "question", "state": "open", "again": "", "label": "Old"}
1 error, 0 warnings
""",
            id="an extra row",
        ),
        pytest.param(
            "    ]},\n    links",
            '      ,{"id": "F3", "kind": "fact", "state": "to find", "again": "", "label": "Old"}\n    ]},\n    links',
            """\
F3: error: the map has a row that the text does not call for
remove: {"id": "F3", "kind": "fact", "state": "to find", "again": "", "label": "Old"}
1 error, 0 warnings
""",
            id="a row for a removed item",
        ),
        pytest.param(
            '{"from": "F2", "to": "Q1b", "how": "for"},',
            "",
            """\
Q1b: error: the map has no link from F2 as "for"
add: {"from": "F2", "to": "Q1b", "how": "for"}
1 error, 0 warnings
""",
            id="a missing link",
        ),
        pytest.param(
            '{"from": "F2", "to": "Q1b", "how": "for"},',
            '{"from": "F2", "to": "Q1b", "how": "for"}, {"from": "F1", "to": "Q2a", "how": "for"},',
            """\
Q2a: error: the map has a link from F1 as "for" that the text does not
remove: {"from": "F1", "to": "Q2a", "how": "for"}
1 error, 0 warnings
""",
            id="an extra link",
        ),
        pytest.param(
            '{"from": "F2", "to": "Q1b", "how": "for"}',
            '{"from": "F2", "to": "Q1b", "how": "against", "colour": "red"}',
            """\
Q1b: error: the map links it from F2 as "against", the text as "for"
change: {"from": "F2", "to": "Q1b", "how": "for", "colour": "red"}
1 error, 0 warnings
""",
            id="a link that counts the other way",
        ),
        pytest.param(
            '{"id": "A1",',
            '{"id": "A1", "kind": "axiom", "state": "contested", "again": "", "label": "A"}, {"id": "A1",',
            """\
A1: error: the map has two different rows for it
1 error, 0 warnings
""",
            id="two different rows for one item",
        ),
        pytest.param(
            '{"from": "Q1a", "to": "E1", "how": "rests on"}',
            '{"from": "Q1a", "to": "E1", "how": "rests on"}, {"from": "Q1a", "how": "rests on"}',
            """\
map: error: a row that does not decode: "{"from": "Q1a", "how": "rests on"}"
1 error, 0 warnings
""",
            id="a link row with no end",
        ),
        pytest.param(
            '{"from": "Q1a", "to": "E1", "how": "rests on"}',
            '{"from": "Q1a", "to": "E1", "how": "rests on"}, {"to": "E1", "from": "Q1a", "how": 1}',
            """\
map: error: a row that does not decode: "{"to": "E1", "from": "Q1a", "how": 1}"
1 error, 0 warnings
""",
            id="a link row with a number",
        ),
        pytest.param(
            '{"id": "Q1", "kind"',
            '{"id": "Q1", "kind": "question", "state": ["agreed"], "again": "", "label": "x"}, {"id": "Q1", "kind"',
            """\
map: error: a row that does not decode: "{"id": "Q1", "kind": "question", "state": ["agreed"], "agai…"
1 error, 0 warnings
""",
            id="an item row with a list",
        ),
        pytest.param(
            '"label": "The site books a room"}',
            '"label": "The site books a room}',
            """\
E1: error: the map has no row for it
map: error: a row that does not decode: "{"id": "E1", "kind": "epic", "state": "ready", "again": "",…"
add: {"id": "E1", "kind": "epic", "state": "ready", "again": "", "label": "The site books a room"}
2 errors, 0 warnings
""",
            id="a row cut off",
        ),
    ],
)
def test_a_map_that_disagrees_with_the_text(run, old, new, expected):
    assert run(rows=change(ROWS, (old, new))) == (1, expected)


def test_the_map_is_not_compared_on_a_reference_used_twice(run):
    room = change(ROOM, ("### L1 Bookings by phone", "### F1 Bookings by phone"))
    row = '{"id": "F1", "kind": "fact", "state": "checked", "again": "", "label": "All four have a room"},'
    assert run(room, change(ROWS, (row, ""), ('{"from": "F1", "to": "Q1a", "how": "for"},', ""))) == (
        1,
        """\
F1: error: this reference is on more than one heading
1 error, 0 warnings
""",
    )


def test_the_map_is_compared_on_an_item_that_another_heading_only_resembles(run):
    room = change(ROOM, ("### L1 Bookings by phone", "### q2a Bookings by phone"))
    assert run(room, ROWS + '{"from": "F1", "to": "Q2a", "how": "for"}') == (
        1,
        """\
Q2a: error: the map has a link from F1 as "for" that the text does not
line 113: error: an item heading that cannot be read: "### q2a Bookings by phone"
remove: {"from": "F1", "to": "Q2a", "how": "for"}
2 errors, 0 warnings
""",
    )


@pytest.mark.parametrize("rows", ["", "<text>{'Questions'}</text>", '{"items": [], "links": []}'])
def test_a_map_with_no_rows_is_an_error_and_not_a_clean_pass(run, rows):
    assert run(rows=rows) == (
        1,
        """\
map: error: no rows found
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    "row",
    [
        "{from: 'F1', to: 'Q1b', how: 'against'}",
        "{'from': 'F1', 'to': 'Q1b', 'how': 'against'}",
        "{kind: 'fact', id: 'F9', state: 'held'}",
        '{"kind": "fact", "id": "F9", "state": "held",}',
    ],
)
def test_a_row_that_is_not_json_is_an_error(run, row):
    assert run(rows=f"{ROWS}{row}") == (
        1,
        f"""\
map: error: a row that does not decode: "{row}"
1 error, 0 warnings
""",
    )


def test_the_drawing_s_own_objects_are_not_rows(run):
    code = (
        "{id: '', row: 0} {id: 'E1', row: 0} {id: 'c1', x: 12} {id: q.id, row: 1} {from: '', to: ''} {id: `${q.id}x`}"
    )
    assert run(rows=ROWS + code) == (0, CLEAN)


def test_code_that_mostly_does_not_decode_is_given_up_with_an_error(run):
    code, printed = run(rows=ROWS + '{"a": x} ' * 1001)
    assert (code, printed) == (
        1,
        """\
map: error: too much of the code cannot be read
1 error, 0 warnings
""",
    )


def test_other_ways_to_write_the_same_rows_pass(run):
    items = [
        {"label": "Where bookings live", "id": "Q1", "kind": "question", "state": "agreed", "again": "", "q": 1},
        {"id": "Q1a", "kind": "answer", "state": "agreed", "again": "", "label": "One shared diary"},
        {"id": "Q1b", "kind": "answer", "state": "set aside", "again": "", "label": "A diary for each branch"},
        {"id": "Q2", "kind": "question", "state": "open", "again": "", "label": "Who fixes a double booking"},
        {"id": "Q2a", "kind": "answer", "state": "proposed", "again": "", "label": "The branch that took it"},
        {"id": "F1", "kind": "fact", "state": "checked", "again": "", "label": 'Rooms {all} "four" have one'},
        {"id": "F2", "kind": "fact", "state": "to find", "again": "", "label": "Two move rooms weekly"},
        {"id": "A1", "kind": "axiom", "state": "held", "again": "", "label": "A room is booked once"},
        {"id": "E1", "kind": "epic", "state": "ready", "again": "", "label": "The site books a room"},
    ]
    links = [
        {"how": "for", "to": "Q1a", "from": "F1"},
        {"from": "A1", "to": "Q1a", "how": "for"},
        {"from": "F2", "to": "Q1a", "how": "against"},
        {"from": "F2", "to": "Q1b", "how": "for"},
        {"from": "A1", "to": "Q1b", "how": "against"},
        {"from": "Q1a", "to": "E1", "how": "rests on"},
        {"from": "Q1a", "to": "E1", "how": "rests on"},
    ]
    whole = {"pub": 3, "items": [*items, items[0]], "links": links}
    assert run(rows=json.dumps(whole, indent=2)) == (0, CLEAN)


def test_a_saved_reply_is_read_for_its_code_and_says_when_a_draft_is_open(run):
    reply = json.dumps({"verdict": "allow", "value": {"code": ROWS, "draft": "{}"}}, separators=(",", ":"))
    assert run(rows=f"A notice about this doc.\n{reply}\nMore prose.") == (
        0,
        "0 errors, 0 warnings; an unpublished draft of the map is open\n",
    )


def test_a_long_reply_that_starts_with_its_notes_is_read_for_its_code(run):
    reply = json.dumps({"notesForClaude": "long", "verdict": "allow", "value": {"code": ROWS}}, separators=(",", ":"))
    assert run(rows=reply) == (0, CLEAN)


def test_what_people_wrote_is_printed_short_on_one_line_and_with_no_control_characters(run):
    room = change(ROOM, ("- State: open", "- State: \x1b[31mred\x07\u202e and then\tsome more words " + "x" * 90))
    assert run(room) == (
        1,
        """\
Q2: error: "[31mred and then some more words xxxxxxxxxxxxxxxxxxxxxxxxxx…" is not a state of this kind of item
1 error, 0 warnings
""",
    )


def test_a_name_that_waits_is_printed_with_no_control_characters(run, save):
    assert run(change(ROOM, (LAST_YES, f"{LAST_YES}- Waits on: Ben, B\x1bem\n"))) == (
        0,
        """\
Q1a: warning: Waits on names Ben, Bem, but nothing is marked look again
Q1a: warning: Waits on names Bem, who is not in Owner or Affects of Q1
0 errors, 2 warnings
""",
    )
    old, new = WAITS
    saved = save(change(ANSWERS, (old, new.replace("Ben", "B\x1ben"))))[3]
    assert "it is marked look again, and waits on Ben\n" in saved


def test_a_name_in_a_decision_is_printed_with_no_control_characters(run):
    lines = """\
- Without: Da\x1bn, decided by An\x1ba, 14 March, rev 51: "one diary"
- No: Da\x1bn, 20 March: "it breaks our rota"
"""
    room = change(ROOM, (LAST_YES, LAST_YES + lines), ("- Affects: none", "- Affects: B\x1ben, B\x1ben"))
    assert run(room, DECIDED_ROWS) == (
        0,
        """\
Q1a: warning: Without names Dan, who is not in Owner or Affects of Q1
Q1a: warning: Dan disagrees with what Ana decided, and waits for an answer
Q2: warning: Affects names Ben more than once
0 errors, 3 warnings
""",
    )


def test_a_map_row_is_printed_with_its_control_characters_escaped(run):
    row = '{"id": "F\\u001b1", "kind": "fact", "state": "held", "again": "", "label": "Caf\\u00e9\\u202e"}'
    assert run(rows=ROWS + row) == (
        1,
        """\
F1: error: the map has a row that the text does not call for
remove: {"id": "F\\u001b1", "kind": "fact", "state": "held", "again": "", "label": "Café\\u202e"}
1 error, 0 warnings
""",
    )


@pytest.mark.parametrize(
    "line",
    ["### Q9" + " " * 200_000, "- For: " + "[F1](" * 40_000, "- Yes: " + "a, rev 1" * 25_000, "```a\n" * 40_000],
)
def test_a_very_long_room_is_read_in_a_few_seconds(run, line):
    started = time.monotonic()
    code, _ = run(change(ROOM, ("- Against: none\n", f"- Against: none\n{line}\n")))
    assert code == 1
    assert time.monotonic() - started < 10


@pytest.mark.parametrize(
    "arguments",
    [
        [],
        ["room.md"],
        ["room.md", "--map", "n7.42", "--rows", "rows.txt"],
        ["room.md", "--map", "n7.42", "--records"],
        ["room.md", "--rows", "rows.txt", "--records", "Q1a"],
    ],
)
def test_one_source_of_the_map_or_the_records_is_required(capsys, arguments):
    with pytest.raises(SystemExit) as stopped:
        room_check.main(arguments)
    assert stopped.value.code == 2
    assert capsys.readouterr().out == ""


def test_a_file_that_is_missing_or_not_text_is_exit_2(tmp_path, capsys):
    room, rows, picture = tmp_path / "room.md", tmp_path / "rows.txt", tmp_path / "picture.png"
    room.write_text(ROOM, encoding="utf-8")
    picture.write_bytes(b"\x89PNG\xff")
    for arguments in ([str(room), "--rows", str(rows)], [str(picture), "--rows", str(room)]):
        assert room_check.main(arguments) == 2
        printed = capsys.readouterr()
        assert printed.out == ""
        assert printed.err.startswith("a file cannot be read: ")


@pytest.mark.parametrize("reply", ['{"verdict":"deny","reason":"access"}', '{"verdict":"allow","value":{"co'])
def test_a_saved_reply_with_no_code_is_exit_2(tmp_path, capsys, reply):
    room, rows = tmp_path / "room.md", tmp_path / "rows.txt"
    room.write_text(ROOM, encoding="utf-8")
    rows.write_text(reply, encoding="utf-8")
    assert room_check.main([str(room), "--rows", str(rows)]) == 2
    assert capsys.readouterr() == (
        "",
        "the reply holds no code for the map: read the map's code again in full, with no later call on the map; "
        "if that fails too, save the code to a file and pass --rows\n",
    )


SESSION = "11112222-3333-4444-5555-666677778888"
NODE = "n7.42"
AGAIN = (
    "read the map's code again in full, with no later call on the map; "
    "if that fails too, save the code to a file and pass --rows\n"
)
OLD_ROWS = ROWS.replace('"open"', '"agreed"')
OLD_MAP_SHOWS = """\
Q2: error: the map has state "agreed", the text has "open"
change: {"id": "Q2", "kind": "question", "state": "open", "again": "", "label": "Who fixes a double booking"}
1 error, 0 warnings
"""


def call(second: int, call_id: str, name: str, given: dict) -> dict:
    block = {"type": "tool_use", "id": call_id, "name": f"mcp__docs__{name}", "input": given}
    return {
        "type": "assistant",
        "timestamp": f"2026-03-14T10:00:{second:02}.000Z",
        "message": {"role": "assistant", "content": [block]},
    }


def shell(second: int, call_id: str, command: str) -> dict:
    row = call(second, call_id, "", {"command": command})
    row["message"]["content"][0]["name"] = "Bash"
    return row


def answer(second: int, call_id: str, content: object, is_error: bool = False) -> dict:
    block = {"type": "tool_result", "tool_use_id": call_id, "content": content, "is_error": is_error}
    return {
        "type": "user",
        "timestamp": f"2026-03-14T10:00:{second:02}.000Z",
        "message": {"role": "user", "content": [block]},
    }


def reply(rows: str = ROWS, **value: str) -> str:
    return json.dumps({"verdict": "allow", "value": {"code": rows, **value}, "frame": 1}, separators=(",", ":"))


def read(second: int, call_id: str, content: object, is_error: bool = False) -> list[dict]:
    given = {"ref": {"object": "node", "id": NODE}, "engine": "widget"}
    return [call(second, call_id, "read", given), answer(second + 1, call_id, content, is_error)]


def write(second: int, call_id: str, content: object, is_error: bool = False) -> list[dict]:
    given = {"batch": [{"op": "update", "ref": {"object": "node", "id": NODE}}]}
    return [call(second, call_id, "batch", given), answer(second + 1, call_id, content, is_error)]


@pytest.fixture
def run_map(tmp_path, capsys, monkeypatch):
    """Run the command with `--map` over hand-written transcripts: the exit code, stdout and stderr."""
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", SESSION)
    project = tmp_path / "config" / "projects" / "library"

    def run_check(main: list[dict | str] | None, agent: list[dict | str] | None = None) -> tuple[int, str, str]:
        for path, rows in (
            (project / f"{SESSION}.jsonl", main),
            (project / SESSION / "subagents" / "agent-a1.jsonl", agent),
        ):
            if rows is not None:
                path.parent.mkdir(parents=True, exist_ok=True)
                lines = [row if isinstance(row, str) else json.dumps(row) for row in rows]
                path.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
        room = tmp_path / "room.md"
        room.write_text(ROOM, encoding="utf-8")
        code = room_check.main([str(room), "--map", NODE])
        return code, *capsys.readouterr()

    return run_check


def part(text: str) -> dict:
    return {"type": "text", "text": text}


@pytest.mark.parametrize(
    "content",
    [
        pytest.param(reply(), id="a string"),
        pytest.param([part(reply())], id="one part"),
        pytest.param([part("Other people wrote in this doc."), part(reply())], id="a notice part and a JSON part"),
        pytest.param([part("Other people wrote in this doc.\n" + reply())], id="a notice line and JSON in one part"),
        pytest.param([part(reply() + "\nRead the guide before you edit.")], id="prose after the JSON"),
    ],
)
def test_the_reply_is_read_in_every_shape_it_comes_in(run_map, content):
    assert run_map(read(1, "r1", content)) == (0, CLEAN, "")


def test_the_newest_read_wins(run_map):
    assert run_map([*read(1, "r1", reply(OLD_ROWS)), *read(5, "r2", reply())]) == (0, CLEAN, "")
    assert run_map([*read(1, "r1", reply()), *read(5, "r2", reply(OLD_ROWS))]) == (1, OLD_MAP_SHOWS, "")


def test_a_read_by_an_agent_counts_by_its_time(run_map):
    sidechain = [{**row, "isSidechain": True} for row in read(5, "r2", reply())]
    assert run_map(read(1, "r1", reply(OLD_ROWS)), sidechain) == (0, CLEAN, "")
    assert run_map(read(8, "r3", reply(OLD_ROWS)), sidechain) == (1, OLD_MAP_SHOWS, "")


def test_a_call_repeated_in_an_agent_s_transcript_keeps_its_first_time(run_map):
    copied = [{**row, "timestamp": "2026-03-14T10:00:30.000Z"} for row in read(1, "r1", reply(OLD_ROWS))]
    assert run_map([*read(1, "r1", reply(OLD_ROWS)), *read(5, "r2", reply())], copied) == (0, CLEAN, "")


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param([*read(1, "r1", reply()), *write(5, "w1", '{"verdict":"allow"}')], id="a later write"),
        pytest.param([*read(1, "r1", reply()), *write(5, "w1", "Timed out", True)], id="a later write that failed"),
        pytest.param([write(1, "w1", "")[0], *read(5, "r1", reply())], id="an earlier write with no reply"),
        pytest.param(
            [
                write(1, "w1", "")[0],
                read(1, "r1", "")[0],
                answer(2, "w1", '{"verdict":"allow"}'),
                answer(3, "r1", reply()),
            ],
            id="a write and a read called together",
        ),
        pytest.param(
            [*read(1, "r1", reply()), call(5, "x1", "move", {"to": f"under {NODE}"}), answer(6, "x1", "done")],
            id="any other call that names the map",
        ),
    ],
)
def test_a_write_the_read_may_have_missed_is_exit_2(run_map, rows):
    assert run_map(rows) == (2, "", f"the map may have changed since it was read: {AGAIN}")


def test_a_write_by_an_agent_after_the_read_is_exit_2(run_map):
    assert run_map(read(1, "r1", reply()), write(5, "w1", '{"verdict":"allow"}')) == (
        2,
        "",
        f"the map may have changed since it was read: {AGAIN}",
    )


@pytest.mark.parametrize(
    "rows",
    [
        pytest.param(
            write(5, "w1", 'Other people wrote here.\n{"verdict":"deny","reason":"guard"}', True), id="refused"
        ),
        pytest.param([call(5, "q1", "query", {"under": NODE}), answer(6, "q1", "[]")], id="a comment query"),
        pytest.param([call(5, "e1", "export", {"id": NODE})], id="an export"),
        pytest.param([call(5, "g1", "guide", {"items": [NODE]})], id="a guide"),
        pytest.param([call(5, "w1", "batch", {"batch": [{"ref": {"id": "n7.9"}}]})], id="a write to something else"),
        pytest.param([shell(5, "b1", f"echo {NODE}")], id="a shell command"),
        pytest.param(
            [
                call(5, "p1", "read", {"ref": {"object": "node", "id": NODE}, "payload": {"kind": "screenshot"}}),
                answer(6, "p1", [{"type": "image"}]),
            ],
            id="a picture",
        ),
        pytest.param([call(5, "r9", "read", {"ref": {"id": "n7.9"}, "near": NODE})], id="another node"),
        pytest.param([{**write(5, "w1", "")[0], "type": "summary"}], id="a record that is no call"),
        pytest.param(["{torn", "[]", ""], id="a broken line about something else"),
    ],
)
def test_what_does_not_make_a_read_out_of_date(run_map, rows):
    assert run_map([*read(1, "r1", reply()), *rows]) == (0, CLEAN, "")


def test_a_write_answered_before_the_read_is_in_it(run_map):
    assert run_map([*write(1, "w1", '{"verdict":"allow"}'), *read(5, "r1", reply())]) == (0, CLEAN, "")


@pytest.mark.parametrize(
    ("newest", "expected"),
    [
        pytest.param(read(5, "r2", "Not found", True), "the newest read of the map failed: ", id="an error"),
        pytest.param(read(5, "r2", reply(), True), "the newest read of the map failed: ", id="an error with a code"),
        pytest.param(read(5, "r2", "Nothing here"), "the newest read of the map failed: ", id="no JSON"),
        pytest.param(
            read(5, "r2", '{"verdict":"allow","value":{}}'), "the reply holds no code for the map: ", id="no code"
        ),
        pytest.param(read(5, "r2", "")[:1], "the newest read of the map has no reply: ", id="no reply"),
    ],
)
def test_a_newest_read_that_failed_does_not_fall_back_to_an_older_one(run_map, newest, expected):
    assert run_map([*read(1, "r1", reply()), *newest]) == (2, "", expected + AGAIN)


def test_a_broken_line_that_names_the_map_matters_only_after_the_read(run_map):
    torn = f'{{"type": "assistant", "message": "{NODE}'
    assert run_map([torn, *read(1, "r1", reply())]) == (0, CLEAN, "")
    expected = (2, "", f"a later line that names the map cannot be read: {AGAIN}")
    assert run_map([*read(1, "r1", reply()), torn]) == expected
    assert run_map(read(1, "r1", reply()), [torn]) == expected


def test_an_open_draft_is_named_and_not_compared(run_map):
    assert run_map(read(1, "r1", reply(draft=OLD_ROWS))) == (
        0,
        "0 errors, 0 warnings; an unpublished draft of the map is open\n",
        "",
    )


def test_a_long_reply_saved_to_a_file_is_exit_2_and_names_the_way_on(run_map):
    saved = "<persisted-output>\nOutput too large. Full output saved to: /saved/reply.txt\n\nPreview:\n" + reply()[:40]
    assert run_map(read(1, "r1", saved)) == (
        2,
        "",
        "the reply was too long and was saved to a file: pass that file with --rows\n",
    )
    stale = [*read(1, "r1", saved), *write(5, "w1", '{"verdict":"allow"}')]
    assert run_map(stale) == (2, "", f"the map may have changed since it was read: {AGAIN}")


@pytest.mark.parametrize("rows", [[], [call(1, "p1", "read", {"ref": {"object": "project", "id": "library"}})]])
def test_no_read_of_the_map_is_exit_2(run_map, rows):
    assert run_map(rows) == (2, "", f"this session has no read of the map: {AGAIN}")


def test_no_session_no_transcript_and_two_transcripts_are_exit_2_with_no_path(run_map, monkeypatch, tmp_path):
    pass_rows = "save the map's code to a file and pass --rows\n"
    unfound = (2, "", f"this session's transcript cannot be found or read: {pass_rows}")
    assert run_map(None) == unfound
    other = tmp_path / "config" / "projects" / "other"
    other.mkdir(parents=True)
    (other / f"{SESSION}.jsonl").write_text("", encoding="utf-8")
    assert run_map(read(1, "r1", reply())) == unfound
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID")
    assert run_map(None) == (2, "", f"CLAUDE_CODE_SESSION_ID is not set: {pass_rows}")


def test_a_transcript_folder_that_cannot_be_listed_is_exit_2(run_map, monkeypatch):
    def discover(main: Path, warnings: list[str]) -> list[Path]:
        warnings.append("/private/folder: Permission denied")
        return [main]

    monkeypatch.setattr(room_check.usage, "discover_transcripts", discover)
    assert run_map(read(1, "r1", reply())) == (
        2,
        "",
        "part of this session's transcripts cannot be read: save the map's code to a file and pass --rows\n",
    )


Q1 = {
    "ref": "Q1",
    "kind": "question",
    "title": "Where the list of tools lives",
    "state": "agreed",
    "owner": "Ana",
    "removed": False,
    "references": {},
    "text": """\
Three branches keep three lists.

- State: agreed
- Owner: Ana
- Affects: Ben

The lists are on paper.""",
    "problems": [],
}
Q1A: dict[str, Any] = {
    "ref": "Q1a",
    "kind": "answer",
    "title": "One shared list",
    "state": "agreed",
    "removed": False,
    "references": {"for": ["F1", "A1"], "against": ["F2"], "look again": []},
    "yes": [{"name": "Ana", "date": "12 March", "rev": 41}, {"name": "Ben", "date": "13 March", "rev": 44}],
    "waits_on": [],
    "without": [],
    "no": [],
    "text": """\
Every branch writes in the same list. It replaces [Q1b](#t2.16).

- State: agreed
- For: [F1](#t2.11), [A1](#t2.12)
- Against: [F2](#t2.13)
- Yes: Ana, 12 March, rev 41: "one list is fine"
- Yes: Ben, 13 March, rev 44: “yes, we stop keeping ours”

One list means one place to correct a mistake.""",
    "problems": [],
    "doubts": [],
}
F1 = {
    "ref": "F1",
    "kind": "fact",
    "title": "All three branches have a screen",
    "state": "checked",
    "removed": False,
    "references": {},
    "text": """\
Two are at the desk.

- State: checked
- Source: the branch list, 10 March

The third is in the hall.""",
    "problems": [],
}
F2 = {
    "ref": "F2",
    "kind": "fact",
    "title": "One branch changes its tools every week",
    "state": "to find",
    "removed": False,
    "references": {},
    "text": "- State: to find",
    "problems": [],
}
A1 = {
    "ref": "A1",
    "kind": "axiom",
    "title": "A tool is listed once",
    "state": "held",
    "removed": False,
    "references": {},
    "text": "- State: held",
    "problems": [],
}
E1: dict[str, Any] = {
    "ref": "E1",
    "kind": "epic",
    "title": "The site lends a tool",
    "state": "ready",
    "owner": "Ana",
    "removed": False,
    "references": {"rests on": ["Q1a"], "next step": ["E1a"]},
    "text": """\
One page lends every tool.

- State: ready
- Owner: Ana
- Result: a loan shows in the list within a minute
- Rests on: [Q1a](#t2.14)
- Next step: [E1a](#t2.15)

Ana, 13 March: "yes, I will own E1\"""",
    "problems": [],
}
E1A = {
    "ref": "E1a",
    "kind": "step",
    "title": "Read the list",
    "state": "",
    "removed": False,
    "references": {},
    "text": "",
    "problems": [],
}
E1B = E1A | {"ref": "E1b", "title": "Write to the list"}
# A room with Q1b still proposed, or agreed too: the check says this of Q1.
UNSETTLED = "Q1: agreed, but not with exactly one agreed answer and every other set aside"
TWICE = "this reference is on more than one heading"


@pytest.fixture
def records(tmp_path, capsys):
    """Run `--records` on a room; the JSON object it printed."""

    def read(*asked: str, room: str = ANSWERS) -> dict:
        room_file = tmp_path / "room.md"
        room_file.write_bytes(room.encode())
        assert room_check.main([str(room_file), "--records", *asked]) == 0
        printed = capsys.readouterr()
        assert printed.err == ""
        return json.loads(printed.out)

    return read


def test_the_example_in_the_form_gives_the_record_of_an_agreed_answer(records):
    example = (FORM / "item-form.md").read_text(encoding="utf-8").split("```markdown\n", 1)[1].split("\n```", 1)[0]
    printed = records("Q1a", room=example)
    assert [record["ref"] for record in printed["items"]] == ["Q1", "Q1a", "F1", "F2", "A1"]
    assert printed["items"][1] == {
        "ref": "Q1a",
        "kind": "answer",
        "title": "One shared calendar",
        "state": "agreed",
        "removed": False,
        "references": {"for": ["F1", "A1"], "against": ["F2"], "look again": []},
        "yes": [{"name": "Ana", "date": "12 March", "rev": 41}, {"name": "Ben", "date": "13 March", "rev": 44}],
        "waits_on": [],
        "without": [],
        "no": [],
        "text": """\
Every branch edits the same calendar, and the site reads it. The cost: each branch gives up its own list.

- State: agreed
- For: [F1](#k7.12), [A1](#k7.30)
- Against: [F2](#k7.18)
- Yes: Ana, 12 March, rev 41: "one calendar is fine, we stop keeping our own"
- Yes: Ben, 13 March, rev 44: "yes, one calendar works for us\"""",
        "problems": [],
        "doubts": [],
    }


@pytest.mark.parametrize(
    ("asked", "since", "items"),
    [
        pytest.param(["Q1a"], 41, [Q1, Q1A, F1, F2, A1], id="an answer brings its question and both its lists"),
        pytest.param(["E1"], 41, [Q1, Q1A, F1, F2, A1, E1, E1A, E1B], id="an epic brings its steps and its answers"),
        pytest.param(["Q1"], None, [Q1], id="a question brings nothing"),
        pytest.param(["E1b", "F1", "E1b"], None, [F1, E1B], id="in document order, each once"),
        pytest.param(["Q1a", "F9"], 41, [Q1, Q1A, F1, F2, A1, "F9"], id="one with no heading comes last"),
        pytest.param(["L7", "Q1", "Q4b", "E3"], None, [Q1, "L7", "Q4b", "E3"], id="those with none in the order named"),
    ],
)
def test_the_items_asked_for_come_with_what_they_rest_on(records, asked, since, items):
    kinds = {"F9": "fact", "L7": "later item", "Q4b": "answer", "E3": "epic"}
    whole = [
        {"ref": item, "kind": kinds[item], "doubts": ["the room has no such item"]} if isinstance(item, str) else item
        for item in items
    ]
    assert records(*asked) == {"checked_to": 46, "since": since, "items": whole}


def test_with_no_reference_every_item_is_there_without_its_text(records):
    room = change(ANSWERS, ("- Next step: [E1a](#t2.15)", "- Next step: E1c"))
    assert records(room=room) == {
        "checked_to": 46,
        "since": 41,
        "items": [
            {
                "ref": "Q1",
                "kind": "question",
                "title": "Where the list of tools lives",
                "state": "agreed",
                "owner": "Ana",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "Q1a",
                "kind": "answer",
                "title": "One shared list",
                "state": "agreed",
                "removed": False,
                "references": {"for": ["F1", "A1"], "against": ["F2"], "look again": []},
                "yes": [{"name": "Ana", "date": "12 March", "rev": 41}, {"name": "Ben", "date": "13 March", "rev": 44}],
                "waits_on": [],
                "without": [],
                "no": [],
                "problems": [],
                "doubts": [],
            },
            {
                "ref": "Q1b",
                "kind": "answer",
                "title": "A list for each branch",
                "state": "set aside",
                "removed": False,
                "references": {"for": ["F2"], "against": ["A1"], "look again": []},
                "yes": [],
                "waits_on": [],
                "without": [],
                "no": [],
                "problems": [],
                "doubts": ["its state is set aside, not agreed"],
            },
            {
                "ref": "F1",
                "kind": "fact",
                "title": "All three branches have a screen",
                "state": "checked",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "F2",
                "kind": "fact",
                "title": "One branch changes its tools every week",
                "state": "to find",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "F3",
                "kind": "fact",
                "title": "Removed",
                "state": "",
                "removed": True,
                "references": {},
                "problems": [],
            },
            {
                "ref": "A1",
                "kind": "axiom",
                "title": "A tool is listed once",
                "state": "held",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "W1",
                "kind": "word",
                "title": "Branch",
                "state": "",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "E1",
                "kind": "epic",
                "title": "The site lends a tool",
                "state": "ready",
                "owner": "Ana",
                "removed": False,
                "references": {"rests on": ["Q1a"], "next step": ["E1c"]},
                "problems": ["E1: Next step names E1c, which no heading has"],
            },
            {
                "ref": "E1a",
                "kind": "step",
                "title": "Read the list",
                "state": "",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {
                "ref": "E1b",
                "kind": "step",
                "title": "Write to the list",
                "state": "",
                "removed": False,
                "references": {},
                "problems": [],
            },
            {"ref": "E1c", "kind": "step", "doubts": ["the room has no such item"]},
        ],
    }


def test_the_text_of_an_item_is_as_written_and_ends_at_the_next_item_or_group(records):
    old = "- State: to find\n"
    new = "- State: to find\n\n#### Why\n\n  - a note\n\n~~~\n### F8 No\n\n~~~\n \n"
    printed = records("W1", "F2", room=change(ANSWERS, (old, new)))
    assert [record["text"] for record in printed["items"]] == [
        "- State: to find\n\n#### Why\n\n  - a note\n\n~~~\n### F8 No\n\n~~~",
        "A building that lends tools.\n\n```text\n### F9 Not an item\n```",
    ]


@pytest.mark.parametrize(
    ("edit", "checked_to", "since"),
    [
        pytest.param(("rev 41", "rev 45"), 46, 44, id="the lowest yes, not the first"),
        pytest.param(("rev 46", "rev 40"), 40, 40, id="Checked to when it is lower"),
        pytest.param(("Checked to: rev 46\n\n", ""), None, 41, id="the yes when there is no Checked to"),
    ],
)
def test_since_is_the_lowest_rev_printed(records, edit, checked_to, since):
    printed = records("Q1a", room=change(ANSWERS, edit))
    assert (printed["checked_to"], printed["since"]) == (checked_to, since)


def in_answer(old: str, new: str, **fields: object) -> tuple[tuple[str, str], dict]:
    """An edit of the lines under Q1a, and Q1a's record with the edited text and `fields`."""
    return (old, new), Q1A | {"text": change(Q1A["text"], (old, new))} | fields


REOPENED = ("agreed\n- Owner: Ana\n- Affects", "open\n- Owner: Ana\n- Affects")
PROPOSED, PROPOSED_Q1A = in_answer(
    "- State: agreed\n- For",
    "- State: proposed\n- For",
    state="proposed",
    doubts=["its state is proposed, not agreed", UNSETTLED],
)
NO_STATE, NO_STATE_Q1A = in_answer(
    "- State: agreed\n- For",
    "- For",
    state="",
    problems=["Q1a: State is missing"],
    doubts=["Q1a: State is missing", UNSETTLED],
)
MARKED, MARKED_Q1A = in_answer(
    "ours”\n",
    "ours”\n- Look again: F2\n",
    references={"for": ["F1", "A1"], "against": ["F2"], "look again": ["F2"]},
    problems=["Q1a: marked look again, but Waits on names nobody"],
    doubts=["it is marked look again"],
)
WAITS, WAITS_Q1A = in_answer(
    "ours”\n",
    "ours”\n- Look again: F2\n- Waits on: Ben\n",
    references={"for": ["F1", "A1"], "against": ["F2"], "look again": ["F2"]},
    waits_on=["Ben"],
    doubts=["it is marked look again, and waits on Ben"],
)
WAITS_ON_CARA, WAITS_ON_CARA_Q1A = in_answer(
    "ours”\n",
    "ours”\n- Look again: F2\n- Waits on: @Ben, Cara\n",
    references={"for": ["F1", "A1"], "against": ["F2"], "look again": ["F2"]},
    waits_on=["Ben", "Cara"],
    problems=["Q1a: Waits on names Cara, who is not in Owner or Affects of Q1"],
    doubts=["it is marked look again, and waits on Ben, Cara"],
)
NO_MARK, NO_MARK_Q1A = in_answer(
    "ours”\n",
    "ours”\n- Waits on: Ana, Ben\n",
    waits_on=["Ana", "Ben"],
    problems=["Q1a: Waits on names Ana, Ben, but nothing is marked look again"],
    doubts=["it waits on Ana, Ben to look again"],
)
NAMES_F9, NAMES_F9_Q1A = in_answer(
    "[F1](#t2.11)",
    "F9",
    references={"for": ["F9", "A1"], "against": ["F2"], "look again": []},
    problems=["Q1a: For names F9, which no heading has"],
    doubts=["Q1a: For names F9, which no heading has"],
)
NO_BEN, NO_BEN_Q1A = in_answer(
    "- Yes: Ben, 13 March, rev 44: “yes, we stop keeping ours”\n",
    "",
    yes=[{"name": "Ana", "date": "12 March", "rev": 41}],
    problems=["Q1a: agreed without a Yes from Ben"],
    doubts=["Q1a: agreed without a Yes from Ben"],
)
TWO_Q1C = """\
### Q1c A list on paper only

- State: proposed
- For: F1
- Against: none

### Q1c A list on the phone

- State: agreed
- For: F1
- Against: none
- Yes: Ana, 20 March, rev 60: "this one now"
- Yes: Ben, 20 March, rev 61: "this one now"

"""
OPEN_FENCE, OPEN_FENCE_Q1A = in_answer(
    "One list means",
    "~~~\nOne list means",
    problems=["line 27: a code fence that is never closed"],
    doubts=["line 27: a code fence that is never closed"],
)


@pytest.mark.parametrize(
    ("edit", "items"),
    [
        pytest.param(
            ("### Q1a One shared list", "### Q1a Removed"),
            [
                Q1 | {"problems": [UNSETTLED]},
                Q1A
                | {
                    "title": "Removed",
                    "state": "",
                    "removed": True,
                    "references": {"for": [], "against": [], "look again": []},
                    "yes": [],
                    "doubts": ["it is removed", UNSETTLED],
                },
            ],
            id="it is removed",
        ),
        pytest.param(PROPOSED, [Q1 | {"problems": [UNSETTLED]}, PROPOSED_Q1A, F1, F2, A1], id="it is not agreed"),
        pytest.param(NO_STATE, [Q1 | {"problems": [UNSETTLED]}, NO_STATE_Q1A, F1, F2, A1], id="it has no state"),
        pytest.param(MARKED, [Q1, MARKED_Q1A, F1, F2, A1], id="it is marked look again, with no names"),
        pytest.param(WAITS, [Q1, WAITS_Q1A, F1, F2, A1], id="it is marked look again and waits on one"),
        pytest.param(WAITS_ON_CARA, [Q1, WAITS_ON_CARA_Q1A, F1, F2, A1], id="it waits on one who left too"),
        pytest.param(NO_MARK, [Q1, NO_MARK_Q1A, F1, F2, A1], id="it waits on two with no mark"),
        pytest.param(
            ("### Q1a One", "### Q1a: One"),
            [{"ref": "Q1a", "kind": "answer", "doubts": ["its heading cannot be read"]}],
            id="its heading cannot be read",
        ),
        pytest.param(
            ("## What we know", "### q1a An older list\n\n## What we know"),
            [Q1, Q1A | {"doubts": ["a heading of Q1a cannot be read"]}, F1, F2, A1],
            id="a second heading of it cannot be read",
        ),
        pytest.param(
            ("### Q1 Where", "### Q1: Where"),
            [
                Q1A | {"doubts": ["a heading of Q1 cannot be read"]},
                F1,
                F2,
                A1,
                {"ref": "Q1", "kind": "question", "doubts": ["its heading cannot be read"]},
            ],
            id="its question's heading cannot be read",
        ),
        pytest.param(
            ("### F1 All", "### F1: All"),
            [
                Q1,
                Q1A | {"doubts": ["a heading of F1 cannot be read"]},
                F2,
                A1,
                {"ref": "F1", "kind": "fact", "doubts": ["its heading cannot be read"]},
            ],
            id="the heading of an item in For cannot be read",
        ),
        pytest.param(
            ("### Q1a One shared list", "### Q5a One shared list"),
            [{"ref": "Q1a", "kind": "answer", "doubts": ["the room has no such item"]}],
            id="it is missing",
        ),
        pytest.param(
            ("### Q1 Where", "### W2 Where"),
            [
                Q1A
                | {
                    "problems": ["Q1a: its question Q1 has no heading"],
                    "doubts": ["Q1a: its question Q1 has no heading"],
                },
                F1,
                F2,
                A1,
                {"ref": "Q1", "kind": "question", "doubts": ["the room has no such item"]},
            ],
            id="its question is missing",
        ),
        pytest.param(
            NAMES_F9,
            [Q1, NAMES_F9_Q1A, F2, A1, {"ref": "F9", "kind": "fact", "doubts": ["the room has no such item"]}],
            id="an item in For is missing",
        ),
        pytest.param(
            ("### F3 Removed", "### Q1a Removed"),
            [
                Q1,
                Q1A | {"problems": [f"Q1a: {TWICE}"], "doubts": [f"Q1a: {TWICE}"]},
                F1,
                F2,
                Q1A
                | {
                    "title": "Removed",
                    "state": "",
                    "removed": True,
                    "references": {"for": [], "against": [], "look again": []},
                    "yes": [],
                    "text": "",
                    "problems": [f"Q1a: {TWICE}"],
                    "doubts": ["it is removed", f"Q1a: {TWICE}"],
                },
                A1,
            ],
            id="its heading stands twice",
        ),
        pytest.param(
            ("### F3 Removed", "### Q1 Removed"),
            [
                Q1 | {"problems": [f"Q1: {TWICE}"]},
                Q1A | {"doubts": [f"Q1: {TWICE}"]},
                F1,
                F2,
                Q1
                | {"title": "Removed", "state": "", "owner": "", "removed": True, "text": ""}
                | {"problems": [f"Q1: {TWICE}"]},
                A1,
            ],
            id="its question's heading stands twice",
        ),
        pytest.param(
            ("### F3 Removed", "### F1 Removed"),
            [
                Q1,
                Q1A | {"doubts": [f"F1: {TWICE}"]},
                F1 | {"problems": [f"F1: {TWICE}"]},
                F2,
                F1 | {"title": "Removed", "state": "", "removed": True, "text": "", "problems": [f"F1: {TWICE}"]},
                A1,
            ],
            id="the heading of an item in For stands twice",
        ),
        pytest.param(NO_BEN, [Q1, NO_BEN_Q1A, F1, F2, A1], id="a problem on it"),
        pytest.param(
            REOPENED,
            [
                Q1
                | {
                    "state": "open",
                    "text": """\
Three branches keep three lists.

- State: open
- Owner: Ana
- Affects: Ben

The lists are on paper.""",
                    "problems": ["Q1: open, but it has an agreed answer"],
                },
                Q1A | {"doubts": ["Q1: open, but it has an agreed answer"]},
                F1,
                F2,
                A1,
            ],
            id="a problem on its question",
        ),
        pytest.param(
            ("- Source: the branch list, 10 March\n", ""),
            [
                Q1,
                Q1A | {"doubts": ["F1: Source is missing"]},
                F1
                | {
                    "text": "Two are at the desk.\n\n- State: checked\n\nThe third is in the hall.",
                    "problems": ["F1: Source is missing"],
                },
                F2,
                A1,
            ],
            id="a problem on an item in For",
        ),
        pytest.param(
            ("- State: held", "- State: contested"),
            [
                Q1,
                Q1A
                | {
                    "problems": ["Q1a: agreed, but A1 is contested"],
                    "doubts": ["Q1a: agreed, but A1 is contested"],
                },
                F1,
                F2,
                A1 | {"state": "contested", "text": "- State: contested"},
            ],
            id="its axiom is contested",
        ),
        pytest.param(OPEN_FENCE, [Q1, OPEN_FENCE_Q1A, F1, F2, A1], id="a line in it"),
        pytest.param(
            ("The lists are on paper.", "~~~"),
            [
                Q1
                | {
                    "text": """\
Three branches keep three lists.

- State: agreed
- Owner: Ana
- Affects: Ben

~~~""",
                    "problems": ["line 15: a code fence that is never closed"],
                },
                Q1A | {"doubts": ["line 15: a code fence that is never closed"]},
                F1,
                F2,
                A1,
            ],
            id="a line in its question",
        ),
        pytest.param(
            ("The third is in the hall.", "#### F1 notes"),
            [
                Q1,
                Q1A | {"doubts": ['line 44: a heading that starts like an item: "F1 notes"']},
                F1
                | {
                    "text": """\
Two are at the desk.

- State: checked
- Source: the branch list, 10 March

#### F1 notes""",
                    "problems": ['line 44: a heading that starts like an item: "F1 notes"'],
                },
                F2,
                A1,
            ],
            id="a line in an item in For",
        ),
        pytest.param(
            ("[A1](#t2.12)\n\n", '[A1](#t2.12)\n- Yes: Ana, 20 March, rev 60: "a list each"\n\n'),
            [Q1, Q1A | {"doubts": ["Q1b: a second Yes from Ana under Q1"]}, F1, F2, A1],
            id="a later yes on another answer",
        ),
        pytest.param(
            ("- State: set aside", "- State: agreed"),
            [Q1 | {"problems": [UNSETTLED]}, Q1A | {"doubts": [UNSETTLED]}, F1, F2, A1],
            id="another agreed answer",
        ),
        pytest.param(
            ("## What we know", f"{TWO_Q1C}## What we know"),
            [Q1, Q1A | {"doubts": ["Q1 has more than one agreed answer"]}, F1, F2, A1],
            id="another agreed answer whose reference stands twice",
        ),
    ],
)
def test_each_doubt_of_an_agreed_answer(records, edit, items):
    revs = [yes["rev"] for item in items for yes in item.get("yes", [])]
    since = 41 if revs else None
    assert records("Q1a", room=change(ANSWERS, edit)) == {"checked_to": 46, "since": since, "items": items}


def test_a_lost_checked_to_is_a_doubt_on_every_answer(records):
    doubts = ["the room has no readable Checked to line"]
    assert records("Q1a", room=change(ANSWERS, ("Checked to: rev 46\n", ""))) == {
        "checked_to": None,
        "since": 41,
        "items": [Q1, Q1A | {"doubts": doubts}, F1, F2, A1],
    }


NO_AGAINST, NO_AGAINST_Q1A = in_answer(
    "- Against: [F2](#t2.13)\n",
    "",
    references={"for": ["F1", "A1"], "against": [], "look again": []},
    problems=["Q1a: Against is missing"],
)
EMPTY_AGAINST, EMPTY_AGAINST_Q1A = in_answer(
    "- Against: [F2](#t2.13)", "- Against:", references={"for": ["F1", "A1"], "against": [], "look again": []}
)


@pytest.mark.parametrize(
    ("edit", "items"),
    [
        pytest.param(
            ("- State: set aside", "- State: proposed"),
            [Q1 | {"problems": [UNSETTLED]}, Q1A, F1, F2, A1],
            id="a new idea beside the agreed answer",
        ),
        pytest.param(("### Q1b A list", "### Q1b: A list"), [Q1, Q1A, F1, F2, A1], id="a heading below it"),
        pytest.param(NO_AGAINST, [Q1, NO_AGAINST_Q1A, F1, A1], id="a missing Against"),
        pytest.param(EMPTY_AGAINST, [Q1, EMPTY_AGAINST_Q1A, F1, A1], id="an empty Against"),
        pytest.param(
            ("- Against: [A1](#t2.12)", "- Against: [A1](#t9.99)"),
            [Q1, Q1A, F1, F2, A1 | {"problems": ["A1: linked to two different headings"]}],
            id="two headings for one reference",
        ),
        pytest.param(
            ("[Q1a](#t2.14)", "[Q1a](#t2.13)"),
            [Q1, Q1A | {"problems": ["Q1a: linked to the same heading as F2"]}, F1, F2, A1],
            id="one heading for two references",
        ),
        pytest.param(
            ("- State: to find", "- State: guessed"),
            [
                Q1,
                Q1A,
                F1,
                F2
                | {
                    "state": "",
                    "text": "- State: guessed",
                    "problems": ['F2: "guessed" is not a state of this kind of item'],
                },
                A1,
            ],
            id="a problem on an item in Against",
        ),
        pytest.param(
            ("A building that lends tools.", "#### W1 notes"), [Q1, Q1A, F1, F2, A1], id="a line elsewhere in the room"
        ),
    ],
)
def test_what_is_no_doubt(records, edit, items):
    assert records("Q1a", room=change(ANSWERS, edit)) == {"checked_to": 46, "since": 41, "items": items}


BEN_SAID_YES = "- Yes: Ben, 13 March, rev 44: “yes, we stop keeping ours”\n"
ANA_DECIDED = '- Without: Ben, decided by Ana, 14 March, rev 40: "I decide: one list"\n'
IN_WITHOUT = {"name": "Ben", "decided_by": "Ana", "date": "14 March", "rev": 40}
ANA_YES = {"name": "Ana", "date": "12 March", "rev": 41}


@pytest.mark.parametrize(
    ("new", "since", "fields"),
    [
        pytest.param(ANA_DECIDED, 40, {"without": [IN_WITHOUT]}, id="decided"),
        pytest.param(
            f'{ANA_DECIDED}- No: Ben, 20 March: "it breaks our rota"\n',
            40,
            {
                "without": [IN_WITHOUT],
                "no": [{"name": "Ben", "date": "20 March"}],
                "problems": ["Q1a: Ben disagrees with what Ana decided, and waits for an answer"],
            },
            id="with a no",
        ),
        pytest.param(
            '- Yes: Ben, 22 March, rev 45: "fine, one list"\n',
            41,
            {"yes": [ANA_YES, {"name": "Ben", "date": "22 March", "rev": 45}]},
            id="a yes in its place",
        ),
        pytest.param(
            '- Without: Ben, decided by Ana, 14 March: "I decide"\n',
            41,
            {
                "problems": [
                    "Q1a: agreed without a Yes from Ben",
                    'Q1a: a Without that cannot be read: "Ben, decided by Ana, 14 March: "I decide""',
                ],
                "doubts": ["Q1a: agreed without a Yes from Ben"],
            },
            id="one that cannot be read",
        ),
    ],
)
def test_the_record_of_a_decided_answer(records, new, since, fields):
    edit, answer = in_answer(BEN_SAID_YES, new, **{"yes": [ANA_YES]} | fields)
    assert records("Q1a", room=change(ANSWERS, edit)) == {
        "checked_to": 46,
        "since": since,
        "items": [Q1, answer, F1, F2, A1],
    }


ANA_SAID_YES = '- Yes: Ana, 12 March, rev 41: "one list is fine"\n'
DAN_DECIDED = """\
- Without: Ana, decided by Dan, 14 March, rev 45: "I decide: one list"
- Without: Ben, decided by Dan, 14 March, rev 45: "I decide: one list"
"""


def test_an_answer_with_nobody_s_yes_that_a_driver_decided_is_in_no_doubt(records, save):
    edit, answer = in_answer(
        ANA_SAID_YES + BEN_SAID_YES,
        DAN_DECIDED,
        yes=[],
        without=[
            {"name": "Ana", "decided_by": "Dan", "date": "14 March", "rev": 45},
            {"name": "Ben", "decided_by": "Dan", "date": "14 March", "rev": 45},
        ],
    )
    room = change(ANSWERS, edit)
    assert records("Q1a", room=room) == {"checked_to": 46, "since": 45, "items": [Q1, answer, F1, F2, A1]}
    decided = """\
#### Decided

- Without Ana, decided by Dan, 14 March, rev 45
- Without Ben, decided by Dan, 14 March, rev 45
"""
    assert save(room)[3] == SAVED.split("#### Yes", 1)[0] + decided


def test_the_saved_file_says_who_decided_and_who_had_not_agreed_and_quotes_nobody(save):
    lines = f'{ANA_DECIDED}- No: Ben, 20 March: "it breaks our rota"\n'
    room = change(ANSWERS, (BEN_SAID_YES, lines), ("## Questions", f"{PEOPLE}## Questions"))
    decided = "\n#### Decided\n\n- Without Ben, decided by Ana, 14 March, rev 40\n"
    assert save(room)[3] == change(SAVED, ("- Ben, 13 March, rev 44\n", decided))


@pytest.mark.parametrize(
    ("edit", "problem"),
    [
        pytest.param(
            (BEN_SAID_YES, f"{BEN_SAID_YES}{ANA_DECIDED}"),
            "Q1a: Without names Ben, who has a Yes on it",
            id="a Without",
        ),
        pytest.param(
            ("One list means", 'No: Ben, 20 March: "it breaks"\n\nOne list means'),
            'Q1a: a line outside the fields: "No: Ben, 20 March: "it breaks""',
            id="a No outside the fields",
        ),
        pytest.param(("- Affects: Ben", "- Affects: Ben, Ben"), "Q1: Affects names Ben more than once", id="one name"),
    ],
)
def test_a_warning_that_is_no_doubt(records, edit, problem):
    items = records("Q1a", room=change(ANSWERS, edit))["items"]
    assert [found for item in items for found in item["problems"]] == [problem]
    assert items[1]["doubts"] == []


def test_a_set_aside_answer_that_something_still_rests_on_has_no_new_doubt(records):
    later = "### L1 A list for the van\n\n- Rests on: Q1b\n\n"
    items = records("Q1b", room=change(ANSWERS, ("Checked to:", f"{later}Checked to:")))["items"]
    assert [item["ref"] for item in items] == ["Q1", "Q1b", "F2", "A1"]
    assert items[1]["problems"] == ["Q1b: set aside, but L1 still rests on it"]
    assert items[1]["doubts"] == ["its state is set aside, not agreed"]


def test_a_fault_in_who_drives_is_no_doubt_and_no_problem_of_an_item(records):
    people = change(PEOPLE, ("Driver: Ana", "Driver: Ana, Cal"))
    room = change(ANSWERS, ("## Questions", f"{people}## Questions"))
    assert records("Q1a", room=room) == {"checked_to": 46, "since": 41, "items": [Q1, Q1A, F1, F2, A1]}


def test_an_answer_nothing_carries_is_no_doubt_and_no_problem_of_an_item(records):
    room = change(ANSWERS, ("- Rests on: [Q1a](#t2.14)", "- Rests on: none"))
    assert records("Q1a", room=room) == {"checked_to": 46, "since": 41, "items": [Q1, Q1A, F1, F2, A1]}
    epic = E1 | {
        "references": {"rests on": [], "next step": ["E1a"]},
        "text": change(E1["text"], ("[Q1a](#t2.14)", "none")),
    }
    assert records("E1", room=room) == {"checked_to": 46, "since": None, "items": [epic, E1A, E1B]}


def test_the_record_of_a_later_item_has_what_it_rests_on(records):
    later = "### L1 A list for the van\n\nBen asked.\n\n- Rests on: [Q1a](#t2.14), Q9a\n\n"
    assert records("L1", room=change(ANSWERS, ("Checked to:", f"{later}Checked to:"))) == {
        "checked_to": 46,
        "since": None,
        "items": [
            {
                "ref": "L1",
                "kind": "later item",
                "title": "A list for the van",
                "state": "",
                "removed": False,
                "references": {"rests on": ["Q1a", "Q9a"]},
                "text": "Ben asked.\n\n- Rests on: [Q1a](#t2.14), Q9a",
                "problems": ["L1: Rests on names Q9a, which no heading has"],
            },
            {"ref": "Q9a", "kind": "answer", "doubts": ["the room has no such item"]},
        ],
    }


def test_the_question_s_problem_is_a_doubt_on_an_answer_that_is_not_the_agreed_one(records):
    assert records("Q1b", room=change(ANSWERS, ("- State: set aside", "- State: proposed"))) == {
        "checked_to": 46,
        "since": None,
        "items": [
            Q1 | {"problems": [UNSETTLED]},
            {
                "ref": "Q1b",
                "kind": "answer",
                "title": "A list for each branch",
                "state": "proposed",
                "removed": False,
                "references": {"for": ["F2"], "against": ["A1"], "look again": []},
                "yes": [],
                "waits_on": [],
                "without": [],
                "no": [],
                "text": "- State: proposed\n- For: [F2](#t2.13)\n- Against: [A1](#t2.12)",
                "problems": [],
                "doubts": ["its state is proposed, not agreed", UNSETTLED],
            },
            F2,
            A1,
        ],
    }


@pytest.mark.parametrize("asked", ["foo", "e1", "Q0", "Q1A", "F1a", "Q1a,", " Q1a", "Q1a\n", ""])
def test_a_bad_reference_is_exit_2(tmp_path, capsys, asked):
    (tmp_path / "room.md").write_text(ANSWERS, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        room_check.main([str(tmp_path / "room.md"), "--records", "Q1", asked])
    assert stopped.value.code == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "not a reference" in printed.err


@pytest.fixture
def save(tmp_path, capsys, monkeypatch):
    """Save E1's answers of a room on 14 March 2026; the exit code, what was printed, and the file or None."""
    monkeypatch.setattr(room_check, "_today", lambda: "2026-03-14")

    def run_save(room: str = ANSWERS, epic: str = "E1") -> tuple[int, str, str, str | None]:
        room_file, saved = tmp_path / "room.md", tmp_path / "answers.md"
        room_file.write_bytes(room.encode())
        saved.unlink(missing_ok=True)
        arguments = ["--records", epic, "--save", str(saved), "--link", "https://docs.example/tools"]
        code = room_check.main([str(room_file), *arguments])
        printed = capsys.readouterr()
        return code, printed.out, printed.err, saved.read_text(encoding="utf-8") if saved.exists() else None

    return run_save


def test_the_saved_file_holds_the_settled_answers_and_the_records_are_printed_too(save):
    code, out, err, saved = save()
    assert (code, err) == (0, "")
    assert json.loads(out) == {"checked_to": 46, "since": 41, "items": [Q1, Q1A, F1, F2, A1, E1, E1A, E1B]}
    assert saved == SAVED


@pytest.mark.parametrize(
    ("edit", "doubt"),
    [
        pytest.param(MARKED, "it is marked look again", id="no names"),
        pytest.param(WAITS, "it is marked look again, and waits on Ben", id="a name"),
    ],
)
def test_a_doubt_is_in_the_saved_file_under_its_answer(save, edit, doubt):
    code, _, _, saved = save(change(ANSWERS, edit))
    assert code == 0
    assert saved == change(SAVED, ("State: agreed\n\n#### For: F1", f"State: agreed\n\nDoubt: {doubt}\n\n#### For: F1"))


@pytest.mark.parametrize(
    ("old", "new", "doubt"),
    [
        pytest.param(
            "- Yes: Ben, 13 March, rev 44: ", "- Yes: Ben, 13 March: ", "a Yes that cannot be read", id="no rev"
        ),
        pytest.param("- Yes: Ben", "- **Yes:** Ben", "a line in the fields that cannot be read", id="a bold label"),
        pytest.param("- Yes: Ben", "\nA note.\n\n- Yes: Ben", "a line outside the fields", id="below the fields"),
    ],
)
def test_a_yes_that_cannot_be_read_is_a_doubt_and_its_words_are_not_saved(save, old, new, doubt):
    code, out, _, saved = save(change(ANSWERS, (old, new)))
    assert code == 0
    assert "we stop keeping ours" in out
    lacking = "Doubt: Q1a: agreed without a Yes from Ben"
    at_the_line = f"Doubt: Q1a: {doubt}"
    assert saved == change(
        SAVED,
        ("State: agreed\n\n#### For: F1", f"State: agreed\n\n{lacking}\n\n{at_the_line}\n\n#### For: F1"),
        ("\n- Ben, 13 March, rev 44", ""),
    )


@pytest.mark.parametrize("date", ["Friday, 14 March", "March 14, 2026"])
def test_a_date_with_a_comma_in_a_without_is_saved_whole(save, date):
    room = change(ANSWERS, (BEN_SAID_YES, ANA_DECIDED.replace("14 March", date)))
    assert f"- Without Ben, decided by Ana, {date}, rev 40\n" in save(room)[3]


@pytest.mark.parametrize("line", ['Yes: Ana, 9 March: "yes, a list"', "**Yes:** Ana, 9 March: “yes, a list”"])
def test_a_quoted_yes_above_the_fields_is_left_out_of_the_saved_file_with_a_note(save, line):
    room = change(ANSWERS, ("- State: agreed\n- For", f"{line}\n\n- State: agreed\n- For"))
    note = "(What a person said is left out here.)"
    assert save(room)[3] == change(SAVED, ("State: agreed\n", f"{note}\n\nState: agreed\n"))


@pytest.mark.parametrize(
    "line",
    [
        'Without: Ben, decided by Ana, 14 March, rev 40: "I decide"',
        'Without: Ben, decided by Ana, as Ben is ill, 14 March, rev 40: "I decide"',
        "**No:** Ben, 20 March: “it breaks our rota”",
        '- No: Ben, 20 March: "it breaks our rota"',
    ],
)
def test_a_without_or_a_no_above_the_fields_is_left_out_of_the_saved_file_with_a_note(save, line):
    room = change(ANSWERS, ("- State: agreed\n- For", f"{line}\n\nSo:\n\n- State: agreed\n- For"))
    note = "(What a person said is left out here.)\n\nSo:"
    assert save(room)[3] == change(SAVED, ("State: agreed\n", f"{note}\n\nState: agreed\n"))


@pytest.mark.parametrize(
    "sentence",
    [
        "Yes: every branch writes in it.",
        "**Yes:** the van counts as a branch.",
        'No: the "van" is no branch.',
        "Without: a branch, it has no list.",
        'Without: a "branch" that has no list.',
    ],
)
def test_an_answer_whose_own_words_start_with_a_label_is_saved_whole(save, sentence):
    edit = ("Every branch writes in the same list.", sentence)
    assert save(change(ANSWERS, edit))[3] == change(SAVED, edit)


def test_the_saved_text_of_an_item_with_no_fields_ends_with_the_item(save):
    room = change(ANSWERS, ("- State: held", "It is written down once."))
    assert save(room)[3] == change(
        SAVED,
        ("State: agreed\n", "State: agreed\n\nDoubt: A1: State is missing\n"),
        ("A1 A tool is listed once\n", "A1 A tool is listed once\n\nIt is written down once.\n"),
    )


@pytest.mark.parametrize("before", ["", "Bring your card.\n\n"], ids=["the room", "a line more before it"])
def test_a_doubt_in_the_saved_file_names_the_item_and_no_line_number(save, before):
    room = change(
        ANSWERS, ("## Questions", f"{before}## Questions"), ("The lists are on paper.", "#### Q2 maybe later")
    )
    doubt = "Doubt: Q1: a heading that starts like an item"
    assert save(room)[3] == change(SAVED, ("State: agreed\n", f"State: agreed\n\n{doubt}\n"))


def test_a_state_that_cannot_be_read_is_a_doubt_and_its_words_are_not_saved(save):
    room = change(ANSWERS, ("- State: agreed\n- For", '- State: agreed, Ana: "fine by me"\n- For'))
    doubts = f"Doubt: Q1a: its state cannot be read\n\nDoubt: {UNSETTLED}"
    assert save(room)[3] == change(SAVED, ("State: agreed\n", f"State: missing\n\n{doubts}\n"))


@pytest.mark.parametrize(
    "more",
    [
        pytest.param(", [Q3b](#t2.80) (van)", id="on its line"),
        pytest.param("\n  - [Q3b](#t2.80)", id="nested under it"),
        pytest.param("\n  [Q3b](#t2.80)", id="on a second line"),
        pytest.param("\n- Rests on: [Q3b](#t2.80) (van)", id="in the field given again"),
        pytest.param("\n- **Rests on:** [Q3b](#t2.80)", id="in the field given again in bold"),
        pytest.param("\n- [Q3b](#t2.80)", id="on the next line of the list"),
        pytest.param("\n- Rests on [Q3b](https://docs.example/a#t2.80)", id="in the field given again with no colon"),
    ],
)
def test_the_saved_file_says_when_a_part_of_rests_on_cannot_be_read(save, more):
    room = change(ANSWERS, ("[Q1a](#t2.14)", f"[Q1a](#t2.14){more}"))
    note = "Rests on: a part of it cannot be read, so an answer may be missing here."
    assert save(room)[3] == change(SAVED, ("\nSteps:\n", f"\n{note}\n\nSteps:\n"))


@pytest.mark.parametrize(
    "more",
    [
        pytest.param("\n  - [E1b](#t2.17)", id="in another field"),
        pytest.param("\n- a note", id="that names no answer"),
    ],
)
def test_the_saved_file_says_nothing_of_rests_on_for_a_line_that_hides_no_answer(save, more):
    room = change(ANSWERS, ("- Next step: [E1a](#t2.15)", f"- Next step: [E1a](#t2.15){more}"))
    assert save(room)[3] == SAVED


def test_an_answer_whose_fields_are_all_unreadable_saves_no_yes(save):
    fields = """\
- State: agreed
- For: [F1](#t2.11), [A1](#t2.12)
- Against: [F2](#t2.13)
- Yes: Ana, 12 March, rev 41: "one list is fine"
- Yes: Ben, 13 March, rev 44: “yes, we stop keeping ours”
"""
    bold = """\
- **State:** agreed
- **For:** [F1](#t2.11), [A1](#t2.12)
- **Against:** [F2](#t2.13)
- **Yes:** Ana, 12 March, rev 41: "one list is fine"
- **Yes:** Ben, 13 March, rev 44: “yes, we stop keeping ours”
"""
    code, _, _, saved = save(change(ANSWERS, (fields, bold)))
    assert code == 0
    assert saved == (
        SAVED.split("State: agreed", 1)[0]
        + f"""\
State: missing

Doubt: Q1a: State is missing

Doubt: Q1a: For is missing

Doubt: {UNSETTLED}
"""
    )


def test_below_the_line_nothing_changes_when_only_the_epic_moved_on(save):
    moved = change(
        ANSWERS,
        ("- State: ready", "- State: building"),
        ("- Next step: [E1a](#t2.15)", "- Next step: [E1b](#t2.17)"),
        ("Checked to: rev 46", "Checked to: rev 52"),
    )
    header = """\
# Settled answers for E1

Room: https://docs.example/tools

Saved: 2026-03-14

Checked to: rev 52

Epic state: building

Next step: E1b

"""
    assert save(moved)[3] == header + "---\n" + SAVED.split("---\n", 1)[1]


def test_the_saved_file_names_what_the_room_does_not_give(save):
    room = change(
        ANSWERS,
        ("Goal: anyone can borrow a tool at all three branches. ", ""),
        ("### E1a Read the list", "### E1a Removed"),
        ("### E1b Write to the list", "### W2 Loan"),
        ("- Against: [F2](#t2.13)", "- Against: F8"),
        ("[Q1a](#t2.14)", "[Q1a](#t2.14), Q3a"),
        ("### W1 Branch", "### F8: A guess"),
    )
    assert (
        save(room)[3]
        == """\
# Settled answers for E1

Room: https://docs.example/tools

Saved: 2026-03-14

Checked to: rev 46

Epic state: ready

Next step: E1a

---

## E1 The site lends a tool

Owner: Ana

Result: a loan shows in the list within a minute

Steps: none

What each person said is in the room, at the rev beside their name.

## Q1 Where the list of tools lives

Three branches keep three lists.

### Q1a One shared list

Every branch writes in the same list. It replaces Q1b.

State: agreed

#### For: F1 All three branches have a screen

Two are at the desk.

Source: the branch list, 10 March

#### For: A1 A tool is listed once

#### Against: F8

Not given: its heading cannot be read

#### Yes

- Ana, 12 March, rev 41
- Ben, 13 March, rev 44

## Q3

Not given: the room has no such item

### Q3a

Doubt: the room has no such item
"""
    )


@pytest.mark.parametrize(
    ("edit", "epic", "expected"),
    [
        pytest.param(("E1 The", "E1 The"), "E2", "E2 is not on one readable heading in the room", id="no such epic"),
        pytest.param(
            ("### W1 Branch", "### E1 Branch"),
            "E1",
            "E1 is not on one readable heading in the room",
            id="on two headings",
        ),
        pytest.param(("[Q1a](#t2.14)", "none"), "E1", "E1 rests on no answer", id="it rests on nothing"),
        pytest.param(("[Q1a](#t2.14)", "F1"), "E1", "E1 rests on no answer", id="it rests on no answer"),
    ],
)
def test_an_epic_with_no_answers_to_save_is_exit_2(save, edit, epic, expected):
    assert save(change(ANSWERS, edit), epic) == (2, "", f"nothing was saved: {expected}\n", None)


def test_a_cut_export_is_exit_2_with_no_records_and_no_file(save, tmp_path, capsys):
    cut = 'the text stops before "End of room.", so the export was cut\n'
    room = change(ANSWERS, ("\nEnd of room.\n", ""))
    assert save(room) == (2, "", cut, None)
    assert room_check.main([str(tmp_path / "room.md"), "--records"]) == 2
    assert capsys.readouterr() == ("", cut)


def test_an_unreadable_room_and_a_file_that_cannot_be_saved_are_exit_2(tmp_path, capsys):
    room = tmp_path / "room.md"
    assert room_check.main([str(room), "--records"]) == 2
    printed = capsys.readouterr()
    assert (printed.out, printed.err[:23]) == ("", "a file cannot be read: ")
    room.write_text(ANSWERS, encoding="utf-8")
    for place in (str(tmp_path / "missing" / "answers.md"), "."):
        assert room_check.main([str(room), "--records", "E1", "--save", place, "--link", "https://docs.example"]) == 2
        printed = capsys.readouterr()
        assert (printed.out, printed.err[:29]) == ("", "the answers cannot be saved: ")


@pytest.mark.parametrize(
    "arguments",
    [
        ["--records", "E1", "--save", "answers.md"],
        ["--records", "E1", "--link", "https://docs.example"],
        ["--records", "--save", "answers.md", "--link", "https://docs.example"],
        ["--records", "Q1a", "--save", "answers.md", "--link", "https://docs.example"],
        ["--records", "E1a", "--save", "answers.md", "--link", "https://docs.example"],
        ["--records", "E1", "E2", "--save", "answers.md", "--link", "https://docs.example"],
        ["--rows", "rows.txt", "--save", "answers.md", "--link", "https://docs.example"],
    ],
)
def test_saving_takes_a_file_a_link_and_one_epic(tmp_path, capsys, monkeypatch, arguments):
    monkeypatch.chdir(tmp_path)
    Path("room.md").write_text(ANSWERS, encoding="utf-8")
    Path("rows.txt").write_text(ROWS, encoding="utf-8")
    with pytest.raises(SystemExit) as stopped:
        room_check.main(["room.md", *arguments])
    assert stopped.value.code == 2
    printed = capsys.readouterr()
    assert printed.out == ""
    assert "--save and --link go together, with --records and one epic" in printed.err
    assert not Path("answers.md").exists()


def test_the_day_in_the_saved_file_is_the_day_in_utc(monkeypatch):
    # At any moment, at least one of these two zones is on another day than UTC.
    for zone in ("Etc/GMT-14", "Etc/GMT+12"):
        monkeypatch.setenv("TZ", zone)
        time.tzset()
        before = f"{datetime.now(UTC):%Y-%m-%d}"
        day = room_check._today()
        assert day in (before, f"{datetime.now(UTC):%Y-%m-%d}")
    monkeypatch.undo()
    time.tzset()


def test_what_people_wrote_is_printed_in_the_records_with_no_control_characters(tmp_path, capsys):
    room = tmp_path / "room.md"
    room.write_text(change(ANSWERS, ("One shared list", "One \x1b[2J\u202elist")), encoding="utf-8")
    assert room_check.main([str(room), "--records", "Q1a"]) == 0
    out = capsys.readouterr().out
    assert '"title": "One \\u001b[2J\\u202elist"' in out
    assert out.count("\n") == 1


@pytest.mark.parametrize(
    "line",
    ["- Yes: Ben, 13 March, rev " + "9" * 5000 + ': "yes"', "#### Q1a note\n" * 20_000],
    ids=["a long number", "many problems"],
)
def test_the_records_of_a_room_with_very_long_text_are_printed_in_a_few_seconds(records, line):
    started = time.monotonic()
    records(room=change(ANSWERS, ("One list means", f"{line}\n\nOne list means")))
    assert time.monotonic() - started < 10

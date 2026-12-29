"""The room check: one clean invented room, one planted fault a test, and the whole output written out by hand."""

from __future__ import annotations

import json
from pathlib import Path
import time

import pytest

from sy_tools import room_check

FIXTURES = Path(__file__).parent / "fixtures" / "room"
ROOM = (FIXTURES / "room.md").read_text(encoding="utf-8")
ROWS = (FIXTURES / "map-rows.txt").read_text(encoding="utf-8")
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
        pytest.param(
            "Four branches keep",
            "- ```text\n  ### F9 No\n  ```\n\nFour branches keep",
            id="a fence that opens on a bullet",
        ),
        pytest.param("```text\n", "```text\n- ```\n", id="a bullet closes no fence"),
        pytest.param(
            "```text\n### F9 Not an item\n", "````\n```\n### F9 No\n````\n\n```\n", id="a shorter fence closes nothing"
        ),
        pytest.param("```text\n", "```text\n~~~\n", id="another mark closes nothing"),
        pytest.param("```text\n", "```text\n```text\n", id="an opening mark closes nothing"),
        pytest.param("booking\n\n- State: open", "booking\n\n- Why: ask\n\nSo:\n\n- State: open", id="a list before"),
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
    "heading", ["  ### F8 In a toggle", "### Q1B In capitals", "- ### L2 On a bullet", "> 1. ### L2 In a quote"]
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
    room = change(ROOM, ("- Yes: Ana,", "- Look again: F1\n- Yes: Ana,"))
    rows = change(ROWS, ('"answer", "state": "agreed", "again": ""', '"answer", "state": "agreed", "again": "yes"'))
    assert run(room, rows) == (
        0,
        """\
E1: warning: ready, but Q1a is marked look again
0 errors, 1 warning
""",
    )


def test_an_epic_that_is_not_ready_may_rest_on_an_open_answer(run):
    room = change(ROOM, ("[Q1a](#p4.14)", "[Q1a](#p4.14), Q2a"), ("- State: ready", "- State: not ready"))
    rows = change(ROWS, ('"ready"', '"not ready"')) + '{"from": "Q2a", "to": "E1", "how": "rests on"}'
    assert run(room, rows) == (0, CLEAN)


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


@pytest.mark.parametrize("arguments", [[], ["room.md"], ["room.md", "--map", "n7.42", "--rows", "rows.txt"]])
def test_one_source_of_the_map_is_required(capsys, arguments):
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
        "the reply holds no code for the map: read the map again; if a fresh read fails too, "
        "save the map's code to a file and pass --rows\n",
    )


SESSION = "11112222-3333-4444-5555-666677778888"
NODE = "n7.42"
AGAIN = "read the map again; if a fresh read fails too, save the map's code to a file and pass --rows\n"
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

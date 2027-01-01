"""What every command here accepts as a path, a file's text, JSON and a date."""

from __future__ import annotations

from pathlib import Path

import pytest

from sy_tools import command_input
from sy_tools.command_input import Refused


def test_a_path_starts_where_the_person_was(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("INIT_CWD", str(tmp_path))
    assert command_input.given_path("a/../b.json") == tmp_path.resolve() / "b.json"
    monkeypatch.delenv("INIT_CWD")
    assert command_input.given_path("b.json") == Path.cwd().resolve() / "b.json"


def test_a_byte_order_mark_is_no_part_of_a_text(tmp_path: Path) -> None:
    (tmp_path / "a.json").write_bytes(b"\xef\xbb\xbf{}")
    assert command_input.read_text(tmp_path / "a.json") == "{}"


@pytest.mark.parametrize(
    ("text", "said"),
    [('{"a": 1', "a.json is cut or is not JSON"), ('{"a": NaN}', "NaN"), ('{"a": 1, "a": 2}', '["a"] twice')],
)
def test_json_that_is_cut_or_has_a_key_twice_is_refused(text: str, said: str) -> None:
    with pytest.raises(Refused) as refused:
        command_input.read_json(text, "a.json")
    assert said in refused.value.lines[0]


@pytest.mark.parametrize(
    ("value", "fits"), [("2026-12-31", True), ("2026-02-30", False), ("20261231", False), (20261231, False)]
)
def test_a_date_is_a_day_that_exists(value: object, fits: bool) -> None:
    assert command_input.is_date(value) is fits


def test_a_quoted_value_shows_what_a_terminal_would_act_on() -> None:
    assert command_input.quoted("Ana\x1b[2J é") == '"Ana\\u001b[2J é"'

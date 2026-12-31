"""What a command is given, a path, a text, JSON or a date, and the refusal of what it cannot use."""

from __future__ import annotations

from datetime import date
import json
import os
from pathlib import Path
from typing import Any


class Refused(Exception):
    """Input that cannot be read or written truthfully; each line says what is wrong and what to do."""

    def __init__(self, *lines: str) -> None:
        super().__init__("\n".join(lines))
        self.lines = lines


def quoted(value: object) -> str:
    """The value as JSON on one line, with every character that a terminal could act on escaped."""
    return "".join(c if c.isprintable() else json.dumps(c)[1:-1] for c in json.dumps(value, ensure_ascii=False))


def is_date(value: object) -> bool:
    """Whether the value is a day that exists, written as `2026-12-31`."""
    try:
        return isinstance(value, str) and date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False


def read_text(path: Path) -> str:
    """The file's text, without the mark that some editors put before it."""
    return path.read_bytes().decode("utf-8-sig")


def read_json(text: str, what: str) -> Any:
    """The value in `text`, or `Refused` with `what` as its name; a key that stands twice or a NaN is refused too."""

    def no_number(name: str) -> None:
        raise ValueError(name)

    try:
        return json.loads(text, object_pairs_hook=_no_key_twice, parse_constant=no_number)
    except (ValueError, RecursionError) as error:
        raise Refused(f"{what} is cut or is not JSON ({str(error)[:80]}): save it again") from None


def _no_key_twice(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    keys = [key for key, _ in pairs]
    if len({*keys}) < len(keys):
        raise Refused(
            f"one JSON object has {quoted(sorted({key for key in keys if keys.count(key) > 1}))} twice: join them"
        )
    return dict(pairs)


def given_path(text: str) -> Path:
    """The path as the person meant it, from the folder that they ran the command in."""
    # A pixi task runs in the plugin's folder, and `INIT_CWD` is the folder that the person was in.
    return Path(os.environ.get("INIT_CWD") or Path.cwd(), text).resolve()

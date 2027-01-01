"""Text of the people in a plan or a room, made safe to stand in a tracker comment."""

from __future__ import annotations

import re

# A backslash that is there already would undo the escape after it.
OPENS = r"\\*(?:<(?=[!/?A-Za-z])|`{3,}|~{3,})"
# An escape that is there already, or a code span: both stay.
KEPT = r"\\[\\`]|(?P<fence>`{1,2})(?!`).+?(?<!`)(?P=fence)(?!`)"


def one_line(text: str) -> str:
    """Text on one line, with single spaces and only characters that can be printed."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def _escaped(mark: re.Match[str]) -> str:
    return "".join(f"\\{c}" for c in mark[0])


def plain_line(text: str) -> str:
    """Text on one line, that opens no comment, tag or code fence."""
    return re.sub(OPENS, _escaped, one_line(text))


def rich_line(text: str) -> str:
    """As `plain_line`, but a code span stays as it is: there an escape would be shown, and nothing opens."""
    # A backtick without a partner would find one in the text that is written after this one.
    marks = rf"(?P<opens>{OPENS})|{KEPT}|(?P<alone>`+)"
    return re.sub(marks, lambda mark: _escaped(mark) if mark["opens"] or mark["alone"] else mark[0], one_line(text))

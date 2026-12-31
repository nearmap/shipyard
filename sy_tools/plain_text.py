"""Text of the people in a plan or a room, made safe to stand in a tracker comment."""

from __future__ import annotations

import re


def one_line(text: str) -> str:
    """Text on one line, with single spaces and only characters that can be printed."""
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())


def plain_line(text: str) -> str:
    """Text on one line, that opens no comment, tag or code fence."""
    # A backslash that is there already would undo the escape after it.
    opens = re.compile(r"\\*(?:<(?=[!/?A-Za-z])|`{3,}|~{3,})")
    return opens.sub(lambda mark: "".join(f"\\{c}" for c in mark[0]), one_line(text))

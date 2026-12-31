"""Text of the people in a plan or a room, made safe to stand in a tracker comment."""

from __future__ import annotations

import re


def plain_line(text: str) -> str:
    """Text on one line, that opens no comment, tag or code fence."""
    line = "".join(c if c.isprintable() else " " for c in text)
    # A backslash that is there already would undo the escape after it.
    opens = re.compile(r"\\*(?:<(?=[!/?A-Za-z])|`{3,}|~{3,})")
    return opens.sub(lambda mark: "".join(f"\\{c}" for c in mark[0]), " ".join(line.split()))

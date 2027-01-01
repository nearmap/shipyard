"""Whether a body already has a paragraph, by what a person reads in it: shared by every adapter's `add_line`.

The nodes are those of the `marklas` converter, which both adapters parse Markdown with.
"""

from __future__ import annotations

from itertools import groupby
import json
import re
from typing import Any
from urllib.parse import unquote

from . import TrackerError

Reading = tuple[str, tuple[tuple[str, str], ...]]
"""A paragraph's text, and each link whose text is not its own address. A bare address reads as its link does."""


def reading(node: object) -> Reading | None:
    """What one top-level node says when it is a paragraph, whatever its spelling or styling; else None."""
    if not isinstance(node, dict) or node.get("type") != "paragraph":
        return None
    runs = [_run(part) for part in node.get("content") or []]
    merged = [("".join(text for text, _ in same), href) for href, same in groupby(runs, key=lambda run: run[1])]
    links = tuple((_plain(text), href) for text, href in merged if href and _plain(text) != href)
    return _plain("".join(text for text, _ in merged)), links


def only_paragraph(nodes: list[Any], line: str) -> dict[str, Any]:
    """The one paragraph that `line` converts to. Refuses a heading, a list item, a comment and the like, and a line
    that loses something in the conversion."""
    said = reading(nodes[0]) if len(nodes) == 1 else None
    if not said or not said[0]:
        raise TrackerError("the line is not one paragraph of text as Markdown, so nothing was written")
    # The converter drops HTML tags, HTML comments and image addresses without a word.
    hrefs = [href for text, href in said[1] if unquote(href) not in (unquote(text), f"mailto:{text}")]
    # `[url](url)` reads as its address once. In code it stays as it was typed.
    typed = line if "`" in line else re.sub(r"(?<![!\\])\[(https?://[^\]\s]+)\]\(\1\)", r"\1", line)
    if _letters(typed) != _letters("".join([said[0], *hrefs])):
        raise TrackerError(
            "the tracker would not show all of this line (an HTML tag or comment, an image, or a word in angle "
            "brackets that reads as a tag), so nothing was written: put that in backticks, or give a plain link"
        )
    return nodes[0]


def has(nodes: list[Any], paragraph: dict[str, Any]) -> bool:
    """Whether one of these top-level nodes reads as `paragraph` does."""
    return reading(paragraph) in [reading(node) for node in nodes]


def _letters(text: str) -> list[str]:
    """The letters and digits of `text`, sorted, since a link target moves behind the text."""
    return sorted(filter(str.isalnum, unquote(text)))


def _plain(text: str) -> str:
    return " ".join(text.split())


def _run(part: Any) -> tuple[str, str]:
    """One inline node as its text and its link target, empty when it has none."""
    if not isinstance(part, dict):
        return json.dumps(part), ""
    if part.get("type") == "hardBreak":
        return "\n", ""
    attrs = part.get("attrs") or {}
    if part.get("type") == "inlineCard" and isinstance(attrs.get("url"), str):
        return attrs["url"], attrs["url"]
    if part.get("type") != "text":
        return json.dumps(part, sort_keys=True), ""
    links = [mark["attrs"]["href"] for mark in part.get("marks") or [] if mark.get("type") == "link"]
    return str(part.get("text", "")), links[0] if links else ""

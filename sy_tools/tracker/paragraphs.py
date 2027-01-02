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
    """The one paragraph that `line` converts to. Refuses a heading, a list item and the like, and a line with a part
    that `nodes`, which hold what this tracker shows, do not have."""
    said = reading(nodes[0]) if len(nodes) == 1 else None
    if not said or not said[0]:
        raise TrackerError("the line is not one paragraph of text as Markdown, so nothing was written")
    # `nodes` have no image address, `<br>`, or `*`, `_` or `~` read as styling, nor the HTML that a tracker hides.
    hrefs = [href for text, href in said[1] if unquote(href) not in (unquote(text), f"mailto:{text}")]
    # `[url](url)` reads as its address once. In code it stays as it was typed.
    typed = line if "`" in line else re.sub(r"(?<![!\\])\[(https?://[^\]\s]+)\]\(\1\)", r"\1", line)
    if _signs(typed) != _signs("".join([said[0], *hrefs])) or _styled_inside_a_word(nodes[0]):
        raise TrackerError(
            "the tracker would not show all of this line (an image, a `<br>`, an HTML tag or comment where the tracker "
            "hides those, or a `*`, `_` or `~` inside a word or an address that reads as styling), so nothing was "
            "written: put that in backticks, and an address in angle brackets"
        )
    return nodes[0]


def has(nodes: list[Any], paragraph: dict[str, Any]) -> bool:
    """Whether one of these top-level nodes reads as `paragraph` does."""
    return reading(paragraph) in [reading(node) for node in nodes]


def _signs(text: str) -> list[str]:
    """The characters of `text` but white space and Markdown's own marks, sorted, since a link target moves behind
    the text."""
    return sorted(sign for sign in unquote(text) if not sign.isspace() and sign not in "*_~`[]()<>\\")


def _styled_inside_a_word(paragraph: dict[str, Any]) -> bool:
    """Whether styling starts or ends inside a word, as in `pkg/__init__.py` or `2*3*4`, where its marks are text."""
    runs = [
        ({mark.get("type") for mark in part.get("marks") or []} & {"em", "strong", "strike"}, _run(part)[0])
        for part in paragraph["content"]
    ]
    text = "\0".join("".join(text for _, text in same) for _, same in groupby(runs, key=lambda run: run[0]))
    return re.search(r"\w\S*\0\S*\w", text) is not None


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

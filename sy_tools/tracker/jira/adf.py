"""Markdown in, Jira rich text out — converted in this process.

Two calls into `marklas`, a declared dependency of this package locked in `pixi.lock`: no staging file
and no converter to provision. Every failure is a `TrackerError`, never a `SystemExit`, and nothing
here writes to stdout — this runs inside a server process whose stdout carries JSON-RPC frames.

The read path converts with `plain=True`: `marklas` keeps `adf="…"` attributes to make its own
round-trip lossless, and `skills/tracker/CONTRACT.md` says rich text crossing this seam is Markdown,
so tracker-native markup must not ride out on it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any, cast, get_args

from marklas import ast, to_adf, to_md
from marklas.md.parser import block

from .. import TrackerError

_BARE_EXPAND_OPEN = (
    "<details>\n\n<summary>Below this line: for a future agent session, not for your judgment.</summary>"
)
"""Must stay byte-identical to `sy_tools/server.py::_AGENT_DETAIL_OPEN`'s tag-and-caption substring; a
round-trip test pins the two against drifting apart. Duplicated rather than imported, so the adapter
does not import core."""

_ADF_EXPAND_OPEN = (
    '<details adf="expand">\n\n<summary>Below this line: for a future agent session, not for your judgment.</summary>'
)
"""The same opening in the attributed form the converter turns into a native Expand node."""

_INLINE = get_args(ast.Inline)


def _collect(nodes: Iterable[ast.Node | None], is_valid: Callable[[ast.Node], bool]) -> list[Any]:
    """The nodes a container may hold, and in place of each one it may not, the text inside that one.

    Jira allows no quote or heading in a list item or a quote, and `marklas` leaves such a block out, text
    and all, without a word. Here it loses only its own formatting.
    """
    kept: list[Any] = []
    for node in nodes:
        if node is None or is_valid(node):
            kept += [] if node is None else [node]
            continue
        content = list(getattr(node, "content", None) or [])
        if content and all(isinstance(child, _INLINE) for child in content):
            kept.append(ast.Paragraph(content=content))
        else:
            kept += _collect(content, is_valid)
    return kept


# `marklas` has no setting for this, and the text is gone once its parser returns.
block.collect = _collect  # ty: ignore[invalid-assignment]


def markdown_to_adf(text: str) -> dict:
    """`text` as a Jira Atlassian Document Format document, proven well-shaped before it is sent.

    Empty or whitespace-only `text` converts to a valid empty document rather than failing:
    callers pass optional bodies straight through here.

    Core's one fixed collapsed-section opening is rewritten to the attributed form first. Deliberately
    a single fixed-literal replace and not a general `<details>` rule: a hand-authored disclosure block
    in some other body passes through this rewrite untouched, and the converter then drops its tags and
    its caption. Collapsing is a guarantee core's one caption earns, not a property of the tag pair.
    """
    text = text.replace(_BARE_EXPAND_OPEN, _ADF_EXPAND_OPEN)
    try:
        doc = to_adf(text)
    except Exception as exc:
        raise TrackerError(f"Markdown could not be converted for the tracker ({type(exc).__name__}: {exc})") from exc
    if not isinstance(doc, dict):
        raise TrackerError(f"the Markdown converter returned {type(doc).__name__}, not a rich-text document object")
    if doc.get("type") != "doc" or doc.get("version") != 1 or not isinstance(doc.get("content"), list):
        raise TrackerError(
            "the Markdown converter returned an object that is not a top-level document node: "
            f"type={doc.get('type')!r}, version={doc.get('version')!r}"
        )
    return doc


def adf_to_markdown(doc: object, *, plain: bool = True) -> str:
    """A rich-text document from Jira as Markdown, tolerating the shapes Jira actually returns.

    A field with no body reads back as `None` and some rendered reads come back as a plain string;
    both degrade to a string instead of failing, because an empty description is not an error.
    `plain=False` keeps the converter's round-trip attributes, which no caller above this seam wants.
    """
    if doc is None:
        return ""
    if isinstance(doc, str):
        return doc
    if not isinstance(doc, dict):
        raise TrackerError(f"tracker rich text could not be read: expected a document object, got {type(doc).__name__}")
    try:
        text = to_md(cast(dict[str, Any], doc), plain=plain)
    except Exception as exc:
        raise TrackerError(
            f"tracker rich text could not be read: the converter failed on a "
            f"{str(doc.get('type', 'untyped'))[:40]!r} node ({type(exc).__name__}: {exc})"
        ) from exc
    if not isinstance(text, str):
        raise TrackerError(f"the rich-text converter returned {type(text).__name__}, not Markdown")
    return text

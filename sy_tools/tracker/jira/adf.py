"""Markdown in, Jira rich text out — converted in this process.

Through `marklas`, a declared dependency of this package locked in `pixi.lock`: no staging file
and no converter to provision. Every failure is a `TrackerError`, never a `SystemExit`, and nothing
here writes to stdout — this runs inside a server process whose stdout carries JSON-RPC frames.

The read path converts with `plain=True`: `marklas` keeps `adf="…"` attributes to make its own
round-trip lossless, and `skills/tracker/CONTRACT.md` says rich text crossing this seam is Markdown,
so tracker-native markup must not ride out on it.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
import re
from typing import Any, cast, get_args

from marklas import ast, to_adf, to_md
from marklas.md.parser import block
from marklas.md.renderer import block as writer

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
    and all, without a word. Here it loses only its own formatting: code keeps its lines as hard breaks, and an
    image becomes a link to it.
    """
    kept: list[Any] = []
    for node in nodes:
        if node is None or is_valid(node):
            kept += [] if node is None else [node]
            continue
        if isinstance(node, ast.Media) and (words := node.alt or node.url):
            marks = [ast.LinkMark(href=node.url)] if node.url else []
            kept.append(ast.Paragraph(content=[ast.Text(text=words, marks=marks)]))
            continue
        content = list(getattr(node, "content", None) or [])
        if isinstance(node, ast.CodeBlock):
            lines = "".join(child.text for child in node.content).split("\n")
            parts = [part for line in lines for part in (ast.HardBreak(), ast.Text(text=line) if line else None)]
            content = [part for part in parts[1:] if part]
        if content and all(isinstance(child, _INLINE) for child in content):
            kept.append(ast.Paragraph(content=content))
        else:
            kept += _collect(content, is_valid)
    return kept


def _build_list(token: dict[str, Any]) -> ast.BulletList | ast.OrderedList | ast.TaskList:
    """`token` as its list node. Jira allows only paragraphs in a checklist item, so any other block becomes those."""
    children = token.get("children", [])
    if not any(child.get("type") == "task_list_item" for child in children):
        return _marklas_list(token)
    items: list[Any] = []
    for child in children:
        nodes = list(block.dispatch_blocks(block.normalize_blocks(child.get("children", [])), list_item=True))
        own = _collect([n for n in nodes if not isinstance(n, ast.TaskList)], _in_task)
        state = "DONE" if child.get("attrs", {}).get("checked") else "TODO"
        if len(own) > 1 or not all(isinstance(n, ast.Paragraph) for n in own):
            items.append(ast.BlockTaskItem(state=state, content=own))
        else:
            items.append(ast.TaskItem(state=state, content=own[0].content if own else []))
        items += [n for n in nodes if isinstance(n, ast.TaskList)]
    return ast.TaskList(content=items)


def _render_block_task_item(node: ast.BlockTaskItem) -> str:
    """`node` with its later paragraphs two spaces in. `marklas` puts them six in, which reads back as code."""
    return _marklas_task_item(node).replace("\n    ", "\n")


_LINE_START = re.compile(r"^(?:(\d+)(?=[.)](?:\s|$))|(?=#{1,6}(?:\s|$)|>|[-+](?:\s|$)|-[- \t]*$))", re.MULTILINE)
"""A line start that Markdown reads as a block. Group 1 is a number, whose back-slash goes behind it."""


def _render_paragraph_block(node: ast.Paragraph) -> str:
    """`node` with a back-slash before a line start that would read back as a heading, a quote, a rule or a list."""
    # `marklas` escapes only a list marker with text behind it, which then no longer matches here.
    return _LINE_START.sub(lambda start: f"{start[1] or ''}\\", _marklas_paragraph(node))


def _in_task(node: ast.Node) -> bool:
    return isinstance(node, (ast.Paragraph, ast.Extension))


# `marklas` has no setting for this, and the text is gone once its parser returns. Each name is read before it is
# replaced, so a release that renames one fails here and not in a posted body.
_, _marklas_list, _marklas_task_item = block.collect, block._build_list, writer._render_block_task_item
_marklas_paragraph = writer._render_paragraph_block
block.collect = _collect  # ty: ignore[invalid-assignment]
block._build_list = _build_list  # ty: ignore[invalid-assignment]
writer._render_block_task_item = _render_block_task_item  # ty: ignore[invalid-assignment]
writer._render_paragraph_block = _render_paragraph_block  # ty: ignore[invalid-assignment]


def markdown_to_adf(text: str) -> dict:
    """`text` as a Jira Atlassian Document Format document, proven well-shaped before it is sent.

    Empty or whitespace-only `text` converts to a valid empty document rather than failing:
    callers pass optional bodies straight through here.

    Core's one fixed collapsed-section opening is rewritten to the attributed form first. Deliberately
    a single fixed-literal replace and not a general `<details>` rule: a hand-authored disclosure block
    in some other body passes through this rewrite untouched, and the converter then keeps its tags as
    text and loses a `<summary>` on a line of its own. Collapsing is a guarantee core's one caption
    earns, not a property of the tag pair.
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

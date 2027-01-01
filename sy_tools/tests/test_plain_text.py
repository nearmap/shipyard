"""A text from a plan or a room in a tracker comment: it stays one line and opens nothing."""

from __future__ import annotations

import pytest

from sy_tools.plain_text import plain_line, rich_line


@pytest.mark.parametrize(
    ("text", "plain"),
    [
        ("A shed, 2 < 3, `one` and ~~two~~", "A shed, 2 < 3, `one` and ~~two~~"),
        ("  one\r\n\ttwo\u2028three\x1b  ", "one two three"),
        ("<!-- gone", r"\<!-- gone"),
        ("</details><b>", r"\</details>\<b>"),
        ("<?php", r"\<?php"),
        ("```sh", r"\`\`\`sh"),
        ("~~~~", r"\~\~\~\~"),
        (r"\<b>", r"\\\<b>"),
    ],
)
def test_a_text_is_one_line_that_opens_nothing(text: str, plain: str) -> None:
    assert plain_line(text) == rich_line(text) == plain


@pytest.mark.parametrize(
    ("text", "rich"),
    [
        ("`Option<T>` or <b>", r"`Option<T>` or \<b>"),
        ("`` a ` <b> `` <b>", r"`` a ` <b> `` \<b>"),
        ("a ` b `<b>`", r"a ` b `\<b>\`"),
        (r"\`<b>`", r"\`\<b>\`"),
        (r"\\`a` <b> `c`", r"\\`a` \<b> `c`"),
        ("`` <b> `c`", r"\`\` \<b> `c`"),
        ("the ` key", r"the \` key"),
        ("```<b>```", r"\`\`\`\<b>\`\`\`"),
    ],
)
def test_a_code_span_stays_as_it_is_and_nothing_else_does(text: str, rich: str) -> None:
    assert rich_line(text) == rich

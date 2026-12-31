"""A text from a plan or a room in a tracker comment: it stays one line and opens nothing."""

from __future__ import annotations

import pytest

from sy_tools.plain_text import plain_line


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
    assert plain_line(text) == plain

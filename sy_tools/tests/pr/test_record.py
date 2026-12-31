"""What ship leaves on a pull request about its review and its acceptance checks, and who reads it.

`Host` stands in for the code host behind `gh`: it keeps the comments of one pull request, and no test reaches a real
one.
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
from typing import Any

import pytest

from sy_tools import records, retro, server
from sy_tools.pr import comment, outcomes
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release
from sy_tools.tests.tracker.test_stand_in import use_config

SESSION = "a1b2c3d4-e5f6-4a7b-8c9d-0e1f2a3b4c5d"
PR = "https://git.example.test/acme/widgets/pull/42"
SHA = "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0"
BASE = "0123456789abcdef0123456789abcdef01234567"

pytestmark = pytest.mark.anyio
_run = subprocess.run


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Host:
    """One pull request on a code host, as `gh api` shows it. Any other call of `gh` fails the test."""

    def __init__(self) -> None:
        self.comments: list[dict[str, Any]] = []
        self.calls: list[list[str]] = []
        self.author = "dev-one"

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] != "gh":
            return _run(args, **kwargs)
        self.calls.append(args)
        given = kwargs.get("input")
        assert (given is not None) or kwargs.get("stdin") is subprocess.DEVNULL, "a read would eat protocol frames"
        assert args[:4] == ["gh", "api", "--hostname", "git.example.test"], args
        (path,) = [arg for arg in args[4:] if arg.startswith("repos/")]
        return subprocess.CompletedProcess(args, 0, self.answer(path, given), "")

    def answer(self, path: str, given: str | None) -> str:
        if path == "repos/acme/widgets/pulls/42":
            return json.dumps({"id": 42, "html_url": PR})
        assert path == "repos/acme/widgets/issues/42/comments" and given is not None, path
        return json.dumps(self.add(json.loads(given)["body"]))

    def add(self, body: str, author: str | None = None) -> dict[str, Any]:
        """A comment that stands from now on."""
        number = 900 + len(self.comments)
        at = f"2026-01-02T03:{len(self.comments):02}:00Z"
        made = {
            "id": number,
            "html_url": f"{PR}#issuecomment-{number}",
            "user": {"login": author or self.author},
            "created_at": at,
            "updated_at": at,
            "body": body,
        }
        self.comments.append(made)
        return made


@pytest.fixture
def host(tmp_path, monkeypatch) -> Host:
    """An empty pull request, in a repository whose tickets are in a tracker that has no public ones."""
    use_config(monkeypatch, tmp_path, "rich")
    made = Host()
    monkeypatch.setattr(comment.subprocess, "run", made)
    return made


# ---- the form of the last release, and who reads it -----------------------------------------------------------------

COVERAGE = f"""<details>

<summary>Review coverage</summary>

```text
REVIEW_BASE_SHA: {BASE}
REVIEWED_SHA: {SHA}
REVIEW_MODEL_REQUESTED: standard
REVIEW_EFFORT: high
```

</details>"""
LABELS = ("REVIEW_BASE_SHA", "REVIEWED_SHA", "REVIEW_MODEL_REQUESTED", "REVIEW_EFFORT")

TODAY: dict[str, tuple[str, str]] = {
    "coverage": (COVERAGE, ""),
    "acceptance": ("Both checks pass.", "- AC1: `test_rows` passed\n- AC2: needs the live site"),
}
"""What release 1.64.0's text tells an agent to give `pr_comment`: the comment and its half for an agent."""


def as_retro_reads_it(made: dict[str, Any]) -> dict[str, Any]:
    """The comment as a retro's own query gives it, read by the code that reads a pull request's comments."""
    node = {"id": "I1", "createdAt": made["created_at"], "body": made["body"], "author": made["user"]}
    return outcomes.classify_comment(node, "issue")


@pytest.mark.parametrize("form", TODAY)
async def test_a_retro_takes_each_comment_of_the_last_release_for_an_agents_and_finds_its_session(host, form):
    said, detail = TODAY[form]
    answer = await server.pr_comment(PR, said, SESSION, agent_detail=detail)

    (made,) = host.comments
    assert set(answer) == {"url", "id", "session", "scrub"} and answer["id"] == made["id"], answer
    read = as_retro_reads_it(made)
    assert (read["author_kind"], read["session_id"]) == ("agent", SESSION)
    assert read["body"].startswith(said) and detail in read["body"]


@pytest.mark.parametrize("form", TODAY)
async def test_a_retro_tags_such_a_comment_as_feedback_only_when_another_person_opened_the_pull_request(
    host, tmp_path, form
):
    said, detail = TODAY[form]
    await server.pr_comment(PR, said, SESSION, agent_detail=detail)
    read = as_retro_reads_it(host.comments[0])
    for opened_by, tagged in (("dev-one", 0), ("dev-two", 1)):
        pull = {"repo": "acme/widgets", "number": 42, "author": opened_by, "comments": [read]}
        assert retro.write_comment_batches([pull], tmp_path)["to_tag"] == tagged


@pytest.mark.parametrize("form", TODAY)
async def test_a_comment_of_the_last_release_opens_no_record_so_a_reader_by_heading_finds_none(host, form):
    said, detail = TODAY[form]
    await server.pr_comment(PR, said, SESSION, agent_detail=detail)
    body = host.comments[0]["body"]
    assert records.parse(body) is None
    assert records.index([{"id": "900", "created": "2026-01-02T03:00:00Z", "body": body}], PR) == []


async def test_the_coverage_comment_holds_each_of_its_labels_once_on_a_line_of_its_own(host):
    await server.pr_comment(PR, COVERAGE, SESSION)
    found = re.findall(r"^([A-Z_]+): (\S+)$", host.comments[0]["body"], re.MULTILINE)
    assert found == [*zip(LABELS, (BASE, SHA, "standard", "high"), strict=True)]


RETRO_READS = """
import json, sys
from pathlib import Path
from sy_tools.pr import outcomes

assert Path(outcomes.__file__).is_relative_to(Path.cwd()), outcomes.__file__
print(json.dumps([outcomes.classify_comment(node, "issue") for node in json.load(sys.stdin)]))
"""


def read_by_the_release(bodies: list[str]) -> list[dict[str, Any]]:
    """What release 1.64.0's own reader of a pull request's comments makes of each body."""
    nodes = [{"id": str(n), "createdAt": "2026-01-02T03:00:00Z", "body": body} for n, body in enumerate(bodies)]
    done = _run(
        [sys.executable, "-c", RETRO_READS],
        cwd=RELEASE,
        input=json.dumps(nodes),
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@release
async def test_release_1_64_0_reads_its_own_form_the_same_way(host):
    for said, detail in TODAY.values():
        await server.pr_comment(PR, said, SESSION, agent_detail=detail)
    bodies = [made["body"] for made in host.comments]
    assert [(read["author_kind"], read["session_id"]) for read in read_by_the_release(bodies)] == [
        ("agent", SESSION),
        ("agent", SESSION),
    ]

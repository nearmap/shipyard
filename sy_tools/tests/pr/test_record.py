"""What ship leaves on a pull request about its review and its acceptance checks, and who reads it.

`Host` stands in for the code host behind `gh`: it keeps the comments of one pull request, and no test reaches a real
one.
"""

from __future__ import annotations

from collections.abc import Callable
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

import anyio
import pytest

from sy_tools import records, retro, server
from sy_tools.pr import comment, outcomes
from sy_tools.pr import record as pr_record
from sy_tools.tests.test_records import HOSTILE
from sy_tools.tests.tracker.test_mixed_versions import RELEASE, release
from sy_tools.tests.tracker.test_stand_in import new_ticket, stand_in, use_config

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
        self.visibility: str | None = "private"
        self.lost: list[str] = []
        """What the next posts end in: `after`, `before` or an error of the host."""
        self.shows = True
        """Whether a read shows the comments."""
        self.on_post: Callable[[], object] = lambda: None

    def __call__(self, args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        if args[0] != "gh":
            return _run(args, **kwargs)
        self.calls.append(args)
        given = kwargs.get("input")
        assert (given is not None) or kwargs.get("stdin") is subprocess.DEVNULL, "a read would eat protocol frames"
        assert args[:4] == ["gh", "api", "--hostname", "git.example.test"], args
        (path,) = [arg for arg in args[4:] if arg.startswith("repos/")]
        ends = self.lost.pop(0) if given is not None and self.lost else ""
        if ends.startswith("gh: "):
            return subprocess.CompletedProcess(args, 1, "", ends)
        said = "" if ends == "before" else self.answer(path.lower(), given, args)
        if ends:
            raise subprocess.TimeoutExpired(args, 30)
        return subprocess.CompletedProcess(args, 0, said, "")

    def answer(self, path: str, given: str | None, args: list[str]) -> str:
        if path == "repos/acme/widgets/pulls/42":
            repo = {"full_name": "acme/widgets"} | ({"visibility": self.visibility} if self.visibility else {})
            return json.dumps({"id": 42, "html_url": PR, "base": {"repo": repo}, "head": {"repo": {}}})
        if path == "repos/acme/widgets/issues/42/comments?per_page=100":
            assert given is None and args[4:7] == ["--paginate", "--jq", ".[]"], args
            return "".join(f"{json.dumps(made)}\n" for made in self.comments if self.shows)
        assert path == "repos/acme/widgets/issues/42/comments" and given is not None, path
        body = json.loads(given)["body"]
        assert len(body) <= 65_536, "the host takes no longer comment"
        self.on_post()
        return json.dumps(self.add(body))

    @property
    def posts(self) -> int:
        return sum("POST" in call for call in self.calls)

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
    for name, value in (("user.name", "Ana Smith"), ("user.email", "ana@example.com")):
        _run(["git", "-C", str(tmp_path / "repo"), "config", name, value], check=True)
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


# ---- the record: written --------------------------------------------------------------------------------------------

TICKET = "https://tickets.example.test/browse/PROJ-7"
CHECKS = [
    {"id": "AC1", "result": "passed", "evidence": "test_rows"},
    {"id": "AC2", "result": "not run", "evidence": "needs the live site"},
]
DETAIL = f"```text\nREVIEW_BASE_SHA: {BASE}\nREVIEW_MODEL_REQUESTED: standard\nREVIEW_EFFORT: high\n```"
SAID = "The review covers the whole change. One check waits for the live site."


def pr_record_of(sha: str = SHA, **fields: Any) -> dict[str, Any]:
    """A `record` argument, whose source is a ticket of a private tracker."""
    body = {"reviewed_sha": sha, "checks": CHECKS, **fields}
    return {"kind": "pr", "fields": body, "sources": [{"what": "spec", "ref": TICKET}]}


async def save(record: dict[str, Any], said: str = SAID, detail: str = DETAIL, url: str = PR) -> dict[str, Any]:
    return await server.pr_comment(url, said, SESSION, agent_detail=detail, record=record)


async def refused(record: dict[str, Any], said: str = SAID, detail: str = DETAIL, **more: Any) -> str:
    """The message `pr_comment` refuses with."""
    with pytest.raises(server.ToolError) as raised:
        await server.pr_comment(more.pop("url", PR), said, SESSION, agent_detail=detail, record=record, **more)
    return str(raised.value)


async def found(url: str = PR) -> list[records.Found]:
    """What a later step that reads the pull request gets."""
    thread = await pr_record.Store().read_comments(url)
    return records.index(thread["comments"], thread["issue"])


def copies(tmp_path: Path) -> list[Path]:
    """Every finished comment that is still kept on disk."""
    return sorted(tmp_path.rglob("records/*.json"))


async def test_a_record_is_saved_and_the_next_reader_gets_its_fields(host, tmp_path):
    saved = await save(pr_record_of())

    (made,) = host.comments
    assert (saved["kind"], saved["name"], saved["state"]) == ("pr", SHA, "checked"), saved
    assert (saved["id"], saved["comment_id"], saved["url"]) == (PR, "900", made["html_url"])
    assert saved["session"] == SESSION and "warnings" not in saved and "left_out" not in saved, saved
    top, data = made["body"].split("```json\n")
    assert top == (
        f"# Review and acceptance — {SHA}\n\n{SAID}\n\n<details>\n\n"
        "<summary>Below this line: for a future agent session, not for your judgment.</summary>\n\n"
        f"- REVIEWED_SHA: `{SHA}`\n\nchecks:\n\n- AC1 (passed): `test_rows`\n- AC2 (not run): needs the live site\n\n"
        f"{DETAIL}\n\n"
    )
    assert data.endswith(f"\n```\n\n</details>\n\n<!-- shipyard:agent session={SESSION} -->")
    (read,) = await found()
    assert (read.state, read.edited, read.author, read.comment) == ("checked", False, "dev-one", "900")
    assert read.record and read.record.model_dump()["body"] == {"reviewed_sha": SHA, "checks": CHECKS}
    assert (read.record.on, read.record.for_, read.record.sources[0].ref) == (PR, "Ana Smith", TICKET)
    assert copies(tmp_path) == [], "a save that stands needs no copy"


@pytest.mark.parametrize("text", HOSTILE)
async def test_a_record_with_hostile_text_in_a_field_reads_back_as_it_was_given(host, text):
    saved = await save(pr_record_of(checks=[{"id": "AC1", "result": "failed", "evidence": text}]))
    assert saved["state"] == "checked", saved
    (read,) = await found()
    assert read.record and read.record.model_dump()["body"]["checks"][0]["evidence"] == text


async def test_a_broken_one_is_refused_with_every_fault_at_once_and_nothing_is_posted(host):
    record = {
        "kind": "pr",
        "fields": {"reviewed_sha": "HEAD", "checks": [{"id": "AC 1", "result": "ok", "evidence": "/tmp/out.txt"}]},
        "sources": [{"what": "plan", "ref": "a b"}],
    }
    says = [
        "human: is empty",
        "agent_detail, line 2: names a path",
        "fields.checks.0.evidence: names a path",
        "fields.reviewed_sha: must be a full commit SHA",
        "fields.checks.0.id: must be an id",
        "fields.checks.0.result: ",
        "sources.0.what: must be one of",
        "sources.0.ref: must be a URL with http or https",
    ]
    detail = "CI: green\nlog: /home/ana/ci.log"
    message = await refused(record, " ", detail)
    assert message.startswith("Nothing was posted. Correct this") and "without `record`" not in message
    assert [part for part in says if part not in message] == [], message
    assert "ana" not in message
    checked = await server.record_check(record, PR, " ", detail)
    assert checked["valid"] is False and len(checked["errors"]) == len(says), checked
    assert host.posts == 0


async def test_a_record_is_for_this_tool_alone_and_never_a_reply(host):
    assert "leave `reply_to` or `record` out" in await refused(pr_record_of(), reply_to=5)
    assert "only `post-comment` saves a run" in await refused({"kind": "run", "fields": {}})
    assert "only `report-ledger` saves" in await refused({"kind": "report", "fields": {}})
    for kind in ("later", None, ["pr"]):
        assert "is `pr`" in await refused({"kind": kind, "fields": {}})
    assert "not a pull request URL" in await refused(
        pr_record_of(), url="https://git.example.test/acme/widgets/issues/42"
    )
    with pytest.raises(server.ToolError, match="lowercase UUID"):
        await server.pr_comment(PR, SAID, "me", record=pr_record_of())
    assert host.calls == []


# ---- what a public pull request leaves out, and what none may hold --------------------------------------------------


@pytest.mark.parametrize(
    ("visibility", "why"),
    [
        ("public", "The repository is public, so"),
        (None, "Whether the repository is public is not known, so"),
        ("PRIVATE?", "Whether the repository is public is not known, so"),
    ],
)
async def test_where_anybody_may_read_it_the_record_names_no_person_ticket_or_source(host, visibility, why):
    """The tickets of this repository are in a private tracker, which says nothing of its pull requests."""
    host.visibility = visibility
    saved = await save(pr_record_of())

    assert saved["state"] == "checked" and saved["left_out"].startswith(why), saved
    body = host.comments[0]["body"]
    assert [word for word in ("Ana", "Smith", "example.com", "PROJ-7", "tickets.") if word in body] == [], body
    (read,) = await found()
    assert read.record and (read.record.on, read.record.for_, read.record.sources) == (PR, None, [])


@pytest.mark.parametrize("visibility", ["private", "internal"])
async def test_only_a_plain_private_or_internal_keeps_them(host, visibility):
    host.visibility = visibility
    assert "left_out" not in await save(pr_record_of())
    (read,) = await found()
    assert read.record and read.record.for_ == "Ana Smith" and len(read.record.sources) == 1


async def test_a_text_kept_while_the_repository_was_private_goes_out_without_names_once_it_is_public(host):
    host.lost = ["before"]
    await refused(pr_record_of())
    host.visibility = "public"
    saved = await save(pr_record_of())
    assert saved["state"] == "checked" and "left_out" in saved, saved
    assert len(host.comments) == 1 and "Ana" not in host.comments[0]["body"] and TICKET not in host.comments[0]["body"]


async def test_nothing_is_said_to_be_left_out_of_a_comment_that_names_them(host):
    host.lost = ["after"]
    await refused(pr_record_of())
    host.visibility = "public"
    again = await save(pr_record_of())
    assert (again["state"], again["already_saved"]) == ("checked", True) and "left_out" not in again, again
    assert TICKET in host.comments[0]["body"], "it was posted while the repository was private"


LOCAL = [
    "/home/ana/work/out.txt",
    "see `/Users/ana/x.log`.",
    "/tmp/run/log.txt",
    "~/notes.md",
    r"C:\Users\ana\out.txt",
    "file:///home/ana/x.html",
    "{repo}/app.py",
    "{scratch}/run.log",
]
NOT_LOCAL = [
    "GET /api/v2/rows",
    "/sy:ship PROJ-7",
    "https://ci.example.test/home/ana/runs/7",
    "sy_tools/tests/pr/test_record.py::test_rows",
    "run 0b6c2f8e-5a1d-4f7e-9c3b-2d8e1a4f6b70, ops@example.com, 3/4 and ~2 s",
    "db_password='north/south-9' at https://db.example.test/a",
    "clone ssh://git@db.example.test/a, or postgres://app:$DB_PASSWORD@db.example.test/a",
    "a `(local path)` was cut here",
]


def here(text: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    """`text` with this machine's own folders, at places that no list of usual ones has."""
    folders = {"{repo}": tmp_path / "srv" / "checkout", "{scratch}": tmp_path / "srv" / "work"}
    for name, folder in folders.items():
        if name in text:
            monkeypatch.setattr(pr_record.cleaning, "_LOCAL", re.compile("(?!)"))
            monkeypatch.setattr(pr_record.config, "resolved_root", lambda: folders["{repo}"])
            monkeypatch.setattr(pr_record.config, "main_checkout", lambda: folders["{repo}"])
            monkeypatch.setattr(pr_record.config, "get", lambda key: str(folders["{scratch}"]))
            return text.replace(name, str(folder))
    return text


def given(field: str, text: str) -> pr_record.record_save.Request:
    """A request that has `text` in one field or half, and nothing else that could be a fault."""
    record = pr_record_of(checks=[{**CHECKS[0], **({"evidence": text} if field == "evidence" else {})}])
    record["sources"] = [{"what": "other", "ref": text}] if field == "ref" else []
    halves = [text if field == half else "Fine." for half in ("human", "agent_detail")]
    return pr_record.record_save.Request(record, *halves)


@pytest.mark.parametrize("field", ["human", "agent_detail", "evidence", "ref"])
@pytest.mark.parametrize("text", LOCAL)
def test_a_path_of_this_machine_is_refused_in_each_field_and_half(host, tmp_path, monkeypatch, field, text):
    request = given(field, here(text, tmp_path, monkeypatch))
    named = {"evidence": "fields.checks.0.evidence", "ref": "sources.0.ref"}.get(field, field)
    (fault,) = pr_record.faults(request)
    assert fault.startswith(f"{named}: names a path of this machine")


@pytest.mark.parametrize("field", ["human", "agent_detail", "evidence", "ref"])
@pytest.mark.parametrize("text", NOT_LOCAL)
def test_an_address_an_id_and_a_path_of_the_repository_may_stand_anywhere(host, field, text):
    assert pr_record.faults(given(field, text)) == []


CREDENTIALS = [
    "clone https://ana:n0rth/x@db.example.test/a now",
    "gave ghp_" + "a1B2" * 9 + " back",
    "sent Bearer " + "a1B2" * 9 + " along",
    "-----BEGIN PRIVATE KEY-----\nMIIx\n-----END PRIVATE KEY-----",
    "posts to https://hooks.slack.com/services/T0/B0/" + "a1B2" * 6 + " now",
    "posts to https://discord.com/api/webhooks/12345/" + "a1B2" * 6 + " now",
    "ran `curl -u ana:n0rthpass1 https://api.example.test`",
    "clone https://" + "a1B2" * 10 + "@git.example.test/a.git",
    "clone https://" + "a1B2" * 10 + ":@git.example.test/a.git",
    "clone https:\\/\\/ana:n0rth@git.example.test\\/a.git",
    "clone https:\\/\\/" + "a1B2" * 10 + "@git.example.test\\/a.git",
    "url=`amqp://ana:n0rth@5/x@mq.example.test/a`",
    "opens `http://api:8080/cb?next=https://ana:n0rth@git.example.test/a`",
    "gave dckr_pat_a_B2-" + "a1B2" * 6 + " back",
    "sent `Cookie: id=" + "a1B2" * 6 + "; Path=/` along",
    "sent `Cookie: secure-id=" + "a1B2" * 6 + "` along",
    "sent `Basic " + "a1B2" * 6 + "==` along",
    "ran `curl -u admin:letmein https://api.example.test`",
    "ran `curl --user admin:correct-horse https://api.example.test`",
    "ran `curl -su admin:12345 https://api.example.test`",
    "sent `Cookie: a=b, session=" + "a1B2" * 6 + "` along",
    'sent `Cookie: session="' + "a1B2" * 6 + '"` along',
]
NAMES_AND_STAND_INS = [
    "`tests/test_npm.py::test_npm_install_uses_the_lockfile` passed",
    "`test_pat_is_refused_when_it_has_expired` and `hf_hub_download_retries` passed",
    "`test_ghp_token_is_refused_in_a_record` passed",
    "`npm_config_legacy_peer_deps=true` is gone, `sk_test_mode_is_off_in_production` too",
    "the response sets `Set-Cookie: SameSite=Lax; Path=/`",
    "`curl -u ana:$PASS`, `curl -u ana:<password>` and `docker run -u 1000:1000` are documented",
    "`curl -u ana:$(pass show api)` is documented, and `date -u +%Y-%m-%dT%H:%M:%SZ` printed the time",
    '`docker run --rm --user "$(id -u):$(id -g)" app` passed',
    "`postgres://app:$password@db` and `postgres://app:...@db` are read, `postgres://app:%(password)s@db` is filled",
    "`postgres://app:%s@db` is filled, and `redis://:$redis_password@cache` is read",
    "`ssh://git@git.example.test/a/b.git` works",
    "`https:\\/\\/ana:$PASS@git.example.test\\/a.git` and `https://ana@git.example.test/a.git` are documented",
]
MEANT = [
    "reads `postgres://db:5432/app?x=a@b`",
    "opens `http:\\/\\/api:8080\\/@scope\\/pkg`",
    "Basic tests/unit/test_login2.py passes",
    "Bearer test_auth2_is_refused_here passes",
    "sends `Cookie: theme=dark`",
    "Cookie: theme=dark in tests/unit/test_login2.py is read",
    "`https://user:password@example.test` stands in the manual",
    "`docker run -u app:1000` starts",
    "`docker run -u app:staff` starts",
    "`curl -u user:password https://api.example.test` stands in the manual",
]


@pytest.mark.parametrize("field", ["human", "agent_detail", "evidence"])
@pytest.mark.parametrize("text", CREDENTIALS)
async def test_a_credential_that_its_form_gives_away_is_refused_and_not_shown(host, field, text):
    (fault,) = pr_record.faults(given(field, text))
    assert (
        "holds what looks like a credential, `" in fault and "(credential)" in fault and "say it in words" in fault
    ), fault
    assert "n0rth" not in fault and "a1B2" not in fault and "MIIx" not in fault, fault


@pytest.mark.parametrize("text", NAMES_AND_STAND_INS)
def test_a_tests_name_and_what_stands_in_for_a_credential_pass(host, text):
    assert pr_record.faults(given("evidence", text)) == [] == pr_record.warnings(given("evidence", text), str)


@pytest.mark.parametrize("text", MEANT)
def test_what_may_be_a_credential_or_may_be_meant_so_is_only_named(host, text):
    assert pr_record.faults(given("evidence", text)) == []
    (warning,) = pr_record.warnings(given("evidence", text), str)
    assert "may stand for a credential" in warning, warning


@pytest.mark.parametrize("found", ["/home/ana/out.txt", "ghp_" + "a1B2" * 9])
def test_a_refusal_shows_the_words_around_what_stands_in_backticks(host, found):
    (fault,) = pr_record.faults(given("human", f"The log `{found}` is new."))
    assert re.search(r"`log \((?:local path|credential)\) is`", fault), fault


async def test_a_value_beside_a_credentials_name_is_saved_and_named(host):
    evidence = "with password=north-9-south it passed"
    record = pr_record_of(checks=[{**CHECKS[0], "evidence": evidence}])
    checked = await server.record_check(record, "", SAID, "x")
    saved = await save(record, "Nothing in `token: str` is one.")
    assert host.posts == 1 and saved["state"] == "checked" and checked["valid"] is True
    for told in (saved["warnings"], checked["warnings"][:1]):
        (warning,) = told
        assert warning.startswith("fields.checks.0.evidence: `password= (credential) it` may stand for"), warning
        assert "north" not in warning


async def test_a_refusal_shows_the_words_around_a_path_and_no_credential_that_this_process_holds(host, monkeypatch):
    monkeypatch.setenv("SY_TEST_PR_TOKEN", "old-horse-1")
    message = await refused(pr_record_of(), "took old-horse-1 /tmp seconds")
    assert "old-horse-1" not in message and "`<REDACTED:SY_TEST_PR_TOKEN> (local path) seconds`" in message, message


async def test_a_home_folder_in_no_usual_place_is_a_path_of_this_machine_too(host, tmp_path, monkeypatch):
    home = tmp_path / "people" / "ana"  # one that a save may make its folder in
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(pr_record.cleaning, "_LOCAL", re.compile("(?!)"))
    message = await refused(pr_record_of(), f"The log is in {home}/out.txt now.")
    assert "human: names a path of this machine, `in (local path) now.`" in message, message


async def test_a_check_that_stands_twice_is_refused_and_a_record_without_checks_is_told_so(host):
    message = await refused(pr_record_of(checks=[CHECKS[0], CHECKS[0]]))
    assert "fields.checks.1.id: `AC1` stands on an earlier check" in message
    (warning,) = (await save(pr_record_of(checks=[])))["warnings"]
    assert warning.startswith("`checks` is empty")


async def test_a_comment_under_the_records_heading_without_a_record_is_refused(host):
    with pytest.raises(server.ToolError, match="Give its fields as `record`"):
        await server.pr_comment(PR, f"# Review and acceptance — {SHA}\n\nDone.", SESSION)
    assert host.calls == []


@pytest.mark.parametrize("visibility", ["public", "private"])
async def test_such_a_path_stops_the_save_on_every_pull_request(host, visibility):
    host.visibility = visibility
    message = await refused(pr_record_of(), f"{SAID}\n\nThe log is /home/ana/out.txt.")
    assert "human, line 3: names a path of this machine" in message and host.posts == 0, message


async def test_a_marker_that_the_caller_wrote_is_refused(host):
    forged = "<!-- shipyard:agent session=0 -->"
    message = await refused(pr_record_of(checks=[{**CHECKS[0], "evidence": forged}]), SAID, forged)
    assert "agent_detail: holds a shipyard:agent marker" in message, message
    assert "fields.checks.0.evidence: holds a shipyard:agent marker" in message, message
    assert host.posts == 0


# ---- a lost reply, two sessions, the size ---------------------------------------------------------------------------


@pytest.mark.parametrize("ends", ["after", "before"], ids=["it had arrived", "it had not"])
@pytest.mark.parametrize("url", [PR, f"{PR}/", PR.replace("acme/widgets", "Acme/Widgets")])
async def test_the_same_call_after_a_lost_reply_leaves_one_comment_however_the_url_is_spelled(
    host, tmp_path, ends, url
):
    host.lost = [ends]
    message = await refused(pr_record_of())
    assert message.startswith("It is not known whether the comment was posted."), message
    assert "look for this session's" not in message, "the tool looks for it itself"

    again = await save(pr_record_of(), url=url)

    assert again["state"] == "checked" and again.get("already_saved", False) is (ends == "after"), again
    assert (again["id"], again["url"]) == (PR, f"{PR}#issuecomment-900")
    assert len(host.comments) == 1 and copies(tmp_path) == []
    assert (await save(pr_record_of(), url=url))["already_saved"] is True and len(host.comments) == 1


async def test_a_refusal_by_the_host_is_told_apart_from_a_lost_reply(host, tmp_path):
    host.lost = ["gh: Resource not accessible (HTTP 403)"]
    message = await refused(pr_record_of())
    assert message.startswith("Nothing was posted: the tracker refused the comment."), message
    assert "HTTP 403" in message and "pull request" in message and copies(tmp_path) == []
    host.lost = ["gh: Bad Gateway (HTTP 502)"]
    assert (await refused(pr_record_of())).startswith("It is not known whether the comment was posted.")
    assert (await save(pr_record_of()))["state"] == "checked" and len(host.comments) == 1


@pytest.mark.parametrize("ends", ["", "after"], ids=["it was confirmed", "the reply was lost"])
async def test_a_credential_that_came_after_the_comment_stood_is_named_with_its_url(host, monkeypatch, ends):
    host.lost = [ends] if ends else []
    said = f"{SAID} It used hunter2hunter2."
    if ends:
        await refused(pr_record_of(), said)
    else:
        assert "warnings" not in await save(pr_record_of(), said)
    monkeypatch.setenv("SY_TEST_TOKEN", "hunter2hunter2")

    for _ in range(2):
        again = await save(pr_record_of(), said)
        assert again["already_saved"] is True and len(host.comments) == 1, again
        assert again["warnings"][0].startswith(f"A credential that `scrub` names stands in {PR}#issuecomment-900, ")
        assert "causes" not in again and "read_id" not in again, "these are for code"


async def test_a_comment_that_no_read_shows_yet_is_not_posted_again(host):
    host.shows = False
    host.visibility = "public"
    first = await save(pr_record_of())
    assert first["state"] == "unconfirmed" and first["left_out"], first
    assert (await save(pr_record_of()))["state"] == "unconfirmed" and len(host.comments) == 1
    host.shows = True
    assert (await save(pr_record_of()))["state"] == "checked" and len(host.comments) == 1


async def test_two_sessions_on_one_commit_both_keep_their_text_and_each_answer_is_about_its_own(host, tmp_path):
    """A record of an event has no version, so there is no clash: the newest is the current one."""
    theirs = {"kind": "pr", "fields": {"reviewed_sha": SHA, "checks": []}}
    answers: dict[str, dict[str, Any]] = {}

    async def one(name: str, record: dict[str, Any]) -> None:
        answers[name] = await save(record, name)

    async with anyio.create_task_group() as group:
        for name, record in (("Mine.", pr_record_of()), ("Theirs.", theirs), ("Mine.", pr_record_of())):
            group.start_soon(one, name, record)

    assert len(host.comments) == 2, "the same call twice is one comment"
    assert {read.state for read in await found()} == {"checked"} and copies(tmp_path) == []
    for name, answer in answers.items():
        (made,) = [made for made in host.comments if str(made["id"]) == answer["comment_id"]]
        assert answer["state"] == "checked" and f"\n\n{name}\n\n" in made["body"], answer


async def test_a_save_from_another_machine_between_the_read_and_the_post_loses_nothing(host):
    host.on_post = lambda: host.comments or host.add("A person's comment.", "dev-two")
    saved = await save(pr_record_of())
    assert (saved["state"], saved["comment_id"], len(host.comments)) == ("checked", "901", 2), saved


async def test_a_comment_that_is_too_long_is_refused_before_it_is_sent_and_the_longest_goes(host):
    spare = pr_record.Store.body_limit
    assert spare == 65_536 - len(f"\n\n<!-- shipyard:agent session={SESSION} -->")
    await server.pr_comment(PR, "x" * spare, SESSION)
    assert len(host.comments[0]["body"]) == 65_536
    with pytest.raises(server.ToolError, match=f"the limit is {spare}"):
        await server.pr_comment(PR, "x" * (spare + 1), SESSION)
    message = await refused(pr_record_of(), "x" * spare)
    assert f"the limit is {spare}" in message and message.startswith("Nothing was posted."), message
    assert host.posts == 1


# ---- the check before the save --------------------------------------------------------------------------------------


async def test_the_check_prints_the_form_and_judges_by_the_pull_requests_own_limit(host):
    form = (await server.record_check({"kind": "pr"}))["form"]
    assert form.startswith("Heading, which code writes: # Review and acceptance — <id>\n")
    assert "`reviewed_sha` (full SHA)" in form and '"passed", "failed", "not run"' in form and "`sources`" in form

    checked = await server.record_check(pr_record_of(), PR, SAID, DETAIL)
    assert (checked["valid"], checked["errors"]) == (True, []), checked
    assert checked["limit"] == pr_record.Store.body_limit, "not the limit of the tracker that holds the ticket"
    assert "is or may be public" in checked["warnings"][0]
    assert host.calls == [], "a check asks the code host nothing"
    await save(pr_record_of())
    write = re.compile(r'"write": "[0-9a-f]+"')
    posted = host.comments[0]["body"].partition("\n\n<!-- shipyard:agent")[0]
    assert write.sub("", Path(checked["path"]).read_text(encoding="utf-8")).strip() == write.sub("", posted)
    assert (await server.record_check(pr_record_of(), "", SAID, DETAIL))["valid"] is True, "without a pull request yet"


# ---- the record: read -----------------------------------------------------------------------------------------------


async def test_a_later_step_can_cut_the_half_for_an_agent_out_of_what_it_reads(host):
    await save(pr_record_of())
    (entry,) = (await pr_record.Store().read_comments(PR))["comments"]
    half = server._agent_half(entry["body"])
    assert half.startswith(f"- REVIEWED_SHA: `{SHA}`\n") and half.endswith("\n```") and SAID not in half


async def test_a_later_fix_gets_a_record_of_its_own_and_the_newest_is_the_current_one(host):
    await save(pr_record_of())
    await save(pr_record_of(BASE), "The fix is covered too.")
    assert [(read.name, read.state) for read in await found()] == [(SHA, "checked"), (BASE, "checked")]


async def test_beside_comments_of_the_last_release_and_of_people_only_the_record_is_one(host):
    for said, detail in TODAY.values():
        await server.pr_comment(PR, said, SESSION, agent_detail=detail)
    host.add("## Review and acceptance\n\nLooks good to me.", "dev-two")
    await save(pr_record_of())
    host.add(f"> # Review and acceptance — {SHA}\n\nWhy not AC2?", "dev-two")
    (read,) = await found()
    assert read.state == "checked"


async def test_a_record_that_was_changed_after_it_was_posted_says_so(host):
    await save(pr_record_of())
    (made,) = host.comments
    made["body"] = made["body"].replace("The review covers", "The review does not cover").replace("\n", "\r\n")
    made["updated_at"] = "2026-01-05T00:00:00Z"
    (read,) = await found()
    assert read.edited is True and not records.usable(read) and "edited after it was saved" in str(read.warning)


@pytest.mark.parametrize("odd", ["not a comment", {"body": "x"}, None])
async def test_a_thread_that_cannot_be_read_whole_stops_the_save(host, odd):
    await save(pr_record_of())
    host.comments.append(odd)
    message = await refused(pr_record_of(BASE))
    assert message.startswith("Nothing was posted: ") and "shape that cannot be read" in message, message
    assert host.posts == 1


async def test_a_retro_takes_the_record_for_an_agents_and_finds_its_session(host):
    await save(pr_record_of())
    read = as_retro_reads_it(host.comments[0])
    assert (read["author_kind"], read["session_id"]) == ("agent", SESSION)


async def test_the_reviewed_sha_stands_in_the_text_under_the_label_of_the_last_release(host):
    """Code writes this one. What else the review ran with is the agent's text, and nothing reads that by a label."""
    await save(pr_record_of(), detail="x")
    text = host.comments[0]["body"].split("```json")[0]
    assert re.findall(r"^- REVIEWED_SHA: `(\w+)`$", text, re.MULTILINE) == [SHA]


@release
async def test_release_1_64_0_reads_a_pull_request_that_this_version_opened(host):
    host.visibility = "public"
    await save(pr_record_of())
    (read,) = read_by_the_release([host.comments[0]["body"]])
    assert (read["author_kind"], read["session_id"]) == ("agent", SESSION)
    # Its sessions look for these words in the text, and its cut of a comment keeps them.
    assert [label for label in LABELS if f"{label}: " not in read["body"]] == []


async def test_from_the_run_record_one_gets_to_the_plan_the_pull_request_its_record_and_the_logs(
    host, tmp_path, monkeypatch
):
    held = stand_in(tmp_path / "state", "markdown", "First Person")
    monkeypatch.setattr(server.tracker, "adapter", lambda: held)
    issue = await new_ticket(held)
    plan = await server.post_comment(issue, "# Execution Plan v1\n\nWhy.", "- resolves bail: none")
    logs = [await server.post_log(issue, title, {"runs": 1}) for title in ("Claude Code usage", "Claude Code metrics")]
    left = await save(pr_record_of())
    sources = [("spec", plan), ("pr record", left), ("usage log", logs[0]), ("metrics log", logs[1])]
    fields = {"approach": "spec", "pr": PR, "reviewed_sha": SHA, "room_findings": [], "decisions": []}
    record = {"kind": "run", "fields": fields, "sources": [{"what": w, "ref": at["url"]} for w, at in sources]}

    saved = await server.post_comment(issue, "Shipped.", "CI: green", record)

    assert saved["state"] == "checked" and "warnings" not in saved, saved
    comments = (await held.read_comments(issue))["comments"]
    (run,) = [read for read in records.index(comments, issue) if read.kind == "run"]
    assert run.record
    named = {source.what: source.ref for source in run.record.sources}
    body = run.record.model_dump()["body"]
    thread = await pr_record.Store().read_comments(body["pr"])
    (reached,) = [entry for entry in thread["comments"] if entry["url"] == named["pr record"]]
    read = records.parse(reached["body"])
    assert read and (read.state, read.name) == ("checked", body["reviewed_sha"])
    assert {named["spec"], named["usage log"], named["metrics log"]} <= {comment["url"] for comment in comments}

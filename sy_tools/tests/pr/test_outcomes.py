"""PR outcome rows from hand-written GraphQL responses; expected values are worked out by hand from the fixtures.

The one `live` case reads the code host `gh` is signed in to and is deselected by default: run it with
`pixi run pytest -m live`.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
import json
from pathlib import Path
import subprocess
from typing import Any
from urllib.parse import urlparse

import pytest

from sy_tools.pr import outcomes

FIXTURES = Path(__file__).parents[1] / "fixtures" / "pr_outcomes"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _fake_runner(calls: list[dict[str, Any]]) -> outcomes.Runner:
    """Serves the fixtures as the API would: the search without check contexts, which come back only by commit id."""
    contexts = {}

    def page(name: str) -> dict[str, Any]:
        data = _load(name)
        for pr in data["search"]["nodes"]:
            for n in pr.get("commits", {}).get("nodes", []):
                n["commit"]["id"] = "C_" + n["commit"]["oid"]
                if rollup := n["commit"]["statusCheckRollup"]:
                    contexts[n["commit"]["id"]] = rollup.pop("contexts")
        return data

    def run(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        calls.append(variables)
        if query is outcomes.REVERT_QUERY:
            data = _load("reverts.json")
            data["search"]["issueCount"] = len(data["search"]["nodes"])
            return data
        if query is outcomes.FAILED_CHECKS_QUERY:
            return {"nodes": [_failed_checks(i, contexts[i]) for i in variables["ids"]]}
        return page("prs_page2.json" if variables["after"] == "cursor-1" else "prs_page1.json")

    return run


def _failed_checks(commit_id: str, contexts: dict[str, Any]) -> dict[str, Any]:
    """The failed-checks answer for one commit, filtered as the server filters check runs by conclusion."""
    runs = [c for c in contexts["nodes"] if c.get("conclusion") in outcomes.FAILED_CHECK]
    cut = contexts["totalCount"] > len(contexts["nodes"])
    suite = {"checkRuns": {"totalCount": len(runs) + cut, "nodes": runs}}
    statuses = [c for c in contexts["nodes"] if c["__typename"] == "StatusContext"]
    return {"id": commit_id, "checkSuites": {"totalCount": 1, "nodes": [suite]}, "status": {"contexts": statuses}}


def _rows() -> dict[int, dict[str, Any]]:
    calls: list[dict[str, Any]] = []
    rows = outcomes.fetch("acme/widget", date(2026, 9, 1), "dev-one", _fake_runner(calls))
    assert [c.get("after", "ids") for c in calls] == [None, "cursor-1", "ids", None], "two PR pages, contexts, reverts"
    assert len(calls[2]["ids"]) == 2, "contexts are fetched for the two failed commits, not the green one"
    assert "author:dev-one" in calls[0]["q"] and "created:>=2026-09-01" in calls[0]["q"]
    return {r["number"]: r for r in rows}


def test_merged_pr_row_lifecycle_review_and_ci():
    row = _rows()[7]
    assert row["hours_to_merge"] == 10.0
    assert row["commit_shas"][0].startswith("c1c1") and len(row["commit_shas"]) == 3
    assert row["merge_commit_sha"].startswith("f00d")
    assert row["review_rounds"] == 2, "c1 and c3 got non-author reviews; the self-review and pending one do not count"
    assert row["reviews"] == {"COMMENTED": 2, "APPROVED": 1}
    assert row["ci_failed_commits"] == 2, "FAILURE and ERROR rollups count, SUCCESS does not"
    assert row["ci_failed_checks"] == {"lint": 2, "ci/legacy": 1}
    assert row["session_ids"] == ["sess-aaa", "sess-bbb"], "body trailer first, then the comment marker"
    assert row["approach_marker"] == "doit", "the plan's Approach line rides in the trailer paragraph"
    assert row["truncated"] == []


def test_comment_author_kinds():
    by_id = {c["id"]: c for c in _rows()[7]["comments"]}
    assert set(by_id) == {"I1", "I2", "T1", "R2"}, "empty review bodies are not comments"
    agent = by_id["I1"]
    assert (agent["author_kind"], agent["session_id"], agent["kind"]) == ("agent", "sess-bbb", "issue")
    assert by_id["I2"]["author_kind"] == "bot", "a [bot] login is a bot whatever its actor type"
    assert (by_id["R2"]["author_kind"], by_id["R2"]["kind"]) == ("bot", "review")
    assert (by_id["T1"]["author_kind"], by_id["T1"]["path"], by_id["T1"]["kind"]) == ("person", "src/size.py", "review")


def test_reverts_and_follow_ups():
    rows = _rows()
    assert rows[7]["reverted_by"] == [8, 11], "title revert and merge-SHA revert; not #70, not pre-merge #14"
    assert rows[7]["followed_up_by"] == [], "#9 cites #7 but is not the author's PR, so it is no follow-up"
    others = _load("reverts.json")["search"]["nodes"]
    assert outcomes.follow_ups(rows[7], others) == ([8, 11], [9]), "#10 cites the URL outside the 30-day window"
    assert (rows[12]["reverted_by"], rows[12]["followed_up_by"], rows[12]["hours_to_merge"]) == ([], [], None)


def test_unmerged_pr_with_truncated_commits():
    row = _rows()[12]
    assert row["truncated"] == ["commits"], "101 commits with one fetched must be flagged, not silently undercounted"
    assert (row["session_ids"], row["ci_failed_commits"], row["merge_commit_sha"]) == ([], 0, None)


def test_files_page_past_the_first_hundred():
    calls: list[dict[str, Any]] = []
    inner = _fake_runner(calls)

    def file(i: int) -> dict[str, Any]:
        return {"path": f"src/f{i:03}.py", "additions": 1, "deletions": 0}

    def run(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if query is outcomes.FILES_QUERY:
            calls.append(variables)
            page = {"hasNextPage": False, "endCursor": "files-2"}
            nodes = [file(i) for i in range(100, 130)]
            return {"repository": {"pullRequest": {"files": {"totalCount": 130, "pageInfo": page, "nodes": nodes}}}}
        data = inner(query, variables)
        if query is outcomes.PR_QUERY and variables["after"] is None:
            page = {"hasNextPage": True, "endCursor": "files-1"}
            nodes = [file(i) for i in range(100)]
            data["search"]["nodes"][0]["files"] = {"totalCount": 130, "pageInfo": page, "nodes": nodes}
        return data

    row = {r["number"]: r for r in outcomes.fetch("acme/widget", date(2026, 9, 1), "dev-one", run)}[7]
    sent = [c for c in calls if "number" in c]
    assert sent == [{"owner": "acme", "name": "widget", "number": 7, "after": "files-1", "first": 100}], sent
    assert [f["path"] for f in row["files"]] == [f"src/f{i:03}.py" for i in range(130)]
    assert row["truncated"] == [], "every file was paged in, so files is not truncated"


def test_fixture_rows_carry_files_and_no_links():
    rows = _rows()
    assert rows[12]["files"] == [{"path": "src/colours.py", "additions": 5, "deletions": 0}]
    assert (rows[7]["issue_keys"], rows[7]["doc_links"], rows[12]["issue_keys"]) == ([], [], [])


def test_issue_keys_come_from_the_title_branch_and_tracker_urls_only():
    body = (
        "Handles UTF-8 and SHA-256 input; WID-99 is mentioned in passing.\n"
        "Tracked in https://tracker.example.test/browse/WID-7 and https://git.example.test/acme/widgets/issues/31.\n"
        "Not https://git.example.test/acme/widgets/pull/5. Again https://tracker.example.test/browse/WID-42."
    )
    assert outcomes.issue_keys("Size widgets", "WID-42/sizing", body) == ["WID-42", "WID-7", "acme/widgets#31"]
    titles = {
        "Handle UTF-8 BOM": [],
        "UTF-8 BOM handling": [],
        "SHA-256 digests": [],
        "[AM-12] x": ["AM-12"],
        "AM-12 - x": ["AM-12"],
        "AM-12: x": ["AM-12"],
    }
    assert {t: outcomes.issue_keys(t, "main", "") for t in titles} == titles, "a title key counts only at the start"


def test_doc_links_keep_documents_only():
    body = (
        "Plan: [design](docs/design.md#goals), https://git.example.test/acme/widgets/wiki/Sizing-Notes, "
        "https://www.notion.so/acme/Sizing-1234?pvs=4 and https://docs.google.com/document/d/abc/edit.\n"
        "Also [plain](https://git.example.test/acme/widgets/blob/main/PLAN.md?plain=1).\n"
        "Not https://git.example.test/acme/widgets/pull/5 nor https://example.test/readme.mdx.\n"
        "Again [notes](https://git.example.test/acme/widgets/wiki/Sizing-Notes)."
    )
    assert outcomes.doc_links(body) == [
        "docs/design.md#goals",
        "https://git.example.test/acme/widgets/wiki/Sizing-Notes",
        "https://www.notion.so/acme/Sizing-1234?pvs=4",
        "https://docs.google.com/document/d/abc/edit",
        "https://git.example.test/acme/widgets/blob/main/PLAN.md?plain=1",
    ]


def test_the_session_of_an_advisory_review_did_not_work_on_the_pull_request():
    pr = _load("prs_page2.json")["search"]["nodes"][0]
    worked = outcomes.parse_pr("acme/widget", pr)["session_ids"]
    for session, body in (("reviewer", "## Advisory review\r\n\r\nFine."), ("builder", "The ## Advisory review")):
        marked = f"{body}\n\n<!-- shipyard:agent session={session} -->"
        pr["comments"]["nodes"].append({"id": session, "createdAt": "2026-03-03T00:00:00Z", "body": marked})
    assert outcomes.parse_pr("acme/widget", pr)["session_ids"] == [*worked, "builder"]


def test_long_bodies_are_truncated():
    comment = outcomes.classify_comment(
        {"id": "X", "createdAt": "2026-10-01T00:00:00Z", "body": "x" * 5000, "author": None}, "issue"
    )
    assert (len(comment["body"]), comment["author"], comment["author_kind"]) == (2000, None, "person")


def test_gateway_timeout_halves_the_page_and_other_errors_raise():
    calls: list[dict[str, Any]] = []
    inner = _fake_runner(calls)

    def run(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        if query is outcomes.PR_QUERY and variables["first"] > 6:
            calls.append(variables)
            raise RuntimeError("graphql call failed (1): HTTP 504: Gateway Timeout")
        return inner(query, variables)

    rows = outcomes.fetch("acme/widget", date(2026, 9, 1), "dev-one", run)
    assert [c["first"] for c in calls[:4]] == [25, 12, 6, 6], "504 halves the page and keeps the smaller size"
    assert {r["number"] for r in rows} == set(_rows()), "every node still comes back"

    tries = []

    def broken(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        tries.append(variables)
        raise RuntimeError("graphql returned errors: [bad field]")

    with pytest.raises(RuntimeError, match="bad field"):
        outcomes.fetch("acme/widget", date(2026, 9, 1), "dev-one", broken)
    assert len(tries) == 1, "a non-gateway error raises without a retry"


def test_approach_marker_keeps_an_unknown_approach_id():
    body = "Summary\n\nApproach: research-question\n"
    assert outcomes.APPROACH_MARKER.findall(body) == ["research-question"], "a path not built yet is not dropped"


def test_a_title_revert_quotes_the_whole_title():
    row = {
        "repo": "acme/widget",
        "number": 1,
        "url": "https://git.example.test/acme/widget/pull/1",
        "title": "T",
        "merge_commit_sha": None,
        "merged_at": "2026-10-01T00:00:00Z",
    }

    def pr(number: int, title: str) -> dict[str, Any]:
        return {"number": number, "title": title, "body": "", "createdAt": "2026-10-02T00:00:00Z"}

    assert outcomes.follow_ups(row, [pr(2, 'Revert "T and more"')]) == ([], []), "a longer title is another PR"
    assert outcomes.follow_ups(row, [pr(3, 'Revert "T"')]) == ([3], [])


def test_a_search_capped_short_of_its_result_count_raises():
    def run(query: str, variables: dict[str, Any]) -> dict[str, Any]:
        node = {"number": 1}
        return {"search": {"issueCount": 3, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": [node]}}

    with pytest.raises(RuntimeError, match="returned 1 of 3 results"):
        outcomes.fetch("acme/widget", date(2026, 9, 1), "dev-one", run)


def test_a_repo_qualified_reference_matches_the_whole_repo_name_in_any_case():
    row = {
        "repo": "acme/widget",
        "number": 7,
        "url": "https://git.example.test/acme/widget/pull/7",
        "title": "T",
        "merge_commit_sha": None,
        "merged_at": "2026-10-01T00:00:00Z",
    }
    bodies = {8: "See bigacme/widget#7", 9: "See Acme/Widget#7", 10: "See foo.acme/widget#7"}
    prs = [{"number": n, "title": "x", "body": b, "createdAt": "2026-10-02T00:00:00Z"} for n, b in bodies.items()]
    assert outcomes.follow_ups(row, prs) == ([], [9]), "another repo whose name ends in acme/widget is not a match"


def test_a_revert_names_the_reverted_pr_right_after_the_word():
    row = {
        "repo": "acme/widget",
        "number": 7,
        "url": "https://git.example.test/acme/widget/pull/7",
        "title": "T",
        "merge_commit_sha": None,
        "merged_at": "2026-10-01T00:00:00Z",
    }
    bodies = {8: "Follow-up to #7; reverts #12", 9: "Reverts acme/widget#7", 10: "Revert: pull request #7"}
    prs = [{"number": n, "title": "x", "body": b, "createdAt": "2026-10-02T00:00:00Z"} for n, b in bodies.items()]
    assert outcomes.follow_ups(row, prs) == ([9, 10], [8]), "#8 reverts #12, not #7, which it only follows up"


def test_run_graphql_sends_the_host_to_gh(monkeypatch):
    sent = []

    def run(args: list[str], **kwargs: Any) -> subprocess.CompletedProcess[str]:
        sent.append(args)
        return subprocess.CompletedProcess(args, 0, stdout='{"data": {}}', stderr="")

    monkeypatch.setattr(outcomes.subprocess, "run", run)
    outcomes.run_graphql("query { viewer { login } }", {}, host="example.test")
    assert sent[0][:4] == ["gh", "api", "--hostname", "example.test"], sent


@pytest.mark.live
def test_live_fetch_and_failed_checks_query_against_the_newest_merged_pr():
    """First pages only: the newest merged PR's creation day, by its author, plus one failed-checks query."""
    listed = subprocess.run(
        ["gh", "pr", "list", "--state", "merged", "--limit", "1", "--json", "url,author,createdAt"],
        capture_output=True,
        text=True,
        check=True,
        stdin=subprocess.DEVNULL,
    )
    [newest] = json.loads(listed.stdout)
    owner, name = newest["url"].split("/")[3:5]
    repo, login, host = f"{owner}/{name}", newest["author"]["login"], urlparse(newest["url"]).hostname
    day = datetime.fromisoformat(newest["createdAt"].replace("Z", "+00:00")).astimezone(UTC).date()
    until = datetime.combine(day + timedelta(days=1), time.min, tzinfo=UTC)
    rows = outcomes.fetch(repo, since=day, author=login, until=until, host=host)
    assert rows, f"no PR by the newest merged PR's author on {day} in {repo}"
    keys = set(next(iter(_rows().values())))
    assert {"reverted_by", "followed_up_by"} <= keys
    for row in rows:
        assert keys <= set(row), (row["url"], keys - set(row))

    # A green PR never sends the failed-checks query, so send it once for one commit of the same search.
    q = (
        f"repo:{repo} is:pr created:{day.isoformat()}..{(until - timedelta(seconds=1)).isoformat()} "
        f"sort:created-asc author:{login}"
    )
    page = outcomes.run_graphql(outcomes.PR_QUERY, {"q": q, "first": 1, "after": None}, host=host)
    commit_id = page["search"]["nodes"][0]["commits"]["nodes"][0]["commit"]["id"]
    [node] = outcomes.run_graphql(outcomes.FAILED_CHECKS_QUERY, {"ids": [commit_id]}, host=host)["nodes"]
    assert "checkSuites" in node and "status" in node, node

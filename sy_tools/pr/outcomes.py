"""PR outcomes for `/sy:retro` discovery: one row per pull request, read from the code host, never self-reported.

`fetch` pages a `gh api graphql` search of one repository; everything else is pure parsing over the GraphQL JSON
so it can be tested on recorded responses. Each row carries the link keys (branch, commit SHAs, merge SHA, session
IDs, URL) the session table joins on.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from datetime import date, datetime, timedelta
import functools
import json
import re
import subprocess
import sys
from typing import Any
from urllib.parse import urlsplit

from .. import sessions

Runner = Callable[[str, dict[str, Any]], dict[str, Any]]
"""Runs one GraphQL query with its variables and returns the response's `data` object."""

PAGE_SIZE = 25
GATEWAY_TIMEOUT = re.compile(r"HTTP 50[24]\b|unexpected end of JSON input")
"""A page too heavy for the GraphQL budget fails with a gateway error; the pager halves the page and retries."""
BODY_LIMIT = 2000
FOLLOW_UP_WINDOW = timedelta(days=30)
FAILED_ROLLUP = frozenset({"FAILURE", "ERROR"})
FAILED_CHECK = frozenset({"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE"})

SESSION_TRAILER = re.compile(r"^Claude-Code-Session-Id:\s*(\S+)", re.M)
APPROACH_MARKER = re.compile(r"^Approach:\s*([\w.:-]+)", re.M)
"""Any approach ID, so a path added later, or a team's own, is kept as written rather than dropped."""
AGENT_MARKER = re.compile(r"<!--\s*shipyard:agent session=([^\s>]+?)\s*-->")
REVIEW_HEADING = "## Advisory review"
"""Opens the comment that an advisory review leaves. Its session judged the pull request and did not work on it."""
TRACKER_URL = re.compile(rf"/browse/({sessions.ISSUE_KEY.pattern})|https?://[\w.-]+/([\w.-]+)/([\w.-]+)/issues/(\d+)")
"""A key in the body counts only inside a tracker URL, so `UTF-8` or `SHA-256` in prose is never a ticket."""
BODY_LINK = re.compile(r"\]\(\s*<?([^\s()<>]+)|(https?://[^\s()<>\[\]\"'`]+)")
DOC_HOSTS = ("docs.google.com", "notion.so")

_ACTOR = "author { __typename login }"
_FILES = "{ totalCount pageInfo { hasNextPage endCursor } nodes { path additions deletions } }"
FILES_PAGE_SIZE = 100
PR_QUERY = f"""
query($q: String!, $first: Int!, $after: String) {{
  search(query: $q, type: ISSUE, first: $first, after: $after) {{
    issueCount
    pageInfo {{ hasNextPage endCursor }}
    nodes {{
      ... on PullRequest {{
        number url title body state createdAt mergedAt closedAt headRefName baseRefName
        additions deletions changedFiles {_ACTOR}
        mergeCommit {{ oid }}
        files(first: {FILES_PAGE_SIZE}) {_FILES}
        commits(first: 100) {{
          totalCount
          nodes {{ commit {{ id oid statusCheckRollup {{ state }} }} }}
        }}
        reviews(first: 100) {{ totalCount nodes {{ id state createdAt body {_ACTOR} commit {{ oid }} }} }}
        reviewThreads(first: 50) {{ totalCount nodes {{ comments(first: 20) {{ totalCount nodes {{
          id createdAt path body {_ACTOR}
        }} }} }} }}
        comments(first: 100) {{ totalCount nodes {{ id createdAt body {_ACTOR} }} }}
      }}
    }}
  }}
}}
"""

FAILED_CHECKS_QUERY = """
query($ids: [ID!]!) {
  nodes(ids: $ids) { ... on Commit {
    id
    checkSuites(first: 50) { totalCount nodes {
      checkRuns(first: 50, filterBy: {conclusions: [FAILURE, TIMED_OUT, STARTUP_FAILURE]}) {
        totalCount nodes { name conclusion }
      }
    } }
    status { contexts { context state } }
  } }
}
"""
"""Failed checks of failed commits only: a busy CI posts hundreds of checks per commit, too many for the search."""
FAILED_CHECKS_BATCH = 50

FILES_QUERY = f"""
query($owner: String!, $name: String!, $number: Int!, $first: Int!, $after: String) {{
  repository(owner: $owner, name: $name) {{ pullRequest(number: $number) {{
    files(first: $first, after: $after) {_FILES}
  }} }}
}}
"""
"""The changed files past the first page of one PR."""

REVERT_QUERY = """
query($q: String!, $first: Int!, $after: String) {
  search(query: $q, type: ISSUE, first: $first, after: $after) {
    issueCount
    pageInfo { hasNextPage endCursor }
    nodes { ... on PullRequest { number url title body createdAt } }
  }
}
"""


def fetch(
    repo: str,
    since: date | datetime,
    author: str = "@me",
    runner: Runner | None = None,
    until: datetime | None = None,
    host: str | None = None,
) -> list[dict[str, Any]]:
    """Every PR in `repo` (`owner/name`) by `author` created on or after `since` and before `until`, as outcome rows.

    Reverts are also looked for among PRs by anyone (one extra search); follow-ups only among `author`'s own PRs.
    Both are found only among PRs created inside the same `since`/`until` window, so with `until` set a revert or
    follow-up created later is missed. A failed `gh` call raises with its stderr, and a search the code host caps
    short of its result count raises rather than returning a partial list. Without `runner`, queries go to `host`,
    or by default to `gh`'s own host, which honours `GH_HOST`.
    """
    run = runner or functools.partial(run_graphql, host=host)
    created = f">={since.isoformat()}"
    if until is not None:
        created = f"{since.isoformat()}..{(until - timedelta(seconds=1)).isoformat()}"
    base = f"repo:{repo} is:pr created:{created} sort:created-asc"
    prs = _search_all(run, PR_QUERY, f"{base} author:{author}")
    _attach_files(run, repo, prs)
    _attach_failed_checks(run, prs)
    reverts = _search_all(run, REVERT_QUERY, f"{base} revert")
    return rows_from_prs(repo, prs, reverts)


def rows_from_prs(
    repo: str, prs: list[dict[str, Any]], extra_candidates: Iterable[dict[str, Any]] = ()
) -> list[dict[str, Any]]:
    """Outcome rows for `PullRequest` nodes: reverts found among them and the extras, follow-ups among them only.

    Nodes must be as `fetch` builds them: a commit whose rollup failed carries `statusCheckRollup.contexts`.
    Raw `PR_QUERY` nodes raise `KeyError` on such a commit.
    """
    rows = [parse_pr(repo, pr) for pr in prs]
    candidates = {c["number"]: c for c in [*extra_candidates, *prs]}
    own = {pr["number"] for pr in prs}
    for row in rows:
        reverted, followed = follow_ups(row, candidates.values())
        row["reverted_by"], row["followed_up_by"] = reverted, [n for n in followed if n in own]
    return rows


def parse_pr(repo: str, pr: dict[str, Any]) -> dict[str, Any]:
    """One `PullRequest` node as a row, without the follow-up fields that need the other PRs.

    A commit whose rollup failed must carry `statusCheckRollup.contexts`, as `fetch` attaches it; a raw `PR_QUERY`
    node raises `KeyError` on such a commit.
    """
    author = _login(pr)
    comments = [classify_comment(c, "issue") for c in pr["comments"]["nodes"]]
    comments += [classify_comment(c, "review") for t in pr["reviewThreads"]["nodes"] for c in t["comments"]["nodes"]]
    reviews = [r for r in pr["reviews"]["nodes"] if r["state"] != "PENDING"]
    comments += [classify_comment(r, "review") for r in reviews if r["body"].strip()]
    others = [r for r in reviews if _login(r) != author]
    commits = [n["commit"] for n in pr["commits"]["nodes"]]
    failed = [c for c in commits if (c["statusCheckRollup"] or {}).get("state") in FAILED_ROLLUP]
    body = pr["body"] or ""
    worked = [c["session_id"] for c in comments if c["session_id"] and not opens_review(c["body"])]
    session_ids = SESSION_TRAILER.findall(body) + worked
    return {
        "repo": repo,
        "number": pr["number"],
        "url": pr["url"],
        "title": pr["title"],
        "author": author,
        "head_ref": pr["headRefName"],
        "base_ref": pr["baseRefName"],
        "commit_shas": [c["oid"] for c in commits],
        "merge_commit_sha": (pr["mergeCommit"] or {}).get("oid"),
        "session_ids": list(dict.fromkeys(session_ids)),
        "approach_marker": next(iter(APPROACH_MARKER.findall(body)), None),
        "issue_keys": issue_keys(pr["title"], pr["headRefName"], body),
        "doc_links": doc_links(body),
        "state": pr["state"],
        "created_at": pr["createdAt"],
        "merged_at": pr["mergedAt"],
        "closed_at": pr["closedAt"],
        "hours_to_merge": _hours(pr["createdAt"], pr["mergedAt"]),
        "additions": pr["additions"],
        "deletions": pr["deletions"],
        "changed_files": pr["changedFiles"],
        "files": [{k: f[k] for k in ("path", "additions", "deletions")} for f in pr["files"]["nodes"]],
        "review_rounds": len({r["commit"]["oid"] for r in others if r["commit"]}),
        "reviews": dict(Counter(r["state"] for r in others)),
        "comments": sorted(comments, key=lambda c: c["created_at"]),
        "ci_failed_commits": len(failed),
        "ci_failed_checks": dict(Counter(name for c in failed for name in _failed_check_names(c))),
        "truncated": _truncated(pr),
    }


def issue_keys(title: str, head_ref: str, body: str) -> list[str]:
    """Ticket keys from a leading title key, the branch, and tracker URLs in the body; deduped, in order.

    A title key counts only at the start and only when a bracket, ` - `, `:` or the end follows it (`[AM-12] x`,
    `AM-12 - x`, `AM-12: x`), so a leading `UTF-8 BOM handling` does not.
    A `/browse/<KEY>` path gives `<KEY>`; a code-host issue URL `https://<host>/<owner>/<repo>/issues/<n>` gives
    `<owner>/<repo>#<n>`. Bare body text is never matched.
    """
    lead = re.match(rf"\s*\[?({sessions.ISSUE_KEY.pattern})(?:\]|\s+-\s|:|\s*$)", title)
    keys = ([lead[1]] if lead else []) + sessions.ISSUE_KEY.findall(head_ref)
    keys += [m[1] or f"{m[2]}/{m[3]}#{m[4]}" for m in TRACKER_URL.finditer(body)]
    return list(dict.fromkeys(keys))


def doc_links(body: str) -> list[str]:
    """Body links (bare http(s) URLs and Markdown link targets) to a document; deduped, in order.

    A document is a path ending `.md` or containing `/wiki/` (query and fragment ignored), or any page on
    docs.google.com or notion.so, subdomains included.
    """
    links = (m[1] or m[2].rstrip(".,;:!?") for m in BODY_LINK.finditer(body))
    return list(dict.fromkeys(link for link in links if _is_doc(link)))


def classify_comment(node: dict[str, Any], kind: str) -> dict[str, Any]:
    """A comment, review-thread comment or review body as `{id, kind, author, author_kind, ...}`.

    `author_kind` is `bot` for a Bot actor or a `[bot]` login, `agent` for a body carrying the shipyard agent
    marker (its session in `session_id`), else `person`.
    """
    actor = node.get("author") or {}
    login = actor.get("login")
    body = node.get("body") or ""
    marker = AGENT_MARKER.search(body)
    if actor.get("__typename") == "Bot" or (login or "").endswith("[bot]"):
        author_kind = "bot"
    elif marker:
        author_kind = "agent"
    else:
        author_kind = "person"
    return {
        "id": node["id"],
        "kind": kind,
        "author": login,
        "author_kind": author_kind,
        "session_id": marker.group(1) if marker else None,
        "path": node.get("path"),
        "created_at": node["createdAt"],
        "body": body[:BODY_LIMIT],
    }


def opens_review(body: str) -> bool:
    """Whether a comment's first line is the heading of an advisory review."""
    return body.lstrip().partition("\n")[0].rstrip() == REVIEW_HEADING


def follow_ups(row: dict[str, Any], candidates: Iterable[dict[str, Any]]) -> tuple[list[int], list[int]]:
    """`(reverted_by, followed_up_by)`: PR numbers among `candidates` created after `row` merged.

    A revert's title starts `Revert "<title>"` with the whole title quoted, or its body says
    `This reverts commit <merge sha>`, or it names `#<number>` right after the word revert. A follow-up references
    `#<number>` or the PR URL within 30 days of merge.
    """
    if not row["merged_at"]:
        return [], []
    merged = _ts(row["merged_at"])
    ref = re.compile(
        rf"(?:(?<![\w/])|(?<![\w.-]){re.escape(row['repo'])})#{row['number']}\b|{re.escape(row['url'])}(?!\d)", re.I
    )
    revert_ref = re.compile(
        rf"\brevert(?:s|ed|ing)?\b[^\S\n]*:?[^\S\n]*(?:(?:pr|pull request)[^\S\n]+)?(?:{ref.pattern})", re.I
    )
    reverted, followed = [], []
    for c in sorted(candidates, key=lambda c: c["number"]):
        created = _ts(c["createdAt"])
        if c["number"] == row["number"] or created <= merged:
            continue
        text = f"{c['title']}\n{c['body'] or ''}"
        sha = row["merge_commit_sha"]
        if (
            c["title"].startswith(f'Revert "{row["title"]}"')
            or (sha and f"This reverts commit {sha}" in text)
            or revert_ref.search(text)
        ):
            reverted.append(c["number"])
        elif created - merged <= FOLLOW_UP_WINDOW and ref.search(text):
            followed.append(c["number"])
    return reverted, followed


def run_graphql(query: str, variables: dict[str, Any], host: str | None = None) -> dict[str, Any]:
    """Run one query through `gh api graphql` and return its `data`; raise with stderr on any failure.

    `host` defaults to `gh`'s own, which honours `GH_HOST`.
    """
    args = ["gh", "api", *(["--hostname", host] if host else []), "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        if isinstance(value, list):
            args += [a for v in value for a in ("-f", f"{key}[]={v}")]
        elif value is not None:
            args += ["-F" if isinstance(value, int) else "-f", f"{key}={value}"]
    proc = subprocess.run(args, capture_output=True, text=True, check=False, stdin=subprocess.DEVNULL)
    if proc.returncode != 0:
        raise RuntimeError(f"gh api graphql failed ({proc.returncode}): {proc.stderr.strip()}")
    payload = json.loads(proc.stdout)
    if payload.get("errors"):
        raise RuntimeError(f"gh api graphql returned errors: {payload['errors']}")
    return payload["data"]


def _search_all(run: Runner, query: str, q: str) -> list[dict[str, Any]]:
    """Every node of a paginated search, skipping the non-PR nodes an ISSUE search can return."""
    nodes: list[dict[str, Any]] = []
    after = None
    first = PAGE_SIZE
    while True:
        first, data = _shrinking(first, lambda n, a=after: run(query, {"q": q, "first": n, "after": a}), repr(q))
        page = data["search"]
        nodes += [n for n in page["nodes"] if n]
        if not page["pageInfo"]["hasNextPage"]:
            if len(nodes) < page["issueCount"]:
                raise RuntimeError(
                    f"search {q!r} returned {len(nodes)} of {page['issueCount']} results; narrow the `created:` window"
                )
            return nodes
        after = page["pageInfo"]["endCursor"]


def _attach_failed_checks(run: Runner, prs: list[dict[str, Any]]) -> None:
    """Set `statusCheckRollup.contexts` in place, to the failed checks only, on every commit whose rollup failed."""
    failed: dict[str, list[dict[str, Any]]] = {}
    for pr in prs:
        for n in pr["commits"]["nodes"]:
            if (rollup := n["commit"]["statusCheckRollup"]) and rollup["state"] in FAILED_ROLLUP:
                failed.setdefault(n["commit"]["id"], []).append(rollup)
    ids, i, size = list(failed), 0, FAILED_CHECKS_BATCH
    while i < len(ids):
        size, data = _shrinking(size, lambda n, s=i: run(FAILED_CHECKS_QUERY, {"ids": ids[s : s + n]}), "failed checks")
        for node in data["nodes"]:
            suites = node["checkSuites"]
            runs = [r for s in suites["nodes"] for r in s["checkRuns"]["nodes"]]
            statuses = [s for s in (node["status"] or {}).get("contexts", []) if s["state"] in FAILED_CHECK]
            cut = suites["totalCount"] > len(suites["nodes"]) or any(
                s["checkRuns"]["totalCount"] > len(s["checkRuns"]["nodes"]) for s in suites["nodes"]
            )
            nodes = runs + statuses
            for rollup in failed[node["id"]]:
                rollup["contexts"] = {"totalCount": len(nodes) + cut, "nodes": nodes}
        i += size


def _attach_files(run: Runner, repo: str, prs: list[dict[str, Any]]) -> None:
    """Append every remaining page of changed files in place to each PR whose first page did not hold them all."""
    owner, name = repo.split("/")
    for pr in prs:
        files, size = pr["files"], FILES_PAGE_SIZE
        while files["pageInfo"]["hasNextPage"]:
            variables = {"owner": owner, "name": name, "number": pr["number"], "after": files["pageInfo"]["endCursor"]}
            size, data = _shrinking(
                size, lambda n, v=variables: run(FILES_QUERY, {**v, "first": n}), f"files of {repo}#{pr['number']}"
            )
            page = data["repository"]["pullRequest"]["files"]
            files["nodes"] += page["nodes"]
            files["pageInfo"] = page["pageInfo"]


def _shrinking(size: int, call: Callable[[int], dict[str, Any]], what: str) -> tuple[int, dict[str, Any]]:
    """`call(size)`, halving `size` and retrying on a gateway error; returns the size that worked and its result."""
    while True:
        try:
            return size, call(size)
        except RuntimeError as e:
            if size == 1 or not GATEWAY_TIMEOUT.search(str(e)):
                raise
            size //= 2
            print(f"retrying {what} at size {size}: {e}", file=sys.stderr)


def _failed_check_names(commit: dict[str, Any]) -> list[str]:
    contexts = commit["statusCheckRollup"]["contexts"]["nodes"]
    return [
        c.get("name") or c.get("context") for c in contexts if (c.get("conclusion") or c.get("state")) in FAILED_CHECK
    ]


def _truncated(pr: dict[str, Any]) -> list[str]:
    """Connections whose first page did not hold everything; the row undercounts them."""
    connections = ("commits", "reviews", "reviewThreads", "comments", "files")
    out = [k for k in connections if pr[k]["totalCount"] > len(pr[k]["nodes"])]
    if any(t["comments"]["totalCount"] > len(t["comments"]["nodes"]) for t in pr["reviewThreads"]["nodes"]):
        out.append("reviewThreads.comments")
    if any(
        (ctx := (n["commit"]["statusCheckRollup"] or {}).get("contexts")) and ctx["totalCount"] > len(ctx["nodes"])
        for n in pr["commits"]["nodes"]
    ):
        out.append("commits.contexts")
    return out


def _is_doc(link: str) -> bool:
    parts = urlsplit(link)
    path, host = parts.path.lower(), (parts.hostname or "")
    return path.endswith(".md") or "/wiki/" in path or any(host == h or host.endswith(f".{h}") for h in DOC_HOSTS)


def _login(node: dict[str, Any]) -> str | None:
    return (node.get("author") or {}).get("login")


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _hours(start: str, end: str | None) -> float | None:
    return None if end is None else round((_ts(end) - _ts(start)).total_seconds() / 3600, 2)

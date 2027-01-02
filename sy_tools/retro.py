"""`/sy:retro` discovery: join the session table to PR outcomes, cost every session, and score the evidence.

`gather`, `merge_facets`, `record`, `fold_tags`, `analyze`, `own_skills`, `report` and `package` back the
`retro_gather`, `retro_facets`, `retro_record`, `retro_fold_tags`, `retro_analyze`, `retro_own_skills`,
`retro_report` and `retro_package` MCP tools. `analyze` scores `facets-local.jsonl` into `analysis.json`, one
section per goal; `report` writes `analysis-agents.md` and, when the person used Shipyard,
`shipyard-feedback.md`; `package` zips the approved files to share.
"""

from collections import Counter, defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, date, datetime, time, timedelta
from fnmatch import fnmatch
from functools import cache
import hashlib
import json
from pathlib import Path
import re
from statistics import median
import subprocess
import sys
from typing import Any
import zipfile
from zoneinfo import ZoneInfo

import jsonschema

from . import config, problems, review_bundle, session_versions, sessions, ship_events
from .atomic import atomic_write
from .guards.agent_tool_guard import SY_PREFIXES
from .pr import outcomes as pr_outcomes
from .request_tokens import context_tokens
from .usage import claude_config_dir

COMMENT_BATCH = 50
DIGEST_CHARS = 40_000
FACET_BATCH_CHARS = 400_000
REFERENCES = Path(__file__).resolve().parents[1] / "skills" / "retro" / "references"
PRICING = REFERENCES / "pricing.json"
THEMES_RECIPE = REFERENCES / "themes.md"
SCHEMA = REFERENCES / "discovery-schema.json"
FACETS_CACHE = "facets-cache.jsonl"
LOCAL_FACETS = "facets-local.jsonl"
SHARED_FACET_KEYS = frozenset(
    {"session_id", "start", "repo", "work_type", "approach", "planning_layer", "outputs", "outcome", "human_turns"}
) | {"friction", "summary"}
SCRUBBED_FACET_KEYS = {"cwd": None, "approach_own_words": "", "friction_detail": ""}
PLANNING_SKILLS = ("sy:plan", "sy:spec", "sy:doit", "sy:mvp", "sy:spike", "sy:whiteboard", "sy:colab")
KEY_TOOLS = ("Skill", "Agent", "Task", "AskUserQuestion", "ExitPlanMode")
_PR_URL = re.compile(r"https://[^/\s]+/([^/\s]+/[^/\s]+)/pull/(\d+)")
_COMMAND = re.compile(r"<command-name>([^<]*)</command-name>(?:.*?<command-args>([^<]*)</command-args>)?", re.S)
_EVENT = re.compile(r"L\d+ \S+ ([A-Z]+)(?: ([^:\s]+))?:")
_DEFAULT_BRANCHES = {"main", "master", "HEAD", ""}
FEEDBACK_FILE = "shipyard-feedback.md"
SHARED_FILES = ("discovery.json", "analysis.md", "analysis-agents.md", "facets.jsonl", FEEDBACK_FILE)
FEEDBACK_CLASSES = (
    "wrong_route",
    "user_correction",
    "overclaim",
    "scope_dropped",
    "thin_handback",
    "restart_loss",
    "tool_error",
    "hook_block",
    "classifier_denial",
    "idle_wait",
    "context_bloat",
    "rework",
    "other",
)
CLASSIFIER_DENIAL = "auto mode classifier"
VALIDATION_ERROR = ("InputValidationError", "validation error")
ASYNC_LAUNCH = "Async agent launched"
_NOTIFIED = re.compile(
    r"<task-id>([^<]+)</task-id>|<tool-use-id>([^<]+)</tool-use-id>|agent-message from=\\?\"([^\"\\]+)"
)
_AGENT_ID = re.compile(r"agentId: (\w+)")
_COMMAND_NAME = re.compile(r"<command-name>/?([^<]*)</command-name>")
BUILTIN_AGENTS = {"general-purpose", "Explore", "Plan", "statusline-setup", "claude-code-guide", "claude", "fork"}
OWN_SKILLS = 8
OWN_SKILL_SOURCES = "own-skills-sources.json"
SESSION_TABLE_VERSION = 14
OLD_GIT = "git is older than 2.40, so code_lines skips only generated file names, not linguist-generated attributes"
HEADLESS = frozenset({"sdk-cli", "sdk-ts", "sdk-py"})
REUSED_COMMENTS = "reused-comments.json"
SHARED_PR_MEASURES = (
    "human_turns",
    "dispatches",
    "gate_rounds",
    "illegal_transitions",
    "needs_decision",
    "bail_to_spec",
)
LINK_URL_KEYS = ("pr_urls_created", "pr_urls_linked")
_BILLED = ("input_tokens", "output_tokens", "cache_read_input_tokens", "cache_creation_input_tokens")


def gather(
    since: date,
    until: date,
    tz: str,
    repos: list[str] | None,
    out: Path,
    projects: list[Path] | None = None,
    seed: Path | None = None,
) -> dict[str, Any]:
    """Build the session table for local days `since`..`until` in `tz`, then everything up to the facet batches.

    With `repos` None it stops after the table and lists the candidate repositories instead. Otherwise it keeps the
    sessions in those repositories and every session tied to none, fetches their PR outcomes, links them, renders one
    digest per session, writes comment batches and facet batches, and drafts `discovery.json`. A session whose facet
    is in `<out>/../facets-cache.jsonl` for its transcript's current size and mtime, read against the current
    `$defs.facet` of `discovery-schema.json`, is left out of every batch.
    `seed`, an older run folder, first adds to that cache each of its facets whose session still ends, and forks from
    the same session, where its `sessions.jsonl` says and that validates against `$defs.facet`, so a run whose table
    predates the current schema is not read again. Headless sessions (`claude -p`, the Agent SDK) have no person in
    them and are left out of `sessions.jsonl` and everything after it, counted in `headless_left_out`.
    `warned_sessions` counts the sessions the collectors could not read in full and `prs_truncated` the PRs whose rows
    undercount a connection; `warnings` says when git is too old to read `linguist-generated` from a commit. An `out`
    whose table was built for another window, `projects` or table version raises ValueError: pass a new `out`.
    """
    assert since <= until, f"since {since} is after until {until}"
    window = _window(since, until, tz)
    out.mkdir(parents=True, exist_ok=True)
    roots = projects or projects_roots()
    rows, headless = _session_table(roots, window, out)
    if repos is None:
        no_repo = sum(1 for r in rows if not _session_repos(r))
        listing = {"out": str(out), "sessions": len(rows), "headless_left_out": headless, "no_repo_sessions": no_repo}
        listing["warned_sessions"] = _warned(rows)
        return {**listing, "projects": [str(p) for p in roots], "candidate_repos": candidate_repos(rows)}
    rows = [r for r in rows if not (rr := _session_repos(r)) or rr & set(repos)]
    prs = [p for repo in repos for p in pr_outcomes.fetch(repo, window[0], until=window[1])]
    _write_jsonl(out / "prs.jsonl", prs)
    links = link(rows, prs)
    (out / "links.json").write_text(json.dumps(links, indent=1) + "\n", encoding="utf-8")
    facet_schema = _read_json(SCHEMA)["$defs"]["facet"]
    schema_key = hashlib.sha256(json.dumps(facet_schema, sort_keys=True).encode()).hexdigest()[:12]
    keys = {r["session_id"]: _transcript_key(r, schema_key) for r in rows}
    cache = _read_cache(out.parent / FACETS_CACHE)
    seeded = _seed_cache(seed, rows, keys, cache, out.parent / FACETS_CACHE, facet_schema) if seed else 0
    cached = [cache[s]["facet"] for s, k in keys.items() if s in cache and _same_key(cache[s], k)]
    batches = write_digests(rows, out, frozenset(f["session_id"] for f in cached))
    (out / "facets" / "run.json").write_text(
        json.dumps({"sessions": [{"session_id": s, **k} for s, k in keys.items()]}, indent=1) + "\n", encoding="utf-8"
    )
    (out / "facets" / "cached.json").write_text(json.dumps(cached, indent=1) + "\n", encoding="utf-8")
    comments = write_comment_batches(prs, out / "comments", _earlier_runs(out, seed))
    draft = draft_discovery(rows, prs, links, repos, since, until, tz)
    draft["sessions"]["headless_left_out"] = headless
    (out / "discovery.json").write_text(json.dumps(draft, indent=1) + "\n", encoding="utf-8")
    return {
        "out": str(out),
        "batches": [
            {"batch": str(b), "facets_out": str(b.with_name(b.name.replace("batch-", "facets-")))} for b in batches
        ],
        "sessions": len(rows),
        "headless_left_out": headless,
        "warned_sessions": draft["sessions"]["warned_sessions"],
        "prs_truncated": draft["sessions"]["prs_truncated"],
        "facets_cached": len(cached),
        **({"facets_seeded": seeded} if seed else {}),
        **({} if _git_reads_commit_attributes() else {"warnings": [OLD_GIT]}),
        "comments": comments,
    }


def merge_facets(out: Path) -> dict[str, Any]:
    """Join the new `facets/facets-*.json` and the cached facets, one line per session in order, into
    `facets-local.jsonl`, which is never shared, and its `shared_facet` form `facets.jsonl`, which is.

    The two must cover exactly the run's sessions, each once, and every line must match the facet schema, its
    counts whole numbers, before anything is written. Each line gains `start`, `cwd` and `repo` from the session
    table, and every new facet is added to the facet cache beside the run folder.
    """
    keys = {s["session_id"]: s for s in _read_json(out / "facets" / "run.json")["sessions"]}
    cached = _read_json(out / "facets" / "cached.json")
    new = [f for d in sorted((out / "facets").glob("facets-*.json")) for f in _read_json(d)]
    _reconcile(list(keys), [f["session_id"] for f in [*new, *cached]], "facets; run sy:session-read over every batch")
    rows = {r["session_id"]: r for r in _read_jsonl(out / "sessions.jsonl")}
    facets = {f["session_id"]: f for f in [*new, *cached]}
    local = [_consumer_facet(facets[s], rows[s]) for s in keys]
    validator = _STRICT_VALIDATOR(_read_json(SCHEMA)["$defs"]["facet"])
    bad = [f["session_id"] for f in local if not validator.is_valid(f)]
    if bad:
        raise ValueError(f"facets for {bad} do not match the facet schema; rerun sy:session-read over their batch")
    _write_jsonl(out / LOCAL_FACETS, local)
    _write_jsonl(out / "facets.jsonl", [shared_facet(f) for f in local])
    cache_path = out.parent / FACETS_CACHE
    cache = _read_cache(cache_path)
    for f in new:
        k = {x: v for x, v in keys[f["session_id"]].items() if x != "session_id"}
        cache[f["session_id"]] = {"session_id": f["session_id"], **k, "facet": f}
    atomic_write(cache_path, "".join(json.dumps(e) + "\n" for e in cache.values()))
    return {
        "facets_path": str(out / "facets.jsonl"),
        "local_facets_path": str(out / LOCAL_FACETS),
        "sessions": len(keys),
        "from_cache": len(cached),
    }


def shared_facet(facet: dict[str, Any]) -> dict[str, Any]:
    """A facet line as shared: classes, counts, `repo`, `start` and the one-sentence `summary`.

    `cwd`, `approach_own_words` and `friction_detail` keep their keys with empty values; each `shipyard_findings`
    entry keeps `class` and `skill` and empties `what`, `evidence` and `fix`; every other key is dropped.
    """
    out: dict[str, Any] = {}
    for k, v in facet.items():
        if k in SHARED_FACET_KEYS:
            out[k] = v
        elif k in SCRUBBED_FACET_KEYS:
            out[k] = SCRUBBED_FACET_KEYS[k]
        elif k == "shipyard_findings":
            out[k] = [{"class": x["class"], "skill": x["skill"], "what": "", "evidence": [], "fix": ""} for x in v]
    return out


def scrub_facets(path: Path) -> int:
    """Rewrite a facets file, such as one already shared, in its `shared_facet` form; return its line count."""
    lines = [shared_facet(f) for f in _read_jsonl(path)]
    atomic_write(path, "".join(json.dumps(f) + "\n" for f in lines))
    return len(lines)


def projects_roots() -> list[Path]:
    """Every Claude Code transcript folder on this machine: `$CLAUDE_CONFIG_DIR`, `~/.claude`, and `.claude*` folders
    in the home folder or one level below it."""
    home = Path.home()
    found = [
        claude_config_dir(),
        home / ".claude",
        *home.glob(".claude*"),
        *home.glob("*/.claude*"),
    ]
    roots: dict[Path, Path] = {}
    for d in found:
        if (d / "projects").is_dir():
            roots.setdefault((d / "projects").resolve(), d / "projects")
    assert roots, f"no Claude Code transcripts under {home}; pass `projects` to retro_gather"
    return list(roots.values())


def package(out: Path, name: str) -> dict[str, str]:
    """Zip the approved files to share, each prefixed with the person's name, into `retro-<name>-<date>.zip`; return
    `{"zip": <its path>}`.

    `facets.jsonl` goes in its `shared_facet` form. `shipyard-feedback.md` is left out only at Shipyard level `none`,
    where `report` writes none. Refuses a shared file whose content differs from the one `record` approved.
    """
    disc = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    assert disc["approval"]["status"] == "approved", "approve the run before packaging it"
    approved = disc["approval"].get("sha256") or {}
    for f, digest in _approval_hashes(out, disc).items():
        assert approved.get(f) == digest, f"{f} changed after approval: show it again and re-approve in step 7"
    person = slug(name)
    assert person, f"name {name!r} needs at least one ASCII letter or digit (a-z, 0-9): pass a Latin-letter form of it"
    path = out / f"retro-{person}-{disc['window']['until']}.zip"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in SHARED_FILES:
            if f == FEEDBACK_FILE and not (out / f).is_file():
                assert disc["sessions"]["shipyard"]["level"] == "none", f"{f} missing: run retro_report first"
                continue
            if f == "facets.jsonl":
                shared = [shared_facet(x) for x in _read_jsonl(out / f)]
                z.writestr(f"{person}-{f}", "".join(json.dumps(x) + "\n" for x in shared))
            else:
                z.write(out / f, f"{person}-{f}")
    return {"zip": str(path)}


def slug(name: str) -> str:
    """`name` lower-cased, each run of characters outside a-z and 0-9 made one `-`; empty if none is left."""
    return re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")


def own_skills(out: Path) -> dict[str, Any]:
    """Add the person's own most-run skills and agents to discovery.json `own_skills`, and list their definition files.

    Returns `{"own_skills": [{name, runs, kind, source_found}], "sources": <path of own-skills-sources.json>}`.

    Own means not Shipyard's and not a Claude Code built-in: a skill with no definition file and no plugin prefix
    counts as built-in. Files are looked for in each transcript folder's config dir, Claude Code's config dir
    (`$CLAUDE_CONFIG_DIR`, default `~/.claude`), each session's `<cwd>/.claude`, and the plugins under each config
    dir. Paths go to `own-skills-sources.json`, which is never shared. The fields the agent fills from those files
    start `unknown`; entries already filled are kept.
    """
    disc = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    rows = _read_jsonl(out / "sessions.jsonl")
    configs = {Path(r["projects_root"]).parent for r in rows} | {claude_config_dir()}
    dirs = [*configs, *{Path(r["cwd"]) / ".claude" for r in rows if r.get("cwd")}]
    runs = [
        (k, n, "skill") for k, n in (disc["sessions"].get("skills") or {}).items() if k not in sessions.HOUSEKEEPING
    ]
    runs += [(k, n, "agent") for k, n in (disc["sessions"].get("agents") or {}).items() if k not in BUILTIN_AGENTS]
    prior = {x["name"]: x for x in disc.get("own_skills") or []}
    found, sources = [], {}
    for name, n, kind in sorted(runs, key=lambda x: -x[1]):
        if name.startswith("sy:") or len(found) == OWN_SKILLS:
            continue
        paths = _definitions(name, kind, dirs)
        if not paths and kind == "skill" and ":" not in name:
            continue
        sources[name] = [str(p) for p in paths]
        blank = dict.fromkeys(("purpose", "ending", "approval_points", "writes", "records", "closest"), "unknown")
        found.append(
            {**blank, **prior.get(name, {}), "name": name, "runs": n, "kind": kind, "source_found": bool(paths)}
        )
    disc["own_skills"] = found
    (out / "discovery.json").write_text(json.dumps(disc, indent=1) + "\n", encoding="utf-8")
    (out / OWN_SKILL_SOURCES).write_text(json.dumps(sources, indent=1) + "\n", encoding="utf-8")
    return {
        "own_skills": [{k: x[k] for k in ("name", "runs", "kind", "source_found")} for x in found],
        "sources": str(out / OWN_SKILL_SOURCES),
    }


def candidate_repos(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Repositories the sessions touched, by how many sessions touched each, busiest first."""
    count: Counter = Counter()
    for r in rows:
        count.update(_session_repos(r))
    return [{"repo": k, "sessions": n} for k, n in count.most_common()]


def link(rows: list[dict[str, Any]], prs: list[dict[str, Any]]) -> dict[str, dict[str, list[str]]]:
    """`owner/name#n` -> session id -> the kinds of evidence linking that session to that PR.

    A PR's session trailer, or a PR the session created or Claude Code linked it to, links on its own. A branch or
    commit matches only in a repository the session worked in (a branch: its working directory's), and a branch
    only when the session overlaps the PR's life, from creation to merge or close. A merely mentioned URL never links.
    """
    by_url = {p["url"]: p for p in prs}
    by_branch: dict[tuple[str, str], list[dict[str, Any]]] = {}
    by_sha: dict[tuple[str, str], list[tuple[str, dict[str, Any]]]] = {}
    for p in prs:
        if p["head_ref"] not in _DEFAULT_BRANCHES:
            by_branch.setdefault((p["repo"], p["head_ref"]), []).append(p)
        for sha in p.get("commit_shas") or []:
            by_sha.setdefault((p["repo"], sha[:7]), []).append((sha, p))
    out: dict[str, dict[str, list[str]]] = {}

    def add(p: dict[str, Any], sid: str, kind: str) -> None:
        kinds = out.setdefault(_ref(p), {}).setdefault(sid, [])
        if kind not in kinds:
            kinds.append(kind)

    for p in prs:
        for sid in p.get("session_ids") or []:
            add(p, sid, "session_trailer")
    for r in rows:
        sid, lk = r["session_id"], r["links"]
        for u in _urls(r, LINK_URL_KEYS):
            if p := by_url.get(u):
                add(p, sid, "pr_url")
        if cwd_repo := _remote_slug(r.get("cwd")):
            for b in lk.get("branches") or []:
                for p in by_branch.get((cwd_repo, b), []):
                    if _overlaps(r, p):
                        add(p, sid, "branch")
        for repo in _session_repos(r, LINK_URL_KEYS):
            for c in lk.get("commits") or []:
                for sha, p in by_sha.get((repo, c[:7]), []):
                    if sha.startswith(c):
                        add(p, sid, "commit")
    return out


def write_digests(rows: list[dict[str, Any]], out: Path, skip: frozenset[str] = frozenset()) -> list[Path]:
    """One text digest per session under `digests/`, and `facets/batch-NNN.json` lists for `sy:session-read`.

    Sessions in `skip` get a digest but no batch entry. A fork's digest opens with a line naming every session it
    copied records from and leaves those records out. Digests, batches and facets left by an earlier run are
    removed first, so a narrower rerun cannot mix them in.

    A digest keeps every human turn, answer, error and skill or agent call. Over DIGEST_CHARS it drops the other
    tool calls, then elides the middle behind a marker that says how many lines went.
    """
    _clear(out / "digests", "*.txt")
    _clear(out / "facets", "batch-*.json", "facets-*.json", "run.json", "cached.json")
    batches: list[list[dict[str, Any]]] = [[]]
    size = 0
    for r in rows:
        events = _events(Path(r["projects_root"]) / r["project_dir"] / f"{r['session_id']}.jsonl", _copied_uuids(r))
        text = _digest([line for _, line in events])
        if owners := [Path(t).stem for t in r.get("copied_from_transcripts") or []]:
            text = f"FORKED FROM {', '.join(owners)}: the history it copied is left out\n{text}"
        path = out / "digests" / f"{r['session_id']}.txt"
        path.write_text(text, encoding="utf-8")
        if r["session_id"] in skip:
            continue
        if size and size + len(text) > FACET_BATCH_CHARS:
            batches.append([])
            size = 0
        size += len(text)
        batches[-1].append(
            {
                "session_id": r["session_id"],
                "digest": str(path),
                "measured": {
                    "active_minutes": r.get("active_minutes"),
                    "skills": sorted(_skill_names(r)),
                    "interventions": r.get("interventions"),
                },
            }
        )
    paths = []
    for n, batch in enumerate((b for b in batches if b), 1):
        paths.append(out / "facets" / f"batch-{n:03d}.json")
        paths[-1].write_text(json.dumps(batch, indent=1) + "\n", encoding="utf-8")
    return paths


def write_comment_batches(
    prs: list[dict[str, Any]], comments_dir: Path, earlier: Iterable[Path] = ()
) -> dict[str, int]:
    """Review comments from anyone but the PR author, in batches for `sy:comment-tag`; earlier batches and tags go.

    A bot's comment on no file (an overview, a plan or a dependency report) asks the author for nothing and is left
    out. A comment an `earlier` run folder tagged, by the same id and body, keeps that tag: it goes to
    `reused-comments.json` and `tags-reused.json` and in no batch. The newest earlier folder wins.
    """
    _clear(comments_dir, "batch-*.json", "tags-*.json", REUSED_COMMENTS)
    known = _earlier_tags(earlier)
    by_repo: dict[str, list[dict[str, Any]]] = {}
    reused: list[tuple[dict[str, Any], dict[str, Any]]] = []
    overviews = 0
    for p in prs:
        for c in p.get("comments") or []:
            if c.get("author") == p.get("author"):
                continue
            if c["author_kind"] == "bot" and not c.get("path"):
                overviews += 1
                continue
            item = {
                "id": f"{_ref(p)}/{c['id']}",
                "path": c.get("path"),
                "body": c["body"],
                "author_kind": c["author_kind"],
            }
            old = known.get(item["id"])
            if old and old[0] == item["body"]:
                reused.append((item, old[1]))
            else:
                by_repo.setdefault(p["repo"], []).append(item)
    if reused:
        (comments_dir / REUSED_COMMENTS).write_text(
            json.dumps([c for c, _ in reused], indent=1) + "\n", encoding="utf-8"
        )
        (comments_dir / "tags-reused.json").write_text(
            json.dumps([t for _, t in reused], indent=1) + "\n", encoding="utf-8"
        )
    n = 0
    for repo, items in by_repo.items():
        for i in range(0, len(items), COMMENT_BATCH):
            n += 1
            name = f"batch-{repo.replace('/', '__')}-{i // COMMENT_BATCH + 1:03d}.json"
            (comments_dir / name).write_text(
                json.dumps(items[i : i + COMMENT_BATCH], indent=1) + "\n", encoding="utf-8"
            )
    return {"batches": n, "to_tag": sum(map(len, by_repo.values())), "reused": len(reused), "bot_overviews": overviews}


def fold_tags(out: Path) -> dict[str, int]:
    """Count each PR's tagged rules from `comments/tags-*.json` into discovery.json's `rules_hit`.

    The tags must cover exactly the comments in `comments/batch-*.json` and `reused-comments.json`, each once. A
    batch with no tags file whose repository's `rules-<owner>__<name>.json` is `[]` is tagged `no rule` here. A
    repository whose rules file is `{"blocked": true}` has its batches and tags left out, and is listed in
    discovery.json's `unresolved_repos`, which every call rewrites.
    """
    disc_path = out / "discovery.json"
    disc = json.loads(disc_path.read_text(encoding="utf-8"))
    comments_dir = out / "comments"
    blocked: set[str] = set()
    for batch in sorted(comments_dir.glob("batch-*.json")):
        key = _batch_repo_key(batch)
        tags = batch.with_name(batch.name.replace("batch-", "tags-", 1))
        rules = comments_dir / f"rules-{key}.json"
        rules_doc = _read_json(rules) if rules.is_file() else None
        if rules_doc == {"blocked": True}:
            blocked.add(key)
        elif not tags.is_file() and rules_doc == []:
            no_rule = [
                {"id": c["id"], "rule": "no rule", "also": None, "kind": None, "why": "the repository has no standards"}
                for c in _read_json(batch)
            ]
            tags.write_text(json.dumps(no_rule, indent=1) + "\n", encoding="utf-8")
    reused = _read_json(comments_dir / REUSED_COMMENTS) if (comments_dir / REUSED_COMMENTS).is_file() else []
    batched = [
        c for f in sorted(comments_dir.glob("batch-*.json")) if _batch_repo_key(f) not in blocked for c in _read_json(f)
    ]
    comments = [c["id"] for c in [*batched, *reused]]
    tags = [
        t for f in sorted(comments_dir.glob("tags-*.json")) if _batch_repo_key(f) not in blocked for t in _read_json(f)
    ]
    _reconcile(comments, [t["id"] for t in tags], "comment tags; run sy:comment-tag over every batch")
    hits: dict[str, Counter] = {}
    for t in tags:
        hits.setdefault(t["id"].rsplit("/", 1)[0], Counter())[t["rule"]] += 1
    tagged = len(tags)
    for p in disc["prs"]:
        p["outcome"]["rules_hit"] = dict(hits.get(p["ref"], {}))
    disc["unresolved_repos"] = sorted(k.replace("__", "/", 1) for k in blocked)
    disc_path.write_text(json.dumps(disc, indent=1) + "\n", encoding="utf-8")
    return {"tagged": tagged, "prs_with_tags": len(hits)}


RECORD_UPSERT = {"patterns": "id", "own_skills": "name"}
RECORD_MERGE = ("shipyard_feedback", "not_applicable")
RECORD_REPLACE = ("vision_closeness", "control", "shipyard_usage", "pain_points", "suggestions", "approval")


def record(out: Path, updates: dict[str, Any]) -> dict[str, Any]:
    """Write steps 4 to 7's fields into `discovery.json`, checked against the schema before anything is written.

    `patterns` and `own_skills` entries merge into the entry with the same `id` or `name`, or are added.
    `shipyard_feedback` and `not_applicable` merge key by key. `remove`, `{field: [id, name or key]}` over those
    four, drops entries before anything merges. An upsert that resets `why` to `unknown` drops the entry's
    `source`. Every other field replaces the old value. An `approval` of `approved` without `approved_at` is stamped
    now; writing one records the sha256 of each shared file it approves.
    A tracked field stays in `unknown` until it holds an answer; an explicit empty `[]` or `{}` is one.
    """
    allowed = {*RECORD_UPSERT, *RECORD_MERGE, *RECORD_REPLACE, "remove"}
    unknown = set(updates) - allowed
    assert not unknown, f"retro_record does not write {sorted(unknown)}; it writes {sorted(allowed)}"
    removable = {*RECORD_UPSERT, *RECORD_MERGE}
    remove = updates.get("remove") or {}
    assert isinstance(remove, dict) and all(
        isinstance(v, list) and all(isinstance(x, str) for x in v) for v in remove.values()
    ), f"retro_record's remove is {{field: [id, name or key]}}, not {remove!r}"
    assert set(remove) <= removable, f"retro_record removes only from {sorted(removable)}, not {sorted(remove)}"
    path = out / "discovery.json"
    disc = json.loads(path.read_text(encoding="utf-8"))
    for field_name, named in remove.items():
        entries = disc.get(field_name) or []
        held = {e[RECORD_UPSERT[field_name]] for e in entries} if field_name in RECORD_UPSERT else set(entries)
        missing = sorted(set(named) - held)
        assert not missing, f"retro_record cannot remove {missing} from {field_name}: no such entry"
    for field_name, gone in remove.items():
        if field_name in RECORD_UPSERT:
            key = RECORD_UPSERT[field_name]
            disc[field_name] = [e for e in disc.get(field_name) or [] if e[key] not in gone]
        else:
            disc[field_name] = {k: v for k, v in (disc.get(field_name) or {}).items() if k not in gone}
    for field_name, value in updates.items():
        if field_name == "remove":
            continue
        if field_name in RECORD_UPSERT:
            key = RECORD_UPSERT[field_name]
            entries = {e[key]: e for e in disc.get(field_name) or []}
            for e in value:
                merged = {**entries.get(e[key], {}), **e}
                if e.get("why") == "unknown" and "source" not in e:
                    merged.pop("source", None)
                entries[e[key]] = merged
            disc[field_name] = list(entries.values())
        elif field_name in RECORD_MERGE:
            disc[field_name] = {**(disc.get(field_name) or {}), **value}
        else:
            disc[field_name] = value
    prior = disc.get("unknown") or []
    filled = _filled(disc)
    answered_empty = {k for k in filled if disc.get(k) in ([], {}) and (k in updates or k not in prior)}
    disc["unknown"] = [k for k, ok in filled.items() if not ok and k not in answered_empty]
    disc["unknown"] += [u for u in prior if u not in filled]
    approval = disc["approval"]
    if approval.get("status") == "approved" and not approval.get("approved_at"):
        approval["approved_at"] = datetime.now(UTC).isoformat(timespec="seconds")
    if approval.get("status") == "approved" and "approval" in updates:
        approval["sha256"] = _approval_hashes(out, disc)
    _STRICT_VALIDATOR(_read_json(SCHEMA)).validate(disc)
    atomic_write(path, json.dumps(disc, indent=1) + "\n")
    return {"discovery": str(path), "written": sorted(updates), "patterns": len(disc["patterns"])}


def still_unknown(disc: dict[str, Any]) -> list[str]:
    """The entries of `discovery.json`'s `unknown` list that its content has still not filled.

    An entry leaves the list once its field holds an answer, so a retro recorded before `retro_record` kept the
    list current reads the same as one recorded after.
    """
    filled = _filled(disc)
    return [u for u in disc.get("unknown") or [] if not filled.get(u, False)]


def session_costs(rows: list[dict[str, Any]], prices: dict[str, Any]) -> dict[str, Any]:
    """Estimated list-price cost over every session, split by token class, side, skill, agent type, idle rewrites and
    cache breaks.

    Cache reads, 5-minute writes and 1-hour writes are priced apart: the write premium and the rewrite after an idle
    gap or a cache break are what make a long session expensive. `cache_breaks` gives their count, causes and write
    cost, in all and per skill. `unpriced_models` names any model the price table lacks, costed at
    nothing, with their tokens in `unpriced_tokens`; `prefix_priced_models` maps a model the table lacks by its exact
    id to the entry whose price it took.
    """
    total: Counter = Counter()
    sides: defaultdict[str, float] = defaultdict(float)
    by_skill: defaultdict[str, float] = defaultdict(float)
    by_agent: defaultdict[str, float] = defaultdict(float)
    tokens: Counter = Counter()
    idle: Counter = Counter()
    breaks: Counter = Counter()
    break_causes: Counter = Counter()
    break_skills: defaultdict[str, float] = defaultdict(float)
    seen: dict[str, str | None] = {}
    unpriced_tokens = 0
    multipliers = prices["cache_write_multipliers"]
    for r in rows:
        t = r.get("tokens") or {}
        for side in ("main", "subagents"):
            for model, counts in (t.get(side) or {}).items():
                c = _cost(model, counts, prices, seen)
                total.update(c)
                sides[side] += sum(c.values())
                tokens.update({k: v for k, v in counts.items() if k.endswith("_tokens")})
                unpriced_tokens += sum(counts.get(k, 0) for k in _BILLED) if seen[model] is None else 0
        for key, out in (("by_skill", by_skill), ("by_agent_type", by_agent)):
            for name, models in (t.get(key) or {}).items():
                out[name] += sum(sum(_cost(m, c, prices, seen).values()) for m, c in models.items())
        for gap in ("gt_5m", "gt_1h"):
            for model, ttl in ((r.get("cache") or {}).get(gap, {}).get("write_tokens") or {}).items():
                assert isinstance(ttl, dict), f"{r['session_id']}: sessions.jsonl predates the cache TTL split"
                price = _price(model, prices, seen)
                idle[gap] += sum(n * price["input"] * multipliers[k] for k, n in ttl.items()) / 1e6 if price else 0
        cut = (r.get("cache") or {}).get("breaks") or {}
        breaks["count"] += cut.get("count", 0)
        break_causes.update(cut.get("causes") or {})
        for skill, models in (cut.get("write_tokens") or {}).items():
            for model, ttl in models.items():
                price = _price(model, prices, seen)
                written = sum(n * multipliers[k] for k, n in ttl.items())
                break_skills[skill] += written * price["input"] / 1e6 if price else 0
    whole = sum(total.values()) or 1.0
    return {
        "usd_estimate": round(sum(total.values()), 2),
        "by_class_usd": {k: round(v, 2) for k, v in total.most_common()},
        "by_class_share": {k: round(v / whole, 3) for k, v in total.most_common()},
        "tokens": dict(tokens.most_common()),
        "subagent_share": round(sides["subagents"] / whole, 3),
        "idle_rewrite_usd": {k: round(v, 2) for k, v in idle.items()},
        "cache_breaks": {
            "count": breaks["count"],
            "causes": dict(break_causes.most_common()),
            "usd": round(sum(break_skills.values()), 2),
            "by_skill_usd": {k: round(v, 2) for k, v in sorted(break_skills.items(), key=lambda kv: -kv[1])[:15]},
        },
        "by_skill_usd": {k: round(v, 2) for k, v in sorted(by_skill.items(), key=lambda kv: -kv[1])[:15]},
        "by_agent_type_usd": {k: round(v, 2) for k, v in sorted(by_agent.items(), key=lambda kv: -kv[1])[:15]},
        **_pricing_flags(seen),
        "unpriced_tokens": unpriced_tokens,
        "basis": "list price; a subscription bills differently, so compare shares, not the dollar figure",
    }


def analyze(out: Path) -> dict[str, Any]:
    """Fold `facets-local.jsonl` (from `merge_facets`) into `analysis.json` and discovery.json: one section per goal.

    Every metric carries the sessions or PRs it rests on, so the interview can ask why a pattern exists. Each PR in
    discovery.json gains the `shipyard_versions` its sessions ran, its `measures`, null where nobody recorded one, and
    `worked_until`, when its linked chats last did anything.
    `pricing_as_of` is the price table's date, and `pricing_stale` is true when the window ends over 90 days after
    it. A session table built by another `SESSION_TABLE_VERSION` raises ValueError: rerun `retro_gather` into a new
    `out`.
    """
    disc_path = out / "discovery.json"
    disc = json.loads(disc_path.read_text(encoding="utf-8"))
    assert (out / LOCAL_FACETS).is_file(), f"{out / LOCAL_FACETS} missing: run retro_facets first"
    facets = {f["session_id"]: f for f in _read_jsonl(out / LOCAL_FACETS)}
    in_scope = {s for p in disc["prs"] for s in p["sessions"]} | set(facets)
    table = out / "sessions.jsonl"
    assert table.is_file(), f"{table} missing: run retro_gather first"
    version = _read_json(out / "sessions.meta.json")["key"]["version"]
    if version != SESSION_TABLE_VERSION:
        raise ValueError(
            f"{table} is a version {version} session table, not {SESSION_TABLE_VERSION}: rerun retro_gather "
            "with a new `out`"
        )
    rows = [json.loads(x) for x in table.read_text(encoding="utf-8").splitlines() if x]
    rows = [r for r in rows if r["session_id"] in in_scope]
    by_sid = {r["session_id"]: r for r in rows}
    numbers = _pr_numbers(disc["prs"], by_sid)
    for p in disc["prs"]:
        p["shipyard_versions"] = _pr_versions(p, by_sid)
        p["worked_until"] = _worked_until(p, by_sid)
        p["measures"] = {k: None if (v := numbers[p["ref"]][k]) is None else round(v, 2) for k in SHARED_PR_MEASURES}
    analysis = _goal_metrics(rows, facets, disc)
    as_of = _prices()["as_of"]
    analysis["pricing_as_of"] = as_of
    analysis["pricing_stale"] = (date.fromisoformat(disc["window"]["until"]) - date.fromisoformat(as_of)).days > 90
    analysis["unresolved_repos"] = disc.get("unresolved_repos", [])
    (out / "analysis.json").write_text(json.dumps(analysis, indent=1) + "\n", encoding="utf-8")
    for p in disc["prs"]:
        approaches = Counter(a for s in p["sessions"] if s in facets for a in _stages(facets[s]))
        if approaches:
            p["approach"] = approaches.most_common(1)[0][0]
            p["approach_source"] = "session_facets"
    disc["analysis"] = analysis
    disc["unknown"] = [u for u in disc["unknown"] if u != "analysis"]
    disc_path.write_text(json.dumps(disc, indent=1) + "\n", encoding="utf-8")
    feedback = shipyard_signals(out)
    return {
        "sessions_with_facets": len(facets),
        "sessions_in_scope": len(rows),
        "goals": sorted(analysis["goals"]),
        "shipyard_findings": len(feedback["findings"]) if feedback else None,
        "pricing_as_of": as_of,
        "pricing_stale": analysis["pricing_stale"],
    }


def report(out: Path) -> dict[str, Any]:
    """Write `analysis-agents.md`: the full evidence behind `analysis.md`, for agents that act on the retro.

    When the person used Shipyard, also write `shipyard-feedback.md` from discovery.json's `shipyard_feedback`.
    Returns `{"path", "words", "feedback_path"}`, `feedback_path` None when no feedback file was written.

    Every goal metric, every pattern with its evidence and answer, the weekly trend, the costliest sessions, every
    session short of its goal, every merged PR, and every friction detail grouped by class. Dollar values are
    list-price estimates.
    """
    disc = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
    analysis = disc["analysis"]
    assert analysis, "discovery.json has no analysis: run retro_analyze first"
    feedback_path = None
    if disc["sessions"]["shipyard"]["level"] != "none":
        if not disc.get("shipyard_feedback"):
            shipyard_signals(out)
            disc = json.loads((out / "discovery.json").read_text(encoding="utf-8"))
        feedback_path = out / FEEDBACK_FILE
        feedback_path.write_text(_feedback_md(disc), encoding="utf-8")
    facets = {f["session_id"]: f for f in _read_jsonl(out / LOCAL_FACETS)}
    rows = {r["session_id"]: r for r in _read_jsonl(out / "sessions.jsonl") if r["session_id"] in facets}
    prices = _prices()
    cost = {s: session_costs([r], prices)["usd_estimate"] for s, r in rows.items()}
    titles = {f"{p['repo']}#{p['number']}": p.get("title") or "" for p in _read_jsonl(out / "prs.jsonl")}
    window = disc["window"]
    md = [
        f"# Retro discovery, agent companion: {window['since']} to {window['until']}",
        "",
        "For agents. `analysis.md` is the summary for people. Dollar values are list-price estimates: compare shares."
        " A pointer `<session>:L<n>` is a session id prefix and a transcript line.",
        "",
        "## Scope",
        f"- sessions: {len(facets)}; PRs: {len(disc['prs'])}; repos: {', '.join(disc['repos'])}",
        f"- shipyard: {json.dumps(disc['sessions']['shipyard'])}",
        f"- pricing: {json.dumps(_pricing_summary(analysis['goals']['T3']))}",
        "",
        "## Metrics per goal",
    ]
    for goal, metrics in analysis["goals"].items():
        md.append(f"### {goal}")
        md += [f"- {k}: {json.dumps(v, separators=(',', ':'))}" for k, v in metrics.items()]
    md += ["", "## Patterns and why"]
    for p in disc.get("patterns") or []:
        md += [f"- {p['id']} [{p['goal']}] {p['pattern']}", f"  - evidence: {', '.join(p['evidence'])}"]
        md.append(f"  - why: {_quote(p['why'], p.get('source'))}")
    md += ["", "## Vision closeness, goals that do not apply, control, Shipyard use, pain points"]
    if closeness := disc.get("vision_closeness"):
        md.append(
            f"- vision_closeness: {closeness['rating']}; why: {_quote(closeness['why'], closeness.get('source'))}"
        )
    md += [
        f"- not_applicable/{g}: {_quote(x.get('why'), x.get('source'))}"
        for g, x in (disc.get("not_applicable") or {}).items()
    ]
    md += [f"- control/{c['stage']}: {c['wants']}" for c in disc.get("control") or [] if isinstance(c, dict)]
    usage = disc.get("shipyard_usage") or {}
    for k in ("tried", "skipped"):
        md += [
            f"- {k}/{u['skill']}: {_quote(u['why'], u.get('source'))}"
            for u in (usage.get(k) or [])
            if isinstance(u, dict)
        ]
    md += [
        f"- pain: {p['what']} [{', '.join(p['evidence'])}]"
        for p in disc.get("pain_points") or []
        if isinstance(p, dict)
    ]
    classes = list(analysis["friction"])
    md += ["", "## Weekly trend (week of last activity; friction is instances per chat)"]
    md += ["| week | sessions | chats | achieved | usd | " + " | ".join(classes) + " |"]
    md.append("|---" * (5 + len(classes)) + "|")
    for w in analysis.get("weekly") or []:
        fr = [str(w["friction_per_chat"].get(c, 0)) for c in classes]
        md.append(
            f"| {w['week']} | {w['sessions']} | {w['chats']} | {w['achieved_share']} | {w['usd_estimate']:.0f} "
            f"| {' | '.join(fr)} |"
        )
    md += [
        "",
        "## Costliest 25 sessions",
        "| session | usd | shipyard | work_type | approach | outcome | friction | summary |",
    ]
    md.append("|---|---|---|---|---|---|---|---|")
    for s in sorted(cost, key=lambda s: -cost[s])[:25]:
        f = facets[s]
        fr = ",".join(f"{k}:{n}" for k, n in Counter(f.get("friction") or {}).most_common(2))
        md.append(
            f"| {s[:8]} | {cost[s]:.0f} | {_versions([rows[s]]) if _ran_shipyard(rows[s]) else '-'} "
            f"| {f.get('work_type')} | {','.join(_stages(f))} | {f.get('outcome')} | {fr} "
            f"| {_cell(f.get('summary'))} |"
        )
    md += ["", "## Sessions short of their goal"]
    md += [
        f"- {s[:8]} {f['outcome']} {f.get('work_type')}: {f.get('summary')}"
        for s, f in sorted(facets.items(), key=lambda kv: kv[1].get("outcome") or "")
        if f.get("outcome") in ("not_achieved", "partially_achieved")
    ]
    plan_sessions = {s for s, r in rows.items() if any(k in PLANNING_SKILLS for k in _skill_names(r))}
    md += ["", "## Merged PRs, most review rounds first"]
    md += [
        "| pr | lines | rounds | comments | hours | ci_fail | plan | reverted/followed/truncated | sessions | rules "
        "| title |"
    ]
    md.append("|---|---|---|---|---|---|---|---|---|---|---|")
    merged = [p for p in disc["prs"] if p["outcome"]["state"] == "MERGED"]
    for p in sorted(merged, key=lambda p: -(p["outcome"].get("review_rounds") or 0)):
        o = p["outcome"]
        plan = "Y" if p.get("approach_marker") or p.get("planned_by") or plan_sessions & set(p["sessions"]) else "N"
        flags = "".join(f for f, k in (("R", "reverted"), ("F", "followed_up"), ("T", "truncated")) if o.get(k))
        rules = ",".join(f"{k}:{n}" for k, n in (o.get("rules_hit") or {}).items() if k != "no rule")
        comments = sum((o.get("comments_by_kind") or {}).values())
        md.append(
            f"| {p['ref']} | {_lines(p)} | {o.get('review_rounds')} | {comments} "
            f"| {o.get('hours_to_merge')} | {o.get('ci_failed_commits')} | {plan} | {flags} "
            f"| {' '.join(s[:8] for s in p['sessions'])} | {_cell(rules)} | {_cell(titles.get(p['ref']))} |"
        )
    md += ["", "## Friction catalogue, by each session's top class, costliest first"]
    by_class: dict[str, list[str]] = {}
    for s, f in facets.items():
        if f.get("friction_detail"):
            top = Counter(f.get("friction") or {}).most_common(1)
            by_class.setdefault(top[0][0] if top else "none", []).append(s)
    for c, sids in sorted(by_class.items(), key=lambda kv: -len(kv[1])):
        md.append(f"### {c} ({len(sids)})")
        md += [
            f"- {s[:8]} ${cost.get(s, 0):.0f}: {facets[s]['friction_detail']}"
            for s in sorted(sids, key=lambda s: -cost.get(s, 0))
        ]
    text = "\n".join(md) + "\n"
    (out / "analysis-agents.md").write_text(text, encoding="utf-8")
    return {
        "path": str(out / "analysis-agents.md"),
        "words": len(text.split()),
        "feedback_path": str(feedback_path) if feedback_path else None,
    }


def draft_discovery(
    rows: list[dict[str, Any]],
    prs: list[dict[str, Any]],
    links: dict[str, Any],
    repos: list[str],
    since: date,
    until: date,
    tz: str,
) -> dict[str, Any]:
    """discovery.json with every measured field filled and every interview field `unknown`.

    Each PR's `size` adds `code_lines`, its changed lines outside generated files: those `review_bundle.SKIP` names
    and, when a session ran in a clone of the PR's repository, those its `HEAD` marks `linguist-generated`
    (`generated_rule` `attributes`; `names` without a clone, or below git 2.40, which lacks `check-attr --source`).
    `planned_by` names each planning layer the PR shows: a tracker key in its title, branch or body link (`ticket`), a
    linked doc (`doc`), an approach marker (`marker`), a session in a linked session's chat that ran a planning
    skill (`skill`); a fork's chat is its `forked_from` parent's.
    """
    totals: dict[str, Counter] = {
        k: Counter() for k in ("skills", "agents", "interventions", "tool_errors", "tool_calls")
    }
    agent_calls: dict[str, Counter] = {}
    for r in rows:
        totals["skills"].update(_skill_names(r))
        totals["agents"].update(r["agents"].get("spawned") or {})
        totals["interventions"].update(r.get("interventions") or {})
        totals["tool_errors"].update(r.get("tool_errors") or {})
        totals["tool_calls"].update(r.get("tool_calls") or {})
        for agent, counts in (r.get("agent_calls") or {}).items():
            agent_calls.setdefault(agent, Counter()).update(counts)
    linked = {sid for by_sid in links.values() for sid in by_sid}
    sy_sessions = sum(1 for r in rows if _ran_shipyard(r))
    prices = _prices()
    shares = Counter(sid for by_sid in links.values() for sid in by_sid)
    by_sid = {r["session_id"]: r for r in rows}
    chat_rows: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        chat_rows.setdefault(_chat(r), []).append(r)
    clones = {repo: _clone(repo, rows) for repo in {p["repo"] for p in prs}} if _git_reads_commit_attributes() else {}
    pr_items = []
    for p in sorted(prs, key=lambda p: p["created_at"]):
        ref, sids = _ref(p), links.get(_ref(p), {})
        kinds = Counter(c["author_kind"] for c in p.get("comments") or [] if c.get("author") != p.get("author"))
        pr_items.append(
            {
                "ref": ref,
                "created_at": p["created_at"],
                "closed_at": p.get("closed_at"),
                "sessions": sorted(sids),
                "link_evidence": {s: sorted(ks) for s, ks in sorted(sids.items())},
                "size": {k: p.get(k) for k in ("additions", "deletions", "changed_files")} | _code_size(p, clones),
                "planned_by": _planned_by(
                    p, [r for c in {_chat(by_sid[s]) for s in sids if s in by_sid} for r in chat_rows[c]]
                ),
                "outcome": {
                    "state": p["state"],
                    "review_rounds": p.get("review_rounds", 0),
                    "comments_by_kind": dict(kinds),
                    "rules_hit": {},
                    "hours_to_merge": p.get("hours_to_merge"),
                    "ci_failed_commits": p.get("ci_failed_commits", 0),
                    "reverted": bool(p.get("reverted_by")),
                    "followed_up": bool(p.get("followed_up_by")),
                    "truncated": p["truncated"],
                },
                "tokens": _split_share([by_sid[s] for s in sids if s in by_sid], shares, prices),
                "approach_marker": p.get("approach_marker"),
                "approach": "unknown",
            }
        )
    return {
        "schema": "shipyard.discovery.v3",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "shipyard_version": _read_json(config.plugin_root() / ".claude-plugin" / "plugin.json")["version"],
        "window": {"since": since.isoformat(), "until": until.isoformat(), "tz": tz},
        "repos": repos,
        "sessions": {
            "count": len(rows),
            "chats": _chats(rows),
            "forks": {r["session_id"]: r["forked_from"] for r in rows if r.get("forked_from")},
            "linked_to_prs": len(linked),
            "active_hours": round(sum(r.get("active_minutes") or 0 for r in rows) / 60, 1),
            "shipyard": {"sessions": sy_sessions, "level": shipyard_level(sy_sessions, len(rows))},
            "warned_sessions": _warned(rows),
            "prs_truncated": sum(1 for p in prs if p["truncated"]),
            **{k: dict(v.most_common()) for k, v in totals.items()},
            "agent_calls": {a: dict(c) for a, c in sorted(agent_calls.items(), key=lambda x: -x[1]["calls"])},
            "tool_error_rates": _tool_error_rates(totals["tool_calls"], totals["tool_errors"]),
            "skills_nested": dict(sum((Counter(r["skills"].get("tool_nested") or {}) for r in rows), Counter())),
            "tool_error_classes": dict(
                sum((Counter(r.get("tool_error_classes") or {}) for r in rows), Counter()).most_common()
            ),
            "cost": session_costs(rows, prices),
        },
        "prs": pr_items,
        "analysis": None,
        "patterns": [],
        "shipyard_usage": {"tried": [], "skipped": []},
        "vision_closeness": {"rating": "unknown", "why": "unknown"},
        "control": [],
        "pain_points": [],
        "shipyard_feedback": None,
        "unknown": [
            "analysis",
            "patterns[].why",
            "vision_closeness",
            "shipyard_usage",
            "control",
            "pain_points",
        ],
        "approval": {"status": "draft", "approved_at": None, "redactions": 0},
    }


def shipyard_level(sy_sessions: int, sessions: int) -> str:
    """`none`, `light` (under 5 sessions or a tenth of them) or `regular`: how much of the window used Shipyard."""
    if not sy_sessions:
        return "none"
    return "light" if sy_sessions < 5 or sy_sessions * 10 < sessions else "regular"


def shipyard_signals(out: Path) -> dict[str, Any] | None:
    """Measure Shipyard friction over every kept session that ran a `sy:` skill, into discovery.json.

    Per session: first-turn and peak context, compactions, each `/clear` that led into a `sy:` skill with the background
    agents still in flight at it, main-thread tool errors by tool, hook blocks, auto-mode classifier denials, MCP
    validation errors, AskUserQuestion waits and subagent hand-backs. Findings start as the facets' `shipyard_findings`
    and are kept once present, so the consolidated list survives a rerun. Level `none` stores `null`.
    """
    disc_path = out / "discovery.json"
    disc = json.loads(disc_path.read_text(encoding="utf-8"))
    if disc["sessions"]["shipyard"]["level"] == "none":
        disc["shipyard_feedback"] = None
        disc_path.write_text(json.dumps(disc, indent=1) + "\n", encoding="utf-8")
        return None
    rows = _read_jsonl(out / "sessions.jsonl")
    sy = [r for r in rows if (out / "digests" / f"{r['session_id']}.txt").is_file() and _ran_shipyard(r)]
    scans: dict[str, dict[str, Any]] = {}

    def scan(r: dict[str, Any]) -> dict[str, Any]:
        if r["session_id"] not in scans:
            path = Path(r["projects_root"]) / r["project_dir"] / f"{r['session_id']}.jsonl"
            scans[r["session_id"]] = _shipyard_scan(path, r["session_id"], _copied_uuids(r))
        return scans[r["session_id"]]

    per = []
    for r in sy:
        s = scan(r)
        for c in s["clears"]:
            if c["agents_in_flight"] is None and (before := _predecessor(r, rows)):
                c["agents_in_flight"] = scan(before)["open_agents_at_end"]
        per.append(
            {
                "session": r["session_id"][:8],
                "chat": _chat(r)[:8],
                "started_at": r["started_at"],
                "shipyard_versions": _version_labels([r]),
                "skills": sorted(k for k in _skill_names(r) if k.startswith("sy:")),
                "peak_context": (r.get("cache") or {}).get("peak_context"),
                "compactions": r.get("compactions", 0),
                **{k: v for k, v in s.items() if k != "open_agents_at_end"},
            }
        )
    prev = disc.get("shipyard_feedback") or {}
    findings = prev.get("findings")
    if findings is None:
        findings = []
        for f in _read_jsonl(out / LOCAL_FACETS) if (out / LOCAL_FACETS).is_file() else []:
            for x in f.get("shipyard_findings") or []:
                assert x.get("class") in FEEDBACK_CLASSES, (
                    f"{f['session_id']}: shipyard finding class {x.get('class')!r}"
                )
                findings.append(x)
    disc["shipyard_feedback"] = {
        "summary": prev.get("summary", "unknown"),
        "signals": {"sessions": per, "totals": _signal_totals(per)},
        "findings": findings,
        "problem_reports": problems.grouped(date.fromisoformat(window["since"]), date.fromisoformat(window["until"]))
        if (window := disc.get("window"))
        else [],
    }
    disc_path.write_text(json.dumps(disc, indent=1) + "\n", encoding="utf-8")
    return disc["shipyard_feedback"]


def _tool_error_rates(calls: Counter[str], errors: Counter[str]) -> dict[str, dict[str, float | None]]:
    """Errors per 1000 calls, Shipyard's own tools apart from every other."""
    rates: dict[str, dict[str, float | None]] = {}
    for group, own in (("sy", True), ("other", False)):
        made, failed = (sum(n for t, n in c.items() if t.startswith(SY_PREFIXES) == own) for c in (calls, errors))
        rates[group] = {"calls": made, "errors": failed, "per_1000": round(1000 * failed / made, 1) if made else None}
    return rates


def _chats(rows: list[dict[str, Any]]) -> int:
    """Conversations among `rows`: a fork folds into the session it was forked from."""
    return len({_chat(r) for r in rows})


def _chat(r: dict[str, Any]) -> str:
    return r.get("forked_from") or r["session_id"]


def _clone(repo: str, rows: list[dict[str, Any]]) -> Path | None:
    """The top of a local clone of `repo`, from the first session `cwd` whose `origin` is it."""
    for cwd in dict.fromkeys(r.get("cwd") for r in rows):
        if _remote_slug(cwd) == repo:
            args = ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"]
            top = subprocess.run(args, capture_output=True, text=True)
            if top.returncode == 0:
                return Path(top.stdout.strip())
    return None


@cache
def _git_reads_commit_attributes() -> bool:
    """Whether the local git is 2.40 or later, so `check-attr --source` reads a commit's `.gitattributes`."""
    out = subprocess.run(["git", "version"], capture_output=True, text=True, check=True).stdout
    found = re.match(r"git version (\d+)\.(\d+)", out)
    assert found, f"unrecognised `git version` output: {out!r}"
    return (int(found[1]), int(found[2])) >= (2, 40)


def _code_size(p: dict[str, Any], clones: dict[str, Path | None]) -> dict[str, Any]:
    """`code_lines`, `generated_files` and `generated_rule` for one PR row; empty when its files are absent or cut."""
    files = p.get("files")
    if files is None or "files" in (p.get("truncated") or []):
        return {}
    clone = clones.get(p["repo"])
    paths = [f["path"] for f in files]
    marked = review_bundle.generated_paths(clone, paths, source="HEAD") if clone else set()
    generated = {x for x in paths if x in marked or any(fnmatch(Path(x).name, g) for g in review_bundle.SKIP)}
    return {
        "code_lines": sum(f["additions"] + f["deletions"] for f in files if f["path"] not in generated),
        "generated_files": len(generated),
        "generated_rule": "attributes" if clone else "names",
    }


def _planned_by(p: dict[str, Any], chat_rows: list[dict[str, Any]]) -> list[str]:
    layers = {
        "ticket": bool(p.get("issue_keys")),
        "doc": bool(p.get("doc_links")),
        "marker": bool(p.get("approach_marker")),
        "skill": any(k in PLANNING_SKILLS for r in chat_rows for k in _skill_names(r)),
    }
    return [k for k, v in layers.items() if v]


def _definitions(name: str, kind: str, dirs: list[Path]) -> list[Path]:
    plugin, _, base = name.rpartition(":")
    rel = [f"agents/{base}.md"] if kind == "agent" else [f"skills/{base}/SKILL.md", f"commands/{base}.md"]
    found = {d / f for d in dirs if not plugin for f in rel if (d / f).is_file()}
    for d in dirs:
        if (d / "plugins").is_dir():
            found |= {p for f in rel for p in (d / "plugins").rglob(f) if not plugin or plugin in p.parts}
    return sorted(found)


def _copied_uuids(r: dict[str, Any]) -> frozenset[str]:
    return frozenset().union(*(sessions.record_uuids(Path(t)) for t in r.get("copied_from_transcripts") or []))


def _ran_shipyard(r: dict[str, Any]) -> bool:
    """Whether session row `r` ran a `sy:` skill, or is a fork that continued under one."""
    inherited = r.get("inherited_skill")
    own = {*(r.get("tokens") or {}).get("by_skill", {}), *(r.get("by_skill") or {})}
    return any(k.startswith("sy:") for k in _skill_names(r)) or (
        bool(inherited) and inherited.startswith("sy:") and inherited in own
    )


def _skill_names(r: dict[str, Any]) -> dict[str, int]:
    return dict(Counter(r["skills"].get("slash") or {}) + Counter(r["skills"].get("tool") or {}))


def _goal_metrics(
    rows: list[dict[str, Any]], facets: dict[str, dict[str, Any]], disc: dict[str, Any]
) -> dict[str, Any]:
    by_sid = {r["session_id"]: r for r in rows}
    merged = [p for p in disc["prs"] if p["outcome"]["state"] == "MERGED"]
    sy = {s for s, r in by_sid.items() if _ran_shipyard(r)}
    fills, unreadable_fills = config.dispatch_fills()

    def tally(key: str, sids: Any = None) -> dict[str, int]:
        c: Counter = Counter()
        for s in sids if sids is not None else facets:
            v = (facets.get(s) or {}).get(key)
            if isinstance(v, dict):
                c.update({k: n for k, n in v.items() if isinstance(n, int)})
            elif isinstance(v, list):
                c.update(v)
            elif v:
                c[v] += 1
        return dict(c.most_common())

    def where(key: str, value: str, n: int = 5) -> list[str]:
        hits = [s for s, f in facets.items() if value in (f.get(key) or {}) or f.get(key) == value]
        return hits[:n]

    def achieved(sids: set[str]) -> float | None:
        rated = [facets[s]["outcome"] for s in sids if s in facets and facets[s].get("outcome") != "unclear"]
        return round(sum(o in ("fully_achieved", "mostly_achieved") for o in rated) / len(rated), 2) if rated else None

    def per_pr(fn: Any, prs: list[dict[str, Any]] | None = None) -> float | None:
        vals = [fn(p) for p in (merged if prs is None else prs)]
        vals = [v for v in vals if v is not None]
        return round(median(vals), 2) if vals else None

    chats = {s: _chat(r) for s, r in by_sid.items()}
    facet_chats = len({chats.get(s, s) for s in facets}) or 1
    members: dict[str, list[str]] = {}
    for s, c in chats.items():
        members.setdefault(c, []).append(s)

    def pr_chats(p: dict[str, Any]) -> set[str]:
        return {chats[s] for s in p["sessions"] if s in by_sid}

    numbers = _pr_numbers(disc["prs"], by_sid)

    def number(key: str) -> Callable[[dict[str, Any]], float | None]:
        return lambda p: numbers[p["ref"]][key]

    def hours(p: dict[str, Any]) -> float | None:
        return p["outcome"].get("hours_to_merge")

    interventions: dict[str, Counter] = {}
    for r in rows:
        for skill, c in (r.get("by_skill") or {}).items():
            interventions.setdefault(skill, Counter()).update(c)
    turns = tally("human_turns")
    cost = session_costs(rows, _prices())
    plan_runs = sum(
        (Counter({k: n for k, n in _skill_names(r).items() if k in PLANNING_SKILLS}) for r in rows), Counter()
    )
    with_session = {p["ref"] for p in merged if any(s in by_sid for s in p["sessions"])}
    with_skill = {
        p["ref"]
        for p in merged
        if any(k in PLANNING_SKILLS for c in pr_chats(p) for s in members.get(c, []) for k in _skill_names(by_sid[s]))
    } & with_session
    planned = (
        with_skill | {p["ref"] for p in merged if p.get("approach_marker") or p.get("planned_by")}
    ) & with_session
    lines = {p["ref"]: _lines(p) for p in merged}
    sessionless = {p["ref"] for p in merged if p["ref"] not in with_session}
    unplanned = sorted((r for r in lines if r not in planned | sessionless), key=lambda r: -lines[r])
    starts = [r["started_at"] for r in rows if r.get("started_at")]
    rework = [
        p["ref"]
        for p in disc["prs"]
        if (p["outcome"].get("review_rounds") or 0) >= 3
        or p["outcome"].get("reverted")
        or p["outcome"].get("followed_up")
    ]
    tagged = Counter(k for p in disc["prs"] for k, n in p["outcome"].get("rules_hit", {}).items() for _ in range(n))
    session_prs = Counter(s for p in disc["prs"] for s in p["sessions"])
    spawned = {s: _spawned(r) for s, r in by_sid.items()}
    warn_above = int(str(config.get("limits.dispatch_warning")))
    version_medians = {
        "median_cost_usd": number("usd"),
        "median_dispatches": number("dispatches"),
        "median_human_turns": number("human_turns"),
        "median_hours_to_merge": hours,
    }
    comments = [sum(p["outcome"].get("comments_by_kind", {}).values()) for p in merged]
    return {
        "sessions": len(rows),
        "chats": _chats(rows),
        "sessions_with_facets": len(facets),
        "goals": {
            "P1": {
                "planning_layers": tally("planning_layer"),
                "planning_skill_runs": dict(plan_runs.most_common()),
                "merged_prs_with_a_plan": f"{len(planned)}/{len(with_session)}",
                "merged_prs_planned_with_skill": f"{len(with_skill)}/{len(with_session)}",
                "merged_prs_unknown": len(sessionless),
                "transcripts_from": min(starts) if starts else None,
                "median_changed_lines": {
                    "planned": _median([lines[r] for r in planned]),
                    "unplanned": _median([lines[r] for r in unplanned]),
                },
                "unplanned_prs": [{"ref": r, "changed_lines": lines[r]} for r in unplanned],
                "unknown_prs": sorted(sessionless),
            },
            "P2": {
                "shipyard_level": disc["sessions"]["shipyard"]["level"],
                "outcome_achieved_share": {"shipyard": achieved(sy), "other": achieved(set(by_sid) - sy)},
                "sessions_by_plugin_version": dict(Counter(_versions([by_sid[s]]) for s in sorted(sy)).most_common()),
                "evidence": sorted(sy)[:5],
            },
            "P3": {
                "approaches": tally("approach"),
                "outputs": tally("outputs"),
                "work_types": tally("work_type"),
            },
            "P4": {
                "human_turns_by_class": turns,
                "factual_share": round(turns.get("factual", 0) / (sum(turns.values()) or 1), 2),
                "human_turns_per_chat": round(sum(turns.values()) / facet_chats, 2),
                "asks": sum(r["interventions"].get("ask_user_question", 0) for r in rows),
                "interventions_by_skill": {
                    k: dict(v) for k, v in sorted(interventions.items(), key=lambda kv: -sum(kv[1].values()))[:8]
                },
                "evidence": where("human_turns", "factual"),
            },
            "P5": {
                "merged_prs": len(merged),
                "median_chats_per_pr": per_pr(lambda p: len(pr_chats(p)) or None),
                "median_human_turns_per_pr": per_pr(number("human_turns")),
                "median_hours_to_merge": per_pr(hours),
                "median_ci_failed_commits": per_pr(lambda p: p["outcome"].get("ci_failed_commits")),
            },
            "P6": {
                "median_review_comments_per_merged_pr": round(median(comments), 1) if comments else None,
                "median_review_rounds": per_pr(lambda p: p["outcome"].get("review_rounds")),
                "comments_by_rule": dict(tagged.most_common(8)),
            },
            "T1": {
                "prs_reworked_after_review": rework,
                "friction_rework": {
                    k: v
                    for k, v in tally("friction").items()
                    if k in ("wrong_approach", "review_rework", "misunderstood_request")
                },
                "evidence": list(
                    dict.fromkeys(where("friction", "wrong_approach") + where("friction", "review_rework"))
                ),
                "by_plan_path": _plan_paths(merged, by_sid, set(rework), session_prs),
                "by_plugin_version": {
                    "versions": {
                        version: {
                            **_pr_group(prs, by_sid, set(rework), session_prs),
                            **{k: per_pr(fn, prs) for k, fn in version_medians.items()},
                        }
                        for version, prs in _grouped(merged, lambda p: _pr_version(p, by_sid)).items()
                    },
                    "caveat": "each version shipped different work: compare, and check the work before naming a cause",
                },
            },
            "T3": {
                **cost,
                "median_cost_per_merged_pr_usd": per_pr(number("usd")),
                "merged_prs_unpriced": sum(1 for p in merged if (p.get("tokens") or {}).get("unpriced_models")),
                "median_peak_context": round(
                    median([r["cache"]["peak_context"] for r in rows if r.get("cache")] or [0])
                ),
                "compactions": sum(r.get("compactions", 0) for r in rows),
                "gate_rounds": _gate_round_costs(rows, disc["prs"], _prices()),
                "below_default_dispatches": _below_default(rows, disc["prs"], fills),
                "review_efforts": _review_efforts(rows, disc["prs"]),
                "unreadable_fill_lines": unreadable_fills,
                "unusual_dispatch_counts": {
                    "warn_above": warn_above,
                    "sessions": {s: n for s, n in sorted(spawned.items(), key=lambda kv: -kv[1]) if n > warn_above},
                },
            },
        },
        "friction": {k: {"count": v, "evidence": where("friction", k, 3)} for k, v in tally("friction").items()},
        "friction_per_chat": {k: round(v / facet_chats, 2) for k, v in tally("friction").items()},
        "weekly": _weekly(rows, facets, disc["window"]["tz"]),
        "friction_details": [f["friction_detail"] for f in facets.values() if f.get("friction_detail")][:20],
    }


def _plan_paths(
    merged: list[dict[str, Any]], by_sid: dict[str, dict[str, Any]], rework: set[str], shares: Counter[str]
) -> dict[str, Any]:
    """`_pr_group` over the merged PRs of each plan path: the PR's `Approach:` marker, else `unknown`.

    Paths carry different work, so `caveat` says to read them side by side, never as a trend or a verdict.
    """
    paths = _grouped(merged, lambda p: p.get("approach_marker") or "unknown")
    return {
        "paths": {path: _pr_group(prs, by_sid, rework, shares) for path, prs in paths.items()},
        "caveat": "paths carry different work, so a difference has more causes than the path: compare, never trend",
    }


def _grouped(prs: list[dict[str, Any]], key: Callable[[dict[str, Any]], str]) -> dict[str, list[dict[str, Any]]]:
    """PRs by `key`, the largest group first."""
    groups: dict[str, list[dict[str, Any]]] = {}
    for p in prs:
        groups.setdefault(key(p), []).append(p)
    return dict(sorted(groups.items(), key=lambda kv: -len(kv[1])))


def _pr_group(
    prs: list[dict[str, Any]], by_sid: dict[str, dict[str, Any]], rework: set[str], shares: Counter[str]
) -> dict[str, Any]:
    """One group's review rounds, rework after review, and the `/sy:ship` workers' `needs-decision` and `bail-to-spec`
    returns in its PRs' sessions, a session that `shares` links to n PRs giving each 1/n.

    Both returns are None when none in the group has a recorded outcome and `returns_not_recorded` counts some without
    one. A PR with no known review rounds is left out of their median.
    """
    totals: Counter = Counter()
    for p in prs:
        for s in p["sessions"]:
            returns = (by_sid.get(s) or {}).get("worker_returns") or {}
            totals.update({k: n / shares[s] for k, n in returns.items()})
    returned = {k: round(n, 2) for k, n in totals.items()}
    missing = returned.pop(sessions.NOT_RECORDED, 0)
    known = bool(returned) or not missing
    rounds = [r for p in prs if (r := p["outcome"].get("review_rounds")) is not None]
    return {
        "prs": len(prs),
        "median_review_rounds": _median(rounds),
        "reworked": sum(p["ref"] in rework for p in prs),
        **{k: returned.get(k, 0) if known else None for k in ("needs_decision", "bail_to_spec")},
        "returns_not_recorded": missing,
        "evidence": [p["ref"] for p in prs[:3]],
    }


def _pr_numbers(prs: list[dict[str, Any]], by_sid: dict[str, dict[str, Any]]) -> dict[str, dict[str, float | None]]:
    """By PR ref, its `usd` and each of `SHARED_PR_MEASURES`, unrounded; a number nobody recorded is None.

    A session linked to n PRs gives each 1/n; `human_turns` shares a whole chat that way. `gate_rounds` counts each
    round number of a state file once, and is None when a dispatch did not log its round.
    """
    chats = {s: _chat(r) for s, r in by_sid.items()}
    chat_turns: Counter[str] = Counter()
    for s, r in by_sid.items():
        chat_turns[chats[s]] += r["interventions"]["user_turns"]
    linked = {p["ref"]: [s for s in p["sessions"] if s in by_sid] for p in prs}
    shares = Counter(s for p in prs for s in p["sessions"])
    chat_shares = Counter(c for sids in linked.values() for c in {chats[s] for s in sids})
    spawned = {s: _spawned(r) for s, r in by_sid.items()}
    rounds = {s: _logged_rounds(r) for s, r in by_sid.items()}
    numbers: dict[str, dict[str, float | None]] = {}
    for p in prs:
        sids = linked[p["ref"]]
        returns: Counter[str] = Counter()
        for s in sids:
            returns.update({k: n / shares[s] for k, n in (by_sid[s].get("worker_returns") or {}).items()})
        returned = bool(returns) and not returns[sessions.NOT_RECORDED]
        gates = [(s, found) for s in sids if (found := rounds[s]) != set()]
        # In ascending share, so that a round two sessions recorded counts once, at the larger share.
        by_round = {
            key: 1 / shares[s] for s, found in sorted(gates, key=lambda g: -shares[g[0]]) for key in found or ()
        }
        illegal = [n / shares[s] for s in sids if (n := by_sid[s].get("illegal_transitions")) is not None]
        numbers[p["ref"]] = {
            "usd": (p.get("tokens") or {}).get("usd_estimate"),
            "human_turns": sum(chat_turns[c] / chat_shares[c] for c in {chats[s] for s in sids}) if sids else None,
            "dispatches": sum(spawned[s] / shares[s] for s in sids) if sids else None,
            "gate_rounds": sum(by_round.values()) if gates and all(found for _, found in gates) else None,
            "illegal_transitions": sum(illegal) if illegal else None,
            **{k: returns[k] if returned else None for k in ("needs_decision", "bail_to_spec")},
        }
    return numbers


def _worked_until(p: dict[str, Any], by_sid: dict[str, dict[str, Any]]) -> str | None:
    """The latest `ended_at` in the chats linked to a PR, whole chats as `human_turns` takes them; None without one."""
    chats = {_chat(by_sid[s]) for s in p["sessions"] if s in by_sid}
    ended = [r["ended_at"] for r in by_sid.values() if _chat(r) in chats and r.get("ended_at")]
    return max(ended, key=sessions.parse_ts, default=None)


def _spawned(r: dict[str, Any]) -> int:
    return sum(((r.get("agents") or {}).get("spawned") or {}).values())


def _logged_rounds(r: dict[str, Any]) -> set[tuple[str, int]] | None:
    """Session row `r`'s GATE rounds as `(state file, number)`, the session standing in for a file nobody named.

    Empty when no GATE worker it dispatched logged a round or reached a new verdict, None when a round has no number.
    """
    dispatches = r.get("gate_dispatches") or []
    entries = [e for d in dispatches for e in d["rounds"]]
    unlogged = any(new and not d["rounds"] for d, new in zip(dispatches, _new_verdicts(dispatches), strict=True))
    if unlogged or any(not isinstance(e.get("round"), int) for e in entries):
        return None
    return {(str(e.get("state") or r["session_id"]), e["round"]) for e in entries}


def _new_verdicts(dispatches: list[dict[str, Any]]) -> list[list[str]]:
    """Per GATE dispatch of one session, the verdicts over a commit that no earlier dispatch had reviewed."""
    reviewed: set[str] = set()
    found = []
    for d in dispatches:
        found.append([v for v in d.get("verdicts") or [] if v not in reviewed])
        reviewed.update(found[-1])
    return found


def _pr_version(p: dict[str, Any], by_sid: dict[str, dict[str, Any]]) -> str:
    """`_pr_versions` as the one text a PR is grouped by."""
    return ", ".join(_pr_versions(p, by_sid)) or "no shipyard"


def _pr_versions(p: dict[str, Any], by_sid: dict[str, dict[str, Any]]) -> list[str]:
    """The Shipyard versions that shipped a PR: its `/sy:ship` sessions', else its other Shipyard sessions'.

    Empty when its sessions ran no Shipyard, and `unknown` when none of them is in the table.
    """
    ran = [by_sid[s] for s in p["sessions"] if s in by_sid]
    if not ran:
        return ["unknown"]
    ours = [r for r in ran if _ran_shipyard(r)]
    return _version_labels([r for r in ours if "sy:ship" in _skill_names(r)] or ours)


def _versions(rows: list[dict[str, Any]]) -> str:
    return ", ".join(_version_labels(rows))


def _version_labels(rows: list[dict[str, Any]]) -> list[str]:
    """Every version these sessions ran, oldest first, with `unknown` for a session none is known for."""
    found: dict[str, None] = {}
    for r in sorted(rows, key=lambda r: r.get("started_at") or ""):
        known = [session_versions.label(v) for v in r.get("plugin_versions") or []]
        found.update(dict.fromkeys(known or ["unknown"]))
    return list(found)


def _each_round_once(dispatches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """`dispatches` with a round's findings taken out where a later one's answer lists that whole round again.

    A round is the same by state file, number and commit: one session can ship two tasks, or one task twice.
    """
    whole: set[tuple[Any, Any, Any]] = set()
    kept = []
    for d in reversed(dispatches):
        rounds = []
        for e in d["rounds"]:
            again = (e.get("state"), e.get("round"), e.get("commit")) in whole
            rounds.append({**e, "findings": []} if again else e)
        kept.append({**d, "rounds": rounds})
        whole |= {(e.get("state"), e.get("round"), e.get("commit")) for e in rounds if e.get("whole")}
    return kept[::-1]


def _gate_round_costs(rows: list[dict[str, Any]], prs: list[dict[str, Any]], prices: dict[str, Any]) -> dict[str, Any]:
    """Cost of each GATE round against the breaking findings it accepted, by round, repository, path and version.

    A round is the `ship-gate` dispatch that recorded it or ran a `sy:gate` to a verdict, costed with every agent
    it ran, plus any earlier dispatch in the session that did neither: a worker that ends its turn while its
    `sy:gate` runs in the background leaves the round to a continuation. A round whose worker never logged it
    is numbered after the session's previous round and counted in `unlogged`, its findings unknown; a verdict over
    a `REVIEWED_SHA` the session already reviewed opens no round, and a dispatch recording only round numbers the
    session already recorded adds its cost and findings to the latest of them without opening one; by round, each
    finding counts under the round its log entry names. An answer with the `whole` round replaces what the run's
    earlier dispatches recorded of it. `closing` is
    the work after a session's last round, such as CI, promotion and thread replies. Its repository and path
    (the PR's `Approach:` marker) come from the PR its session links to, else `unknown`. `source` and `kind`
    exist only on rounds recorded after they were added; earlier findings count under `unrecorded`.
    """
    pr_of = {s: p for p in prs for s in p["sessions"]}
    empty = {
        "dispatches": 0,
        "usd": 0.0,
        "accepted_breaking": 0,
        "rounds_with_breaking": 0,
        "unlogged": 0,
        "evidence": [],
    }
    by: dict[str, dict[str, dict[str, Any]]] = {"round": {}, "repo": {}, "path": {}, "version": {}}
    sources: Counter[str] = Counter()
    kinds: Counter[str] = Counter()
    seen: dict[str, str | None] = {}
    for r in rows:
        pr = pr_of.get(r["session_id"]) or {}
        repo = pr.get("repo") or _remote_slug(r.get("cwd")) or "unknown"
        carried, last, dispatches = 0.0, 0, _each_round_once(r.get("gate_dispatches") or [])
        recorded: set[int] = set()
        broke: set[int] = set()
        broke_by_entry: set[int] = set()
        for i, (d, new_shas) in enumerate(zip(dispatches, _new_verdicts(dispatches), strict=True)):
            numbers = [e["round"] for e in d["rounds"] if isinstance(e.get("round"), int)]
            unlogged = not numbers and bool(new_shas)
            usd = sum(sum(_cost(m, c, prices, seen).values()) for m, c in d["tokens"].items())
            if not numbers and not unlogged and i < len(dispatches) - 1:
                carried += usd
                continue
            usd, carried = usd + carried, 0.0
            repeat = bool(numbers) and recorded.issuperset(numbers)
            recorded.update(numbers)
            if not repeat:
                last = numbers[-1] if numbers else last + len(new_shas) if unlogged else last
            n = numbers[-1] if repeat else last
            label = "closing" if not numbers and not unlogged else str(n) if n < 4 else "4+"
            accepted = [f for e in d["rounds"] for f in e["findings"] if f.get("disposition") == "accepted"]
            breaking = [f for f in accepted if f.get("impact") in ship_events.BREAKING]
            first_break = bool(breaking) and not (repeat and n in broke)
            if numbers and breaking:
                broke.add(n)
            sources.update(f.get("source") or "unrecorded" for f in breaking)
            kinds.update(f.get("kind") or "unrecorded" for f in accepted)
            path = pr.get("approach_marker") or "unknown"
            for axis, key in (("round", label), ("repo", repo), ("path", path), ("version", _versions([r]))):
                b = by[axis].setdefault(key, {**empty, "evidence": []})
                b["dispatches"] += 0 if repeat else 1
                b["usd"] += usd
                b["unlogged"] += unlogged
                if len(b["evidence"]) < 3 and r["session_id"] not in b["evidence"]:
                    b["evidence"].append(r["session_id"])
                if axis != "round":
                    b["accepted_breaking"] += len(breaking)
                    b["rounds_with_breaking"] += first_break
            for e in d["rounds"]:
                e_round = e.get("round")
                logged = isinstance(e_round, int)
                b = by["round"].setdefault(
                    (str(e_round) if e_round < 4 else "4+") if logged else label, {**empty, "evidence": []}
                )
                e_breaking = [
                    f
                    for f in e["findings"]
                    if f.get("disposition") == "accepted" and f.get("impact") in ship_events.BREAKING
                ]
                b["accepted_breaking"] += len(e_breaking)
                b["rounds_with_breaking"] += bool(e_breaking) and not (logged and e_round in broke_by_entry)
                if logged and e_breaking:
                    broke_by_entry.add(e_round)
    for axis in by.values():
        for b in axis.values():
            b["usd_per_accepted_breaking"] = (
                round(b["usd"] / b["accepted_breaking"], 2) if b["accepted_breaking"] else None
            )
            b["usd"] = round(b["usd"], 2)
    return {
        "dispatches": sum(b["dispatches"] for b in by["round"].values()),
        "by_round": dict(sorted(by["round"].items())),
        "by_repo": by["repo"],
        "by_path": by["path"],
        "by_version": by["version"],
        "accepted_breaking_by_source": dict(sources.most_common()),
        "accepted_by_kind": dict(kinds.most_common()),
    }


def _below_default(
    rows: list[dict[str, Any]], prs: list[dict[str, Any]], fills: dict[str, list[dict]] | None = None
) -> dict[str, Any]:
    """Shipyard dispatches whose model or effort sat below the shipped default, per agent, with their PRs' outcomes.

    Models compare through the shipped tiers. A field a dispatch left out counts only through `fills`, the guard's
    log of what it filled in below the shipped default. An effort passed to a `config.REVIEW_EFFORT_AGENTS` agent is
    the session's choice, which `_review_efforts` reports, so it does not count here.
    """
    shipped = json.loads((config.plugin_root() / "config" / "defaults.json").read_text(encoding="utf-8"))["models"]
    tiers, order, efforts = shipped["tiers"], config.MODEL_ORDER, config.EFFORT_ORDER
    outcomes = {s: p["outcome"]["state"] for p in prs for s in p["sessions"]}
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        passed, filled = r.get("dispatch_bindings") or [], (fills or {}).get(r["session_id"], [])
        for b, chosen in [*((b, True) for b in passed), *((b, False) for b in filled)]:
            name = b["agent"].split(":")[-1]
            want = shipped["agents"].get(name) if b["agent"].startswith("sy:") else None
            if not want:
                continue
            low = []
            model, floor = tiers.get(b["model"], b["model"]), tiers.get(want["model"], want["model"])
            if model in order and floor in order and order.index(model) < order.index(floor):
                low.append("model")
            chosen = chosen and name in config.REVIEW_EFFORT_AGENTS
            if not chosen and b["effort"] in efforts and want.get("effort") in efforts:
                low += ["effort"] * (efforts.index(b["effort"]) < efforts.index(want["effort"]))
            if not low:
                continue
            e = out.setdefault(name, {"dispatches": 0, "fields": [], "sessions": [], "pr_outcomes": Counter()})
            e["dispatches"] += b["count"]
            e["fields"] = sorted(set(e["fields"]) | set(low))
            if r["session_id"] not in e["sessions"]:
                e["sessions"].append(r["session_id"])
                e["pr_outcomes"][outcomes.get(r["session_id"], "no PR")] += 1
    return {k: {**v, "pr_outcomes": dict(v["pr_outcomes"])} for k, v in sorted(out.items())}


def _review_efforts(rows: list[dict[str, Any]], prs: list[dict[str, Any]]) -> dict[str, Any]:
    """The efforts plan reviews were dispatched at, per workflow, agent and effort, with their PRs' outcomes.

    A session that ran several planning skills counts under all of them joined by `+`, and one that ran none under
    `other`. An effort the dispatch left out is `unset`: it ran at the agent's binding.
    """
    outcomes = {s: p["outcome"]["state"] for p in prs for s in p["sessions"]}
    out: dict[str, dict[str, dict[str, Any]]] = {}
    for r in rows:
        ran = _skill_names(r)
        workflow = "+".join(s.removeprefix("sy:") for s in PLANNING_SKILLS if s in ran) or "other"
        efforts: Counter[tuple[str, str]] = Counter()
        for b in r.get("dispatch_bindings") or []:
            name = b["agent"].removeprefix("sy:")
            if b["agent"].startswith("sy:") and name in config.REVIEW_EFFORT_AGENTS:
                efforts[name, b["effort"] or "unset"] += b["count"]
        for (name, effort), count in efforts.items():
            e = out.setdefault(workflow, {}).setdefault(name, {})
            e = e.setdefault(effort, {"dispatches": 0, "sessions": [], "pr_outcomes": {}})
            state = outcomes.get(r["session_id"], "no PR")
            e["dispatches"] += count
            e["sessions"].append(r["session_id"])
            e["pr_outcomes"][state] = e["pr_outcomes"].get(state, 0) + 1
    return out


def _weekly(rows: list[dict[str, Any]], facets: dict[str, dict[str, Any]], tz: str) -> list[dict[str, Any]]:
    """Per local week in `tz` of each session's last activity: sessions, chats, achieved share, cost, and friction per
    chat (a fork folds into the session it was forked from)."""
    weeks: dict[date, list[dict[str, Any]]] = {}
    for r in rows:
        if r["session_id"] in facets and r.get("ended_at"):
            d = sessions.parse_ts(r["ended_at"]).astimezone(ZoneInfo(tz)).date()
            weeks.setdefault(d - timedelta(days=d.weekday()), []).append(r)
    prices = _prices()
    out = []
    for wk, rs in sorted(weeks.items()):
        fs = [facets[r["session_id"]] for r in rs]
        rated = [f["outcome"] for f in fs if f.get("outcome") != "unclear"]
        friction: Counter = Counter()
        for f in fs:
            friction.update({k: n for k, n in (f.get("friction") or {}).items() if isinstance(n, int)})
        chats = _chats(rs)
        out.append(
            {
                "week": wk.isoformat(),
                "sessions": len(rs),
                "chats": chats,
                "achieved_share": round(sum(o in ("fully_achieved", "mostly_achieved") for o in rated) / len(rated), 2)
                if rated
                else None,
                "usd_estimate": session_costs(rs, prices)["usd_estimate"],
                "friction_per_chat": {k: round(n / chats, 2) for k, n in friction.most_common()},
            }
        )
    return out


def _shipyard_scan(path: Path, sid: str, skip_uuids: frozenset[str] = frozenset()) -> dict[str, Any]:
    """Main-thread Shipyard signals of one transcript; a `/clear` that opens it has `agents_in_flight: None`.

    A record whose `uuid` is in `skip_uuids` is history a fork copied from its parent and is not read.
    """
    s: dict[str, Any] = {
        "first_context": None,
        "clears": [],
        "tool_errors": Counter(),
        "validation_errors": 0,
        "hook_blocks": 0,
        "classifier_denials": 0,
        "ask_wait_minutes": [],
        "handbacks": 0,
        "handback_chars": 0,
        "pointers": {},
    }
    names: dict[str, str] = {}
    asked: dict[str, str] = {}
    in_flight: set[str] = set()
    pending: dict[str, Any] | None = None
    started = False
    for n, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("uuid") in skip_uuids:
            continue
        kind, ts = rec.get("type"), rec.get("timestamp")
        if kind in ("queue-operation", "attachment"):
            if done := _notified(line) & in_flight:
                in_flight -= done
                s["handbacks"] += 1
                s["handback_chars"] += len(line)
            continue
        if kind not in ("user", "assistant") or not ts or rec.get("isMeta") or rec.get("isCompactSummary"):
            continue
        msg = rec.get("message") or {}
        content = msg.get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        blocks = [b for b in blocks if isinstance(b, dict)]
        if kind == "assistant":
            started = True
            if s["first_context"] is None and isinstance(msg.get("usage"), dict):
                s["first_context"] = context_tokens(msg["usage"])
            for b in (b for b in blocks if b.get("type") == "tool_use"):
                names[b.get("id", "")] = str(b.get("name"))
                if b.get("name") == "AskUserQuestion":
                    asked[b.get("id", "")] = ts
            continue
        for b in blocks:
            if b.get("type") == "text":
                text = b.get("text", "")
                if done := _notified(text) & in_flight:
                    in_flight -= done
                    s["handbacks"] += 1
                    s["handback_chars"] += len(text)
                for cmd in _COMMAND_NAME.findall(text):
                    if cmd == "clear":
                        pending = {"line": n, "at": ts[11:19], "agents_in_flight": len(in_flight) if started else None}
                    elif pending and cmd.startswith("sy:"):
                        s["clears"].append({**pending, "skill": cmd})
                        pending = None
                    elif cmd not in sessions.HOUSEKEEPING:
                        pending = None
                continue
            if b.get("type") != "tool_result":
                continue
            tid, text = b.get("tool_use_id", ""), _text(b.get("content"))
            name = names.get(tid, "unknown")
            if tid in asked:
                waited = sessions.parse_ts(ts) - sessions.parse_ts(asked.pop(tid))
                s["ask_wait_minutes"].append(round(waited.total_seconds() / 60, 1))
            if name in sessions.AGENT_TOOLS and text.lstrip().startswith(ASYNC_LAUNCH):
                in_flight.add(m.group(1) if (m := _AGENT_ID.search(text)) else tid)
            elif name in sessions.AGENT_TOOLS:
                s["handbacks"] += 1
                s["handback_chars"] += len(text)
            if not b.get("is_error"):
                continue
            s["tool_errors"][name] += 1
            hit = next(
                (
                    k
                    for k, needles in (
                        ("hook_blocks", (sessions.HOOK_BLOCK,)),
                        ("classifier_denials", (CLASSIFIER_DENIAL,)),
                        ("validation_errors", VALIDATION_ERROR),
                    )
                    if any(x in text for x in needles)
                ),
                None,
            )
            if hit:
                s[hit] += 1
                ptrs = s["pointers"].setdefault(hit, [])
                if len(ptrs) < 3:
                    ptrs.append(f"{sid[:8]}:L{n} {ts[11:19]} {name}")
    s["tool_errors"] = dict(s["tool_errors"].most_common())
    s["open_agents_at_end"] = len(in_flight)
    return s


def _predecessor(r: dict[str, Any], rows: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The session in the same project folder that ended last before `r` started: the one a leading `/clear` closed."""
    before = [
        x
        for x in rows
        if x["project_dir"] == r["project_dir"]
        and x.get("projects_root") == r.get("projects_root")
        and x["session_id"] != r["session_id"]
        and x.get("ended_at")
        and x["ended_at"] <= r["started_at"]
    ]
    return max(before, key=lambda x: x["ended_at"]) if before else None


def _notified(text: str) -> set[str]:
    return {i for groups in _NOTIFIED.findall(text) for i in groups if i}


def _signal_totals(per: list[dict[str, Any]]) -> dict[str, Any]:
    waits = [w for s in per for w in s["ask_wait_minutes"]]
    clears = [c for s in per for c in s["clears"]]
    handbacks = sum(s["handbacks"] for s in per)
    return {
        "sessions": len(per),
        "chats": len({s.get("chat", s["session"]) for s in per}),
        "median_first_context": _median([s["first_context"] for s in per if s["first_context"] is not None]),
        "median_peak_context": _median([s["peak_context"] for s in per if s["peak_context"] is not None]),
        "compactions": sum(s["compactions"] for s in per),
        "clears_into_sy": len(clears),
        "clears_with_agents_in_flight": sum(1 for c in clears if c["agents_in_flight"]),
        "tool_errors": sum(sum(s["tool_errors"].values()) for s in per),
        "validation_errors": sum(s["validation_errors"] for s in per),
        "hook_blocks": sum(s["hook_blocks"] for s in per),
        "classifier_denials": sum(s["classifier_denials"] for s in per),
        "asks": len(waits),
        "median_ask_wait_minutes": _median(waits),
        "max_ask_wait_minutes": max(waits, default=None),
        "handbacks": handbacks,
        "mean_handback_chars": round(sum(s["handback_chars"] for s in per) / handbacks) if handbacks else None,
    }


def _feedback_md(disc: dict[str, Any]) -> str:
    fb, window = disc["shipyard_feedback"], disc["window"]
    totals = fb["signals"]["totals"]
    md = [
        f"# Shipyard feedback: {window['since']} to {window['until']}",
        "",
        "Facts about Shipyard from the sessions that ran a `sy:` skill, never about the person."
        " A pointer `<session>:L<n> HH:MM:SS` is a session id prefix, a transcript line and a UTC time.",
        "",
        "## Summary",
        "",
        fb["summary"],
        "",
        "## Signals",
        "",
        *(f"- {k}: {v}" for k, v in totals.items()),
        "",
        "| session | skills | first ctx | peak ctx | compactions | clears (agents in flight) | tool errors "
        "| hook blocks | denials | validation | ask waits, min | hand-backs (chars) |",
        "|---" * 12 + "|",
    ]
    for s in fb["signals"]["sessions"]:
        clears = ", ".join(
            f"L{c['line']} {c['skill']} ({'?' if c['agents_in_flight'] is None else c['agents_in_flight']})"
            for c in s["clears"]
        )
        errors = ", ".join(f"{k} {v}" for k, v in s["tool_errors"].items())
        md.append(
            f"| {s['session']} | {' '.join(s['skills'])} | {s['first_context']} | {s['peak_context']} "
            f"| {s['compactions']} | {clears} | {_cell(errors)} | {s['hook_blocks']} | {s['classifier_denials']} "
            f"| {s['validation_errors']} | {' '.join(map(str, s['ask_wait_minutes']))} "
            f"| {s['handbacks']} ({s['handback_chars']}) |"
        )
    pointers = [p for s in fb["signals"]["sessions"] for ps in s["pointers"].values() for p in ps]
    if pointers:
        md += ["", "Pointers: " + "; ".join(pointers)]
    md += ["", "## Findings"]
    for c in FEEDBACK_CLASSES:
        hits = [f for f in fb["findings"] if f["class"] == c]
        if hits:
            md += ["", f"### {c} ({len(hits)})"]
            md += [f"- [{f['skill']}] {f['what']} Evidence: {'; '.join(f['evidence'])}. Fix: {f['fix']}" for f in hits]
    reports = fb.get("problem_reports") or []
    if reports:
        md += ["", f"## Problem reports ({len(reports)})", "", "Reported by agents through `report_problem`."]
        md += [
            f"- {r['count']}x {r['what']} (where: {r['where'] or 'unknown'}; runs: {', '.join(r['runs'])})"
            for r in reports
        ]
    return "\n".join(md) + "\n"


def _filled(disc: dict[str, Any]) -> dict[str, bool]:
    usage = disc.get("shipyard_usage") or {}
    return {
        "analysis": bool(disc.get("analysis")),
        "patterns[].why": all(x.get("why") not in (None, "", "unknown") for x in disc.get("patterns") or []),
        "vision_closeness": (disc.get("vision_closeness") or {}).get("rating") not in (None, "", "unknown"),
        "shipyard_usage": bool(usage.get("tried") or usage.get("skipped")),
        "control": bool(disc.get("control")),
        "pain_points": bool(disc.get("pain_points")),
    }


def _approval_hashes(out: Path, disc: dict[str, Any]) -> dict[str, str]:
    """sha256 of each shared file in `out`; discovery.json is hashed from `disc` as canonical JSON, less `approval`."""
    content = json.dumps({k: v for k, v in disc.items() if k != "approval"}, sort_keys=True).encode()
    files = {f: hashlib.sha256((out / f).read_bytes()).hexdigest() for f in SHARED_FILES if (out / f).is_file()}
    return {**files, "discovery.json": hashlib.sha256(content).hexdigest()}


def _own_words(source: str | None) -> bool:
    return source in ("own_words", "both")


def _quote(why: str | None, source: str | None) -> str:
    if _own_words(source):
        return f'"{why}"' + (" (with a pick)" if source == "both" else "")
    return f"{why} (pick)" if source == "option" else str(why)


def _cell(text: str | None) -> str:
    return (text or "").replace("|", "/").replace("\n", " ")


def _lines(p: dict[str, Any]) -> int:
    size = p.get("size") or {}
    if size.get("code_lines") is not None:
        return size["code_lines"]
    return (size.get("additions") or 0) + (size.get("deletions") or 0)


def _median(vals: list[int]) -> float | None:
    return median(vals) if vals else None


def _prices() -> dict[str, Any]:
    return json.loads(PRICING.read_text(encoding="utf-8"))


def _price(model: str, prices: dict[str, Any], seen: dict[str, str | None]) -> dict[str, float]:
    """The price of the longest table entry `model` starts with; records that entry, or None, in `seen`.

    A `long:` model, a request over its long-context threshold, prices only from its exact `long:` entry and raises
    ValueError without one.
    """
    if model.startswith("long:"):
        if model not in prices["models"]:
            raise ValueError(f"{model} has no exact entry in the price table: add one to {PRICING}")
        match = model
    else:
        match = max((k for k in prices["models"] if model.startswith(k)), key=len, default=None)
    seen[model] = match
    return prices["models"][match] if match else {}


def _pricing_flags(seen: dict[str, str | None]) -> dict[str, Any]:
    return {
        "unpriced_models": sorted(m for m, k in seen.items() if k is None),
        "prefix_priced_models": {m: k for m, k in sorted(seen.items()) if k and k != m},
    }


def _pricing_summary(cost: dict[str, Any]) -> dict[str, Any]:
    return {k: cost.get(k) for k in ("unpriced_models", "unpriced_tokens", "prefix_priced_models")}


def _cost(model: str, counts: dict[str, int], prices: dict[str, Any], seen: dict[str, str | None]) -> dict[str, float]:
    p = _price(model, prices, seen)
    if not p:
        return {}
    m = prices["cache_write_multipliers"]
    w5, w1 = counts.get("cache_write_5m_input_tokens", 0), counts.get("cache_write_1h_input_tokens", 0)
    unsplit = max(counts.get("cache_creation_input_tokens", 0) - w5 - w1, 0)
    return {
        "input": counts.get("input_tokens", 0) * p["input"] / 1e6,
        "output": (counts.get("output_tokens", 0) + counts.get("output_tokens_estimated", 0)) * p["output"] / 1e6,
        "cache_read": counts.get("cache_read_input_tokens", 0) * p["cache_read"] / 1e6,
        "cache_write_5m": (w5 + unsplit) * p["input"] * m["5m"] / 1e6,
        "cache_write_1h": w1 * p["input"] * m["1h"] / 1e6,
    }


def _split_share(rows: list[dict[str, Any]], shares: Counter, prices: dict[str, Any]) -> dict[str, Any] | None:
    """A PR's share of its sessions' tokens and cost: a session linked to n PRs gives each 1/n.

    `usd_estimate` is None when any of its tokens ran on a model the price table lacks.
    """
    if not rows:
        return None
    tokens: Counter = Counter()
    usd = 0.0
    seen: dict[str, str | None] = {}
    for r in rows:
        n = shares[r["session_id"]] or 1
        for side in ("main", "subagents"):
            for model, counts in ((r.get("tokens") or {}).get(side) or {}).items():
                tokens.update({k: v / n for k, v in counts.items() if k.endswith("_tokens")})
                usd += sum(_cost(model, counts, prices, seen).values()) / n
    flags = _pricing_flags(seen)
    usd_estimate = None if flags["unpriced_models"] else round(usd, 2)
    return {**{k: round(v) for k, v in tokens.items()}, "usd_estimate": usd_estimate, **flags}


def _session_table(roots: list[Path], window: tuple[datetime, datetime], out: Path) -> tuple[list[dict[str, Any]], int]:
    """The session table for sessions overlapping `[start, end)`, and how many headless sessions it left out.

    A table already in `out` is reused when `sessions.meta.json` shows it was built by this version from these roots
    and this window, and raises ValueError naming the fix, a new `out`, otherwise; it is never rebuilt in place."""
    table, meta = out / "sessions.jsonl", out / "sessions.meta.json"
    start, end = window
    key = {
        "version": SESSION_TABLE_VERSION,
        "start": start.isoformat(),
        "end": end.isoformat(),
        "tz": str(start.tzinfo),
        "projects": sorted(str(p) for p in roots),
    }
    if meta.is_file():
        built = _read_json(meta)
        changed = sorted(k for k in key if built["key"].get(k) != key[k])
        if changed:
            raise ValueError(
                f"{table} was built for another {', '.join(changed)} than this call's: pass retro_gather a new `out`"
            )
        return _read_jsonl(table), built["headless_left_out"]
    collected = sessions.collect(roots, start, end)
    rows = sorted((r for r in collected if r.get("entrypoint") not in HEADLESS), key=lambda r: r["started_at"])
    _write_jsonl(table, rows)
    headless = len(collected) - len(rows)
    meta.write_text(json.dumps({"key": key, "headless_left_out": headless}) + "\n", encoding="utf-8")
    return rows, headless


def _window(since: date, until: date, tz: str) -> tuple[datetime, datetime]:
    """Local days `since`..`until` in `tz` as `[start, end)`."""
    zone = ZoneInfo(tz)
    return datetime.combine(since, time.min, zone), datetime.combine(until + timedelta(days=1), time.min, zone)


_STRICT_VALIDATOR = jsonschema.validators.extend(
    jsonschema.Draft202012Validator,
    type_checker=jsonschema.Draft202012Validator.TYPE_CHECKER.redefine(
        "integer", lambda _, x: isinstance(x, int) and not isinstance(x, bool)
    ),
)


def _transcript_key(r: dict[str, Any], facet_schema: str) -> dict[str, int | str | None]:
    st = (Path(r["projects_root"]) / r["project_dir"] / f"{r['session_id']}.jsonl").stat()
    return {
        "size": st.st_size,
        "mtime": st.st_mtime_ns,
        "facet_schema": facet_schema,
        "forked_from": r.get("forked_from"),
    }


def _seed_cache(
    seed: Path,
    rows: list[dict[str, Any]],
    keys: dict[str, dict[str, int | str | None]],
    cache: dict[str, Any],
    path: Path,
    facet_schema: dict[str, Any],
) -> int:
    """Add `seed`'s facets for sessions that still end, and fork, where its table says to `cache` and `path`; return
    how many.

    A facet that, with its defaults filled, does not validate against `facet_schema` is left for `sy:session-read`.
    """
    seeded = {r["session_id"]: r for r in _read_jsonl(seed / "sessions.jsonl")}
    facets = seed / LOCAL_FACETS if (seed / LOCAL_FACETS).is_file() else seed / "facets.jsonl"
    old = {f["session_id"]: f for f in _read_jsonl(facets)}
    valid = _STRICT_VALIDATOR(facet_schema).is_valid
    added = 0
    for r in rows:
        s = r["session_id"]
        facet = {"approach_own_words": "unknown", **old.get(s, {})}
        if (
            s in old
            and s in seeded
            and all(seeded[s].get(k) == r.get(k) for k in ("ended_at", "forked_from"))
            and not (s in cache and _same_key(cache[s], keys[s]))
            and valid(facet)
        ):
            cache[s] = {"session_id": s, **keys[s], "facet": facet}
            added += 1
    atomic_write(path, "".join(json.dumps(e) + "\n" for e in cache.values()))
    return added


def _earlier_runs(out: Path, seed: Path | None) -> list[Path]:
    """Run folders beside `out`, and `seed`, newest first: where comment tags may already exist."""
    found = [
        d for d in out.parent.iterdir() if d.is_dir() and d.resolve() != out.resolve() and (d / "comments").is_dir()
    ]
    if seed and (seed / "comments").is_dir():
        found.append(seed)
    return sorted(set(found), key=lambda d: (d / "comments").stat().st_mtime, reverse=True)


def _earlier_tags(runs: Iterable[Path]) -> dict[str, tuple[str, dict[str, Any]]]:
    """Comment id to `(body, tag)` from each run's tagged batches; the first run to tag an id wins."""
    known: dict[str, tuple[str, dict[str, Any]]] = {}
    for run in runs:
        for tags in sorted((run / "comments").glob("tags-*.json")):
            suffix = tags.name.removeprefix("tags-")
            batch = tags.with_name(REUSED_COMMENTS if suffix == "reused.json" else f"batch-{suffix}")
            if not batch.is_file():
                continue
            bodies = {c["id"]: c["body"] for c in _read_json(batch)}
            for t in _read_json(tags):
                if t["id"] in bodies:
                    known.setdefault(t["id"], (bodies[t["id"]], t))
    return known


def _same_key(entry: dict[str, Any], key: dict[str, int | str | None]) -> bool:
    return all(entry.get(k) == v for k, v in key.items())


def _warned(rows: list[dict[str, Any]]) -> int:
    return sum(1 for r in rows if r["warnings"] or r["usage"]["warnings"])


def _read_cache(path: Path) -> dict[str, dict[str, Any]]:
    return {e["session_id"]: e for e in _read_jsonl(path)} if path.is_file() else {}


def _consumer_facet(facet: dict[str, Any], row: dict[str, Any]) -> dict[str, Any]:
    start = sessions.parse_ts(row["started_at"]).isoformat() if row.get("started_at") else None
    where = {"start": start, "cwd": row.get("cwd"), "repo": _remote_slug(row.get("cwd"))}
    return {"session_id": facet["session_id"], **where, **facet, "approach": _stages(facet)}


def _events(main: Path, skip_uuids: frozenset[str] = frozenset()) -> list[tuple[int, str]]:
    events: list[tuple[int, str]] = []
    names: dict[str, str] = {}
    for n, line in enumerate(main.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            continue
        if rec.get("type") not in ("user", "assistant") or not rec.get("timestamp") or rec.get("isMeta"):
            continue
        if rec.get("uuid") in skip_uuids:
            continue
        content = (rec.get("message") or {}).get("content")
        blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
        for b in blocks if isinstance(blocks, list) else []:
            if not isinstance(b, dict):
                continue
            if b.get("type") == "tool_use":
                names[b.get("id", "")] = str(b.get("name"))
            text = _render_block(rec["type"], b, names)
            if text:
                events.append((n, f"L{n} {rec['timestamp'][11:19]} {text}"))
    return events


def _render_block(role: str, b: dict[str, Any], names: dict[str, str]) -> str:
    t = b.get("type")
    if t == "text" and role == "user" and (cmd := _COMMAND.search(b.get("text", ""))):
        return f"COMMAND: /{cmd.group(1).lstrip('/')} {_flat(cmd.group(2) or '')[:200]}".rstrip()
    if t == "text" and role == "user" and not sessions.WRAPPER.sub("", b.get("text", "")).strip():
        return ""
    if t == "text" and b.get("text", "").strip():
        limit = 600 if role == "user" else 300
        return f"{role.upper()}: {_flat(b['text'])[:limit]}"
    if t == "tool_use":
        limit = 600 if b.get("name") == "AskUserQuestion" else 200
        return f"TOOL {b.get('name')}: {_flat(json.dumps(b.get('input'), default=str))[:limit]}"
    if t == "tool_result" and b.get("is_error"):
        return f"ERROR: {_flat(_text(b.get('content')))[:200]}"
    if t == "tool_result" and names.get(b.get("tool_use_id", "")) == "AskUserQuestion":
        return f"ANSWER: {_flat(_text(b.get('content')))[:400]}"
    return ""


def _digest(lines: list[str]) -> str:
    """Fit a session's events in DIGEST_CHARS, dropping in order: plain tool calls, then assistant text.

    Human turns, commands, answers, errors and skill or agent calls are never dropped; each cut leaves a marker.
    """
    kept = [x for x in lines if _kind(x) != "TOOL" or _tool(x) in KEY_TOOLS]
    if _size(lines) > DIGEST_CHARS and len(kept) < len(lines):
        lines = [*kept, f"[{len(lines) - len(kept)} other tool calls left out]"]
    if _size(lines) > DIGEST_CHARS:
        spoken = [x for x in lines if _kind(x) != "ASSISTANT"]
        lines = [*spoken, f"[{len(lines) - len(spoken)} assistant messages left out]"]
    return "\n".join(lines) + "\n"


def _kind(line: str) -> str:
    m = _EVENT.match(line)
    return m.group(1) if m else ""


def _tool(line: str) -> str:
    m = _EVENT.match(line)
    return (m.group(2) or "") if m else ""


def _size(lines: list[str]) -> int:
    return sum(len(x) + 1 for x in lines)


def _session_repos(r: dict[str, Any], keys: tuple[str, ...] = (*LINK_URL_KEYS, "pr_urls_mentioned")) -> set[str]:
    repos = {m.group(1) for u in _urls(r, keys) for m in [_PR_URL.match(u)] if m}
    if slug := _remote_slug(r.get("cwd")):
        repos.add(slug)
    return repos


def _urls(r: dict[str, Any], keys: tuple[str, ...]) -> list[str]:
    lk = r.get("links") or {}
    return [u for k in keys for u in lk.get(k) or []]


def _overlaps(r: dict[str, Any], p: dict[str, Any]) -> bool:
    end = p.get("merged_at") or p.get("closed_at")
    started, ended = sessions.parse_ts(r["started_at"]), sessions.parse_ts(r["ended_at"])
    return ended >= sessions.parse_ts(p["created_at"]) and (end is None or started <= sessions.parse_ts(end))


def _stages(facet: dict[str, Any]) -> list[str]:
    """A facet's approach stages in order; a facet written before stages were a list holds one string."""
    v = facet.get("approach")
    return [v] if isinstance(v, str) else list(v or [])


def _batch_repo_key(path: Path) -> str:
    return path.stem.split("-", 1)[1].rsplit("-", 1)[0]


def _reconcile(expected: list[str], got: list[str], what: str) -> None:
    dup = sorted(k for k, n in Counter(got).items() if n > 1)
    missing, extra = sorted(set(expected) - set(got)), sorted(set(got) - set(expected))
    assert not (dup or missing or extra), (
        f"{what}: {len(missing)} missing {missing[:5]}, {len(extra)} extra {extra[:5]}, duplicated {dup[:5]}"
    )


def _clear(d: Path, *patterns: str) -> None:
    d.mkdir(parents=True, exist_ok=True)
    stale = [f for pattern in patterns for f in d.glob(pattern)]
    for f in stale:
        f.unlink()
    if stale:
        print(f"removed {len(stale)} files an earlier run left in {d}", file=sys.stderr)


@cache
def _remote_slug(cwd: str | None) -> str | None:
    if not cwd or not Path(cwd).is_dir():
        return None
    res = subprocess.run(["git", "-C", cwd, "remote", "get-url", "origin"], capture_output=True, text=True)
    m = re.search(r"[:/]([^/\s:]+/[^/\s]+?)(?:\.git)?$", res.stdout.strip())
    return m.group(1) if m else None


def _ref(p: dict[str, Any]) -> str:
    return f"{p['repo']}#{p['number']}"


def _text(content: Any) -> str:
    if isinstance(content, list):
        return " ".join(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return str(content or "")


def _flat(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def _write_jsonl(path: Path, rows: list[dict[str, Any]]) -> None:
    path.write_text("".join(json.dumps(r, default=str) + "\n" for r in rows), encoding="utf-8")

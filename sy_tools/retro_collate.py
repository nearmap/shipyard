"""`/sy:retro collate`: pool every retro window per person into `collation.json` and `collation.md`.

`collate` backs the `retro_collate` MCP tool. Each window is checked against the discovery schema and every defect
is reported as drift, never raised; free text is redacted before it is copied, and the written files are scanned for
what slipped through. The hypotheses of earlier retros, `retro_hypotheses`, are checked against the same windows.
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from datetime import UTC, date, datetime
import json
import lzma
import math
from pathlib import Path
import re
from statistics import median
from typing import Any, TypeGuard
import zipfile
import zlib

from compression import zstd

from . import retro, retro_hypotheses, state_lock
from .atomic import atomic_write
from .retro_hypotheses import SIGNAL_COUNTS

V3 = "shipyard.discovery.v3"
UNREADABLE_ZIP = (
    zipfile.BadZipFile,
    ValueError,
    OSError,
    EOFError,
    zlib.error,
    lzma.LZMAError,
    zstd.ZstdError,
    RuntimeError,
    NotImplementedError,
)
MIN_PAIRS = 8
OUTCOMES = ("review_rounds", "hours_to_merge", "ci_failed_commits", "reworked")
UNDERCOUNTS = {"reviews": "review_rounds", "commits": "ci_failed_commits", "commits.contexts": "ci_failed_commits"}
"""The outcome that each connection in `outcome.truncated` leaves too low."""
ROUTES = (
    ("ship", frozenset({"sy:ship", "sy:doit"})),
    ("mvp", frozenset({"sy:mvp"})),
    ("spec/plan", frozenset({"sy:spec", "sy:plan"})),
    ("report/spike/whiteboard", frozenset({"sy:report", "sy:spike", "sy:whiteboard", "sy:colab", "sy:explain"})),
)
ENDINGS = ("pr", "analysis", "doc", "spec", "plan", "review")
READ_KEYS = (
    "generated_at",
    "window.since",
    "window.until",
    "approval.status",
    "sessions.count",
    "sessions.shipyard.level",
    "prs",
    "analysis.goals.T1.prs_reworked_after_review",
    "analysis.goals.T3.by_class_share",
    "analysis.goals.T3.subagent_share",
    "analysis.goals.T3.median_peak_context",
    "patterns",
    "vision_closeness",
    "control",
    "pain_points",
    "shipyard_usage",
)
V2_CAVEATS = ("forks not deduped", "size includes generated files")
ABSENT = "absent"
WEIGHTED = "session-weighted across windows"
TOO_FEW = "too few PRs for an estimate"
NO_VARIATION = "no variation"
FEW_PEOPLE = "fewer than 3 people"
NO_SHIPYARD = "no Shipyard"
UNKNOWN = "unknown"
PROPOSED = "## Proposed changes"
LEAKS = {
    "dollar": re.compile(r"\$\d[\d,]*(?:\.\d+)?"),
    "path": re.compile(r"(?:/home/|/Users/|~/|\b[A-Za-z]:\\)[^\s'\"`|),;\]]*"),
    "email": re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"),
    "handle": re.compile(r"(?<![\w.+-])@[A-Za-z0-9][\w-]*"),
}
ARCHIVE = "_archive"
"""A folder of retros already worked through, read only for the hypotheses."""
ANONYMOUS = "anonymous"
CLOUD_LINE = "Ships in cloud sessions are left out of these numbers."
_T975 = (
    12.706205, 4.302653, 3.182446, 2.776445, 2.570582, 2.446912, 2.364624, 2.306004, 2.262157, 2.228139,
    2.200985, 2.178813, 2.160369, 2.144787, 2.131450, 2.119905, 2.109816, 2.100922, 2.093024, 2.085963,
    2.079614, 2.073873, 2.068658, 2.063899, 2.059539, 2.055529, 2.051831, 2.048407, 2.045230, 2.042272,
)  # fmt: skip
_WINDOW_FOLDER = re.compile(r"\d{4}-\d{2}-\d{2}_\d{4}-\d{2}-\d{2}(?:-\d+)?")


def collate(src: Path, out: Path, hypotheses: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Pool every retro window under `src` per person into `<out>/collation.json` and `<out>/collation.md`.

    A retro is a `retro-<name>-<date>.zip` from `package`, or a folder holding `[<name>-]discovery.json` with its
    `[<name>-]facets.jsonl`; anything under a directory whose name starts with `_` is skipped. An unprefixed
    `discovery.json` beside zips that all belong to one person is read as that person's. A name is matched in the form
    `package` gives it. Each `anonymous` retro is its own person, named by its path. Every window is pooled and listed:
    sessions by id, PRs by ref, the newest window's row winning on overlap; forks fold into their parent's chat. Copies
    of one person's retro, matched by their bytes or by their dates and `generated_at`, are pooled once from the kept
    copy: approved first, then the one with facets, then the latest `approved_at`. Each other copy is reported as
    `duplicate` drift, a differing one as a differing revision. Apart from `hypotheses`, below, raises only when `src`
    holds no retro, a zip holds two retro files of one name, or a run folder names no one; every other defect is
    reported as `drift`. Free text is redacted as it is read, and `collation.md` and any `themes.md` in `out` are
    scanned for `leaks`.

    `hypotheses` are updates to `<out>/hypotheses.json`, as `retro_hypotheses.merge` takes them; `close` in one saves
    this run's verdict on it. The record changes only when some are given, under a lock from its read to its write; a
    refused update, or a record that cannot be read, then raises with the record and the collation as they were.
    Each open hypothesis is checked over the pooled windows and over those in folders of `src` named `_archive`, which
    count nowhere else; of a window with copies in both, it reads the one kept by the same order. Without updates, an
    unreadable record is reported as `drift` and nothing is checked.

    Returns `{collation_md, people: [{name, windows: [{since, until, approval, schema, shipyard_version}]}],
    hypotheses, drift, leaks, themes_recipe}`, each of `hypotheses` an entry of the record with its `check`.
    """
    if not hypotheses:
        return _collate(src, out, hypotheses)
    out.mkdir(parents=True, exist_ok=True)
    with state_lock.locked(out / retro_hypotheses.RECORD):
        return _collate(src, out, hypotheses)


def _collate(src: Path, out: Path, hypotheses: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    schema = retro._read_json(retro.SCHEMA)
    drift: list[dict[str, Any]] = []
    redactions: Counter = Counter()
    try:
        record = retro_hypotheses.load(out)
    except (ValueError, OSError) as e:
        if hypotheses:
            raise ValueError(f"{out / retro_hypotheses.RECORD} cannot be read, so nothing was saved: {e}") from None
        record = []
        drift.append(_drift(retro_hypotheses.RECORD, "schema_error", "$", f"no hypothesis was checked: {e}"))
    record = retro_hypotheses.merge(record, [_redacted_change(u, redactions) for u in hypotheses])
    by_name: dict[str, list[dict[str, Any]]] = {}
    live = _retros(src, drift)
    for copies in _copies(live, schema):
        kept = max(copies, key=_rank)
        for c in copies:
            if c is not kept:
                same = c["window"]["disc"] == kept["window"]["disc"]
                what = "superseded" if same else "differing revision superseded"
                drift.append(_drift(c["label"], "duplicate", "$", f"{what} by {kept['label']}"))
        drift += kept["found"]
        redactions.update(kept["redactions"])
        by_name.setdefault(kept["name"], []).append(kept["window"])
    assert by_name, f"no retro under {src}"
    people = [_person(name, by_name[name]) for name in sorted(by_name)]
    closing = {u["id"] for u in hypotheses if u.get("close")}
    checked: list[dict[str, Any]] = []
    with_archive: dict[str, list[dict[str, Any]]] = {}
    if any(not e["closed"] for e in record):
        with_archive = _with_archive(live, src, out, schema, drift)
        checked = _check(record, closing, _rows(with_archive.items()))
    drift = [_redact(d, redactions) for d in drift]
    estimates = {o: _estimate(people, o) for o in OUTCOMES}
    signatures = _signatures(people)
    out.mkdir(parents=True, exist_ok=True)
    if hypotheses:
        retro_hypotheses.save(out, record)
    atomic_write(out / "collation.md", _collation_md(people, estimates, signatures, drift, checked))
    leaks = _leaks(out, [p["name"] for p in people]) + _named_changes(record, {*by_name, *with_archive})
    body = {
        "people": [{k: v for k, v in p.items() if not k.startswith("_")} for p in people],
        "team_estimates": estimates,
        "signatures": signatures,
        "hypotheses": checked,
        "drift": drift,
        "redactions": dict(redactions),
        "leaks": leaks,
    }
    atomic_write(out / "collation.json", json.dumps(body, indent=1) + "\n")
    assert retro.THEMES_RECIPE.is_file(), f"{retro.THEMES_RECIPE} missing"
    keep = ("since", "until", "approval", "schema", "shipyard_version")
    return {
        "collation_md": str(out / "collation.md"),
        "people": [{"name": p["name"], "windows": [{k: w[k] for k in keep} for w in p["windows"]]} for p in people],
        "hypotheses": checked,
        "drift": drift,
        "leaks": leaks,
        "themes_recipe": str(retro.THEMES_RECIPE),
    }


def _redacted_change(update: Mapping[str, Any], redactions: Counter) -> dict[str, Any]:
    if not isinstance(update.get("change"), str):
        return dict(update)
    return {**update, "change": " ".join(_redact(update["change"], redactions).split())}


def _with_archive(
    live: list[tuple[str, str, bytes, str, bytes | None]],
    src: Path,
    out: Path,
    schema: dict[str, Any],
    drift: list[dict[str, Any]],
) -> dict[str, list[dict[str, Any]]]:
    """Per person, the windows of `live` and of `src`'s `_archive` folders, one per group of copies.

    Only an archived file that gives no window adds to `drift`.
    """
    by_name: dict[str, list[dict[str, Any]]] = {}
    live_labels = {label for _, label, *_ in live}
    for copies in _copies([*live, *_retros(src, drift, archive=True, out=out)], schema):
        if readable := [c for c in copies if c["window"]["disc"]]:
            kept = max(readable, key=_rank)
            by_name.setdefault(kept["name"], []).append(kept["window"])
        elif archived := [c for c in copies if c["label"] not in live_labels]:
            drift += max(archived, key=_rank)["found"][:1]
    return by_name


def _rows(by_name: Iterable[tuple[str, list[dict[str, Any]]]]) -> dict[str, list[retro_hypotheses.Row]]:
    """Every window's PRs and Shipyard sessions as hypothesis rows, one per PR ref or session id, the newest winning."""
    prs: dict[str, retro_hypotheses.Row] = {}
    sessions: dict[str, retro_hypotheses.Row] = {}
    windows = [(name, w) for name, ws in by_name for w in ws]
    for name, w in sorted(windows, key=lambda nw: _newness(nw[1]), reverse=True):
        person = None if name.startswith(f"{ANONYMOUS} (") else name
        read_at = _read_at(w["disc"])
        for p in _dicts(w["disc"].get("prs")):
            outcome = o if isinstance(o := p.get("outcome"), dict) else {}
            measures = m if isinstance(m := p.get("measures"), dict) else {}
            short = {k: None for c, k in UNDERCOUNTS.items() if c in _list(outcome.get("truncated"))}
            cost = {retro_hypotheses.COST: _dig(p, "tokens", "usd_estimate")}
            found = measures | outcome | short | cost
            row = retro_hypotheses.Row(
                person=person,
                at=_time(p.get("created_at")),
                read_at=read_at,
                labels=_labels(p),
                numbers={k: n if _number(n := found.get(k)) else None for k in retro_hypotheses.PR_MEASURES},
                state=str(outcome.get("state") or "").upper(),
                closed_at=_time(p.get("closed_at")),
                worked_until=_time(p.get("worked_until")),
            )
            if isinstance(p.get("ref"), str):
                prs.setdefault(p["ref"], row)
        for s in _dicts(_dig(w["disc"], "shipyard_feedback", "signals", "sessions")):
            row = retro_hypotheses.Row(
                person=person,
                at=_time(s.get("started_at")),
                read_at=read_at,
                labels=_labels(s),
                numbers={k: _signal_count(s, k) for k in retro_hypotheses.SESSION_MEASURES},
            )
            if isinstance(s.get("session"), str):
                sessions.setdefault(s["session"], row)
    return {"prs": list(prs.values()), "sessions": list(sessions.values())}


def _labels(row: dict[str, Any]) -> tuple[str, ...] | None:
    return tuple(_list(row["shipyard_versions"])) if _strings(row.get("shipyard_versions")) else None


def _check(
    record: list[dict[str, Any]], closing: set[str], rows: dict[str, list[retro_hypotheses.Row]]
) -> list[dict[str, Any]]:
    """Each open entry of `record` with its `check`; one in `closing` has this verdict saved as its `closed`."""
    checked = []
    for e in record:
        if e["closed"]:
            continue
        kind = "prs" if e["measure"] in retro_hypotheses.PR_MEASURES else "sessions"
        result = retro_hypotheses.check(e, rows[kind] if e["measure"] != retro_hypotheses.NO_MEASURE else [], record)
        if e["id"] in closing:
            saved = {k: result[k] for k in retro_hypotheses.CLOSED_KEYS if k != "on"}
            e["closed"] = {"on": datetime.now(UTC).date().isoformat(), **saved}
        checked.append({**e, **result})
    return checked


def _read_at(disc: dict[str, Any]) -> datetime | None:
    """When this window's rows were last true: its end or its `generated_at`, the earlier; None without both."""
    made, until = _time(disc.get("generated_at")), _dig(disc, "window", "until")
    try:
        day = date.fromisoformat(until)
        end = retro._window(day, day, _dig(disc, "window", "tz") or "UTC")[1]
    except (TypeError, ValueError, KeyError, OSError, OverflowError):
        return None
    return min(made, end) if made else None


def _time(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(value)
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _copies(
    retros: list[tuple[str, str, bytes, str, bytes | None]], schema: dict[str, Any]
) -> list[list[dict[str, Any]]]:
    """Each of `_retros`'s finds read as a window, grouped into the copies of one person's window."""
    groups: list[tuple[set[tuple[str, bytes | str]], list[dict[str, Any]]]] = []
    for name, label, raw, facets_label, facets_raw in retros:
        found: list[dict[str, Any]] = []
        counts: Counter = Counter()
        window = _window(label, raw, facets_label, facets_raw, schema, found, counts)
        d = window["disc"]
        keys: set[tuple[str, bytes | str]] = {(name, raw)}
        if isinstance(made := d.get("generated_at"), str) and made:
            keys.add((name, repr((_dig(d, "window", "since"), _dig(d, "window", "until"), made))))
        copy = {"name": name, "label": label, "window": window, "found": found, "redactions": counts}
        hit = [i for i, (k, _) in enumerate(groups) if k & keys]
        if not hit:
            groups.append((keys, [copy]))
            continue
        into_keys, into = groups[hit[0]]
        for i in reversed(hit[1:]):
            more_keys, more = groups.pop(i)
            into_keys |= more_keys
            into += more
        into_keys |= keys
        into.append(copy)
    return [copies for _, copies in groups]


def _rank(copy: dict[str, Any]) -> tuple[bool, bool, str, str]:
    d = copy["window"]["disc"]
    at = _dig(d, "approval", "approved_at")
    approved = _dig(d, "approval", "status") == "approved"
    return approved, copy["window"]["facets"] is not None, at if isinstance(at, str) else "", copy["label"]


def _retros(
    src: Path, drift: list[dict[str, Any]], archive: bool = False, out: Path | None = None
) -> list[tuple[str, str, bytes, str, bytes | None]]:
    """`(person, discovery label, discovery bytes, facets label, facets bytes or None)` per retro under `src`.

    An unreadable zip, or a path that is not a readable file, is reported in `drift` and skipped. A zip with two retro
    files of one name, or a run folder that names no one, raises. With `archive` it reads only what is under a folder
    named `_archive` and no other `_*` folder, nor `out`, and reports those two in `drift` too.
    """
    found = []

    def kept(path: Path) -> bool:
        folders = [part for part in path.relative_to(src).parent.parts if part.startswith("_")]
        if not archive:
            return not folders
        inside_out = out is not None and out.resolve() != src.resolve() and path.resolve().is_relative_to(out.resolve())
        return bool(folders) and set(folders) == {ARCHIVE} and not inside_out

    def refused(label: str, why: str) -> None:
        assert archive, f"{src / label} {why}"
        drift.append(_drift(label, "schema_error", "$", why))

    def appledouble(name: str) -> bool:
        return "__MACOSX" in Path(name).parts or Path(name).name.startswith("._")

    def named(name: str, source: Path) -> str:
        name = retro.slug(name) or name
        return f"{ANONYMOUS} ({source.relative_to(src)})" if name == ANONYMOUS else name

    packaged: dict[Path, set[str]] = {}
    for z in sorted(z for z in src.rglob("*.zip") if not z.is_dir() and kept(z)):
        label = str(z.relative_to(src))
        if not z.is_file():
            drift.append(_drift(label, "schema_error", "$", "not a readable file"))
            continue
        here = []
        try:
            with zipfile.ZipFile(z) as zf:
                files = [n for n in zf.namelist() if not appledouble(n) and not n.endswith("/")]
                retro_files = [n for n in files if Path(n).name.endswith(("discovery.json", "facets.jsonl"))]
                names = Counter(Path(n).name for n in retro_files)
                base, count = names.most_common(1)[0] if names else ("", 0)
                if count > 1:
                    refused(label, f"holds two files named {base}: send one zip per person")
                    continue
                for member in files:
                    base = Path(member).name
                    if base.endswith("discovery.json"):
                        prefix = base[: -len("discovery.json")]
                        owner = named(
                            prefix.strip("-")
                            or (z.stem if z.parent == src or (archive and z.parent.name == ARCHIVE) else z.parent.name),
                            z,
                        )
                        facets = str(Path(member).with_name(f"{prefix}facets.jsonl").as_posix())
                        here.append(
                            (
                                owner,
                                f"{label}:{member}",
                                zf.read(member),
                                f"{label}:{facets}",
                                zf.read(facets) if facets in files else None,
                            )
                        )
        except UNREADABLE_ZIP as e:
            drift.append(_drift(label, "schema_error", "$", f"not a readable zip: {e}"))
            continue
        found += here
        packaged.setdefault(z.parent, set()).update(owner for owner, *_ in here)
    for d in sorted(d for d in src.rglob("*discovery.json") if not d.is_dir() and kept(d) and not appledouble(d.name)):
        if not d.is_file():
            drift.append(_drift(str(d.relative_to(src)), "schema_error", "$", "not a readable file"))
            continue
        prefix = d.name[: -len("discovery.json")]
        owners = packaged.get(d.parent, set())
        if not prefix and len(owners) == 1:
            owner = next(iter(owners))
        elif not prefix and (_WINDOW_FOLDER.fullmatch(d.parent.name) or (archive and d.parent.name == ARCHIVE)):
            label = str(d.relative_to(src))
            refused(label, "names no person: package the run, or rename its folder to the person's name")
            continue
        else:
            owner = named(prefix.strip("-") or d.parent.name, d.parent)
        facets = d.with_name(f"{prefix}facets.jsonl")
        found.append(
            (
                owner,
                str(d.relative_to(src)),
                d.read_bytes(),
                str(facets.relative_to(src)),
                facets.read_bytes() if facets.is_file() else None,
            )
        )
    return found


def _window(
    label: str,
    raw: bytes,
    facets_label: str,
    facets_raw: bytes | None,
    schema: dict[str, Any],
    drift: list[dict[str, Any]],
    redactions: Counter,
) -> dict[str, Any]:
    """One window: its discovery document and facets, redacted, with every defect appended to `drift`."""
    try:
        disc = json.loads(raw)
    except (json.JSONDecodeError, UnicodeDecodeError) as e:
        drift.append(_drift(label, "schema_error", "$", f"not JSON: {e}"))
        disc = {}
    if not isinstance(disc, dict):
        drift.append(_drift(label, "schema_error", "$", "not a JSON object"))
        disc = {}
    errors = sorted(retro._STRICT_VALIDATOR(schema).iter_errors(disc), key=lambda e: e.json_path)
    drift += [_drift(label, "schema_error", e.json_path, e.message) for e in errors]
    drift += [_drift(label, "undeclared", p, "not in the discovery schema") for p in _undeclared(disc, schema, schema)]
    disc = _redact(disc, redactions)
    drift += [_drift(label, "absent", f"$.{k}", "collate reads it") for k in READ_KEYS if _missing(disc, k)]
    level = _dig(disc, "sessions", "shipyard", "level")
    if level in ("light", "regular") and not isinstance(disc.get("shipyard_feedback"), dict):
        drift.append(_drift(label, "absent", "$.shipyard_feedback", "collate reads it"))
    if disc.get("schema") != V3:
        drift += [_drift(label, "caveat", "$.schema", c) for c in V2_CAVEATS]
    version = v if isinstance(v := disc.get("shipyard_version"), str) and v else None
    if version is None:
        drift.append(_drift(label, "caveat", "$.shipyard_version", "findings untagged"))
    facets = None
    if facets_raw is not None:
        facets = []
        seen: set[str] = set()
        for n, line in enumerate(facets_raw.decode("utf-8", errors="replace").splitlines(), 1):
            if not line.strip():
                continue
            try:
                f = retro.shared_facet(json.loads(line))
            except (json.JSONDecodeError, KeyError, TypeError, AttributeError) as e:
                drift.append(_drift(facets_label, "schema_error", f"L{n}", f"unreadable facet: {e!r}"))
                continue
            if not isinstance(f.get("session_id"), str):
                drift.append(_drift(facets_label, "absent", f"L{n}.session_id", "collate reads it"))
                continue
            approach = f.get("approach")
            if not (approach is None or isinstance(approach, str) or _strings(approach)):
                drift.append(_drift(facets_label, "schema_error", f"L{n}.approach", "not a string or strings"))
            if f["session_id"] in seen:
                drift.append(_drift(facets_label, "duplicate", f"L{n}", "session already read; first kept"))
                continue
            seen.add(f["session_id"])
            facets.append(f)
        count = _dig(disc, "sessions", "count")
        if isinstance(count, int) and len(facets) < count:
            drift.append(_drift(facets_label, "caveat", "$", f"facets cover {len(facets)}/{count} sessions"))
    facets = None if facets is None else [_redact(f, redactions) for f in facets]
    return {"file": label, "disc": disc, "facets": facets, "version": version}


def _person(name: str, windows: list[dict[str, Any]]) -> dict[str, Any]:
    """Pool one person's windows, newest first, into their collation column."""
    windows = sorted(windows, key=_newness, reverse=True)
    facets: dict[str, dict[str, Any]] = {}
    origin: dict[str, dict[str, Any]] = {}
    for w in windows:
        for f in w["facets"] or []:
            if f["session_id"] not in facets:
                facets[f["session_id"]], origin[f["session_id"]] = f, w
    forks: dict[str, str] = {}
    for w in reversed(windows):
        found = _dig(w["disc"], "sessions", "forks")
        forks.update({k: v for k, v in found.items() if isinstance(v, str)} if isinstance(found, dict) else {})
    routes = {id(w): _routes(w["disc"]) for w in windows}
    chats = _chats(facets, forks, {s: routes[id(w)] for s, w in origin.items()})
    prs: dict[str, dict[str, Any]] = {}
    for w in windows:
        for p in _dicts(w["disc"].get("prs")):
            if isinstance(p.get("ref"), str):
                prs.setdefault(p["ref"], p)
    rework = {
        r
        for w in windows
        for r in _list(_dig(w["disc"], "analysis", "goals", "T1", "prs_reworked_after_review"))
        if isinstance(r, str)
    }
    measured = {
        p["ref"]
        for w in windows
        if isinstance(_dig(w["disc"], "analysis", "goals", "T1", "prs_reworked_after_review"), list)
        for p in _dicts(w["disc"].get("prs"))
        if isinstance(p.get("ref"), str)
    }
    reworked = {r: True if r in rework else False if r in measured else None for r in prs}
    merged = [p for p in prs.values() if str(_dig(p, "outcome", "state") or "").upper() == "MERGED"]
    signals: dict[str, dict[str, Any]] = {}
    for w in windows:
        for s in _dicts(_dig(w["disc"], "shipyard_feedback", "signals", "sessions")):
            if isinstance(s.get("session"), str):
                signals.setdefault(s["session"], s)
    counts = [(w, _dig(w["disc"], "sessions", "count")) for w in windows]
    without_facets: int | str = ABSENT
    if all(isinstance(n, int) for _, n in counts):
        uncovered = [(w, max(n - len({f["session_id"] for f in w["facets"] or []}), 0)) for w, n in counts]
        without_facets = sum(n for _, n in uncovered)
        bare = [w for w, n in uncovered if n]
        if any(_overlap(a, b) for a in bare for b in windows if b is not a):
            without_facets = f"{without_facets} (overlapping windows, upper bound)"
    return {
        "name": name,
        "windows": [_window_row(w) for w in windows],
        "sessions": {"with_facets": len(facets), "without_facets": without_facets, "chats": len(chats)},
        **_chat_measures(chats),
        "aggregates": {
            "basis": WEIGHTED,
            "cost_share": _weighted(windows, ("analysis", "goals", "T3", "by_class_share")),
            "subagent_share": _weighted(windows, ("analysis", "goals", "T3", "subagent_share")),
            "median_peak_context": _weighted(windows, ("analysis", "goals", "T3", "median_peak_context")),
        },
        "outcomes": _outcomes(merged, reworked, any("prs" in w["disc"] for w in windows)),
        "shipyard_signals": _signal_rates(list(signals.values())),
        "answer_sources": _by_source(s for w in windows for _, s in _answers(w["disc"])),
        "unknown": sorted({u for w in windows for u in _still_unknown(w["disc"])}),
        **_interview(windows),
        "own_skills": _own_skills(windows),
        "shipyard_findings": _findings(windows),
        "_chats": chats,
        "_merged": [(s[0] if (s := _size(p)) else None, p.get("outcome") or {}, reworked[p["ref"]]) for p in merged],
    }


def _window_row(w: dict[str, Any]) -> dict[str, Any]:
    d = w["disc"]
    return {
        "file": w["file"],
        "since": _dig(d, "window", "since"),
        "until": _dig(d, "window", "until"),
        "generated_at": d.get("generated_at"),
        "approval": a if isinstance(a := _dig(d, "approval", "status"), str) and a else ABSENT,
        "schema": d.get("schema"),
        "shipyard_version": w["version"],
        "sessions": _dig(d, "sessions", "count"),
        "facets": w["facets"] is not None,
        "shipyard_level": _dig(d, "sessions", "shipyard", "level"),
    }


def _routes(disc: dict[str, Any]) -> dict[str, list[str]] | str:
    """A window's Shipyard skills per `session_id[:8]`, or the route every one of its sessions takes."""
    if _dig(disc, "sessions", "shipyard", "level") == "none":
        return NO_SHIPYARD
    sessions = _dig(disc, "shipyard_feedback", "signals", "sessions")
    if not isinstance(sessions, list):
        return UNKNOWN
    return {
        s["session"]: [k for k in _list(s.get("skills")) if isinstance(k, str)]
        for s in _dicts(sessions)
        if isinstance(s.get("session"), str)
    }


def _chats(
    facets: dict[str, dict[str, Any]], forks: dict[str, str], routes: dict[str, dict[str, list[str]] | str]
) -> list[dict[str, Any]]:
    """One chat per root session: a fork folds into its root's chat, led by the root's facet or the earliest one."""

    def root(sid: str) -> str:
        seen = {sid}
        while (parent := forks.get(sid)) is not None and parent not in seen:
            sid = parent
            seen.add(sid)
        return sid

    def started(sid: str) -> tuple[bool, str]:
        start = facets[sid].get("start")
        return not isinstance(start, str), str(start)

    members: dict[str, list[str]] = {}
    for sid in facets:
        members.setdefault(root(sid), []).append(sid)
    chats = []
    for head, sids in members.items():
        f = facets[head] if head in facets else facets[min(sids, key=started)]
        turns: Counter = Counter()
        friction: Counter = Counter()
        outputs: dict[str, None] = {}
        skills: set[str] = set()
        statuses = set()
        for s in sids:
            turns.update(_counts(facets[s].get("human_turns")))
            friction.update(_counts(facets[s].get("friction")))
            outputs.update(dict.fromkeys(x for x in _list(facets[s].get("outputs")) if isinstance(x, str)))
            r = routes[s]
            if isinstance(r, str):
                statuses.add(r)
            elif s[:8] in r:
                skills.update(r[s[:8]])
            else:
                statuses.add(NO_SHIPYARD)
        route = _route(skills) if skills else UNKNOWN if UNKNOWN in statuses else NO_SHIPYARD
        approach = f.get("approach")
        chats.append(
            {
                "id": head,
                "sessions": sids,
                "work_type": f.get("work_type"),
                "approach": [approach]
                if isinstance(approach, str)
                else [a for a in _list(approach) if isinstance(a, str) and a],
                "outcome": f.get("outcome"),
                "planning_layer": f.get("planning_layer"),
                "outputs": list(outputs),
                "human_turns": dict(turns),
                "friction": dict(friction),
                "route": route,
            }
        )
    return chats


def _route(skills: Iterable[str]) -> str:
    found = set(skills)
    return next((name for name, members in ROUTES if found & members), "other sy")


def _ending(chat: dict[str, Any]) -> str:
    return next((e for e in ENDINGS if e in chat["outputs"]), "other")


def _chat_measures(chats: list[dict[str, Any]]) -> dict[str, Any]:
    keys = ("friction_per_chat", "human_turn_share", "outputs", "work_types", "approaches", "planning_layers")
    if not chats:
        return {k: ABSENT for k in (*keys, "achieved_share")}
    friction: Counter = Counter()
    turns: Counter = Counter()
    outputs: Counter = Counter()
    approaches: Counter = Counter()
    for c in chats:
        friction.update(c["friction"])
        turns.update(c["human_turns"])
        outputs.update(c["outputs"])
        approaches.update(dict.fromkeys(c["approach"], 1))
    rated = [c["outcome"] for c in chats if isinstance(c["outcome"], str) and c["outcome"] != "unclear"]
    achieved = sum(o in ("fully_achieved", "mostly_achieved") for o in rated)
    return {
        "friction_per_chat": {k: round(v / len(chats), 2) for k, v in friction.most_common()},
        "human_turn_share": _shares(turns),
        "outputs": dict(outputs.most_common()),
        "work_types": dict(Counter(c["work_type"] for c in chats if isinstance(c["work_type"], str)).most_common()),
        "approaches": dict(approaches.most_common()),
        "planning_layers": dict(
            Counter(c["planning_layer"] for c in chats if isinstance(c["planning_layer"], str)).most_common()
        ),
        "achieved_share": round(achieved / len(rated), 2) if rated else None,
    }


def _weighted(windows: list[dict[str, Any]], path: tuple[str, ...]) -> Any:
    """The windows' values at `path`, a number or a `{key: number}`, averaged by each window's session count."""
    carried = [
        (n, v)
        for w in windows
        if isinstance(n := _dig(w["disc"], "sessions", "count"), int)
        and n > 0
        and (_number(v := _dig(w["disc"], *path)) or isinstance(v, dict))
    ]
    whole = sum(n for n, _ in carried)
    if not whole:
        return ABSENT
    if all(_number(v) for _, v in carried):
        return round(sum(n * v for n, v in carried) / whole, 3)
    dicts = [(n, v) for n, v in carried if isinstance(v, dict)]
    whole = sum(n for n, _ in dicts)
    keys = dict.fromkeys(k for _, v in dicts for k in v)
    return {k: round(sum(n * v[k] for n, v in dicts if _number(v.get(k))) / whole, 3) for k in keys}


def _outcomes(merged: list[dict[str, Any]], reworked: dict[str, bool | None], carried: bool) -> dict[str, Any]:
    keys = ("merged_prs", "size_basis", "median_size", "median_review_rounds", "median_hours_to_merge")
    keys += ("median_ci_failed_commits", "rework_share", "planned_share")
    if not carried:
        return dict.fromkeys(keys, ABSENT)
    sizes = [s for p in merged if (s := _size(p))]
    bases = {b for _, b in sizes}
    known = [rw for p in merged if (rw := reworked[p["ref"]]) is not None]
    planned = [p for p in merged if "planned_by" in p and p.get("sessions")]

    def med(key: str) -> float | None:
        return _median([v for p in merged if _number(v := _dig(p, "outcome", key))])

    return {
        "merged_prs": len(merged),
        "size_basis": None if not bases else bases.pop() if len(bases) == 1 else "mixed",
        "median_size": _median([s for s, _ in sizes]),
        "median_review_rounds": med("review_rounds"),
        "median_hours_to_merge": med("hours_to_merge"),
        "median_ci_failed_commits": med("ci_failed_commits"),
        "rework_share": round(sum(known) / len(known), 2) if known else ABSENT,
        "planned_share": round(sum(bool(p["planned_by"]) for p in planned) / len(planned), 2) if planned else None,
    }


def _size(p: dict[str, Any]) -> tuple[int, str] | None:
    size = p.get("size")
    size = size if isinstance(size, dict) else {}
    if isinstance(size.get("code_lines"), int):
        return size["code_lines"], "code_lines"
    parts = [v for k in ("additions", "deletions") if isinstance(v := size.get(k), int)]
    return (sum(parts), "additions+deletions") if parts else None


def _estimate(people: list[dict[str, Any]], outcome: str) -> dict[str, Any]:
    """Size against `outcome`: Spearman rho per person, pooled by DerSimonian-Laird with a Hartung-Knapp interval."""
    per: dict[str, dict[str, Any]] = {}
    used: dict[str, tuple[float, int]] = {}
    for p in people:
        pairs = [
            (x, float(rw) if outcome == "reworked" else o.get(outcome))
            for x, o, rw in p["_merged"]
            if x is not None and (rw is not None if outcome == "reworked" else _number(o.get(outcome)))
        ]
        xs, ys = [float(x) for x, _ in pairs], [float(y) for _, y in pairs]
        if len(pairs) < MIN_PAIRS:
            per[p["name"]] = {"n": len(pairs), "note": TOO_FEW}
        elif len(set(xs)) < 2 or len(set(ys)) < 2:
            per[p["name"]] = {"n": len(pairs), "note": NO_VARIATION}
        else:
            used[p["name"]] = (_spearman(xs, ys), len(pairs))
            per[p["name"]] = {"n": len(pairs), "rho": round(used[p["name"]][0], 3)}
    return {
        "people": per,
        "estimate": _hk(list(used.values())),
        "leave_one_out": {k: _hk([v for q, v in used.items() if q != k]) for k in used},
    }


def _spearman(xs: list[float], ys: list[float]) -> float:
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    return cov / math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))


def _ranks(vals: list[float]) -> list[float]:
    """Ranks from 1, ties sharing their average rank."""
    order = sorted(range(len(vals)), key=vals.__getitem__)
    ranks = [0.0] * len(vals)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and vals[order[j + 1]] == vals[order[i]]:
            j += 1
        for k in order[i : j + 1]:
            ranks[k] = (i + j) / 2 + 1
        i = j + 1
    return ranks


def _hk(per: list[tuple[float, int]]) -> dict[str, Any]:
    """Pool `(rho, n)` per person on Fisher z: DerSimonian-Laird tau², Hartung-Knapp SE, t with k-1 df."""
    k = len(per)
    if k < 3:
        return {"k": k, "note": FEW_PEOPLE}
    z = [math.atanh(max(-0.999, min(0.999, r))) for r, _ in per]
    w = [n - 3.0 for _, n in per]
    zw = sum(a * b for a, b in zip(w, z, strict=True)) / sum(w)
    q = sum(a * (b - zw) ** 2 for a, b in zip(w, z, strict=True))
    tau2 = max(0.0, (q - (k - 1)) / (sum(w) - sum(a * a for a in w) / sum(w)))
    wr = [1 / (1 / a + tau2) for a in w]
    zr = sum(a * b for a, b in zip(wr, z, strict=True)) / sum(wr)
    se = math.sqrt(sum(a * (b - zr) ** 2 for a, b in zip(wr, z, strict=True)) / ((k - 1) * sum(wr)))
    crit = _T975[k - 2] if k - 1 <= len(_T975) else 1.96
    return {
        "k": k,
        "rho": round(math.tanh(zr), 3),
        "lo": round(math.tanh(zr - crit * se), 3),
        "hi": round(math.tanh(zr + crit * se), 3),
    }


def _signatures(people: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Route-to-ending and friction class per chat, and Shipyard (skill, class) per finding: n/N per person."""
    tallies: dict[str, dict[str, tuple[Counter, int]]] = {"route_ending": {}, "friction": {}, "findings": {}}
    for p in people:
        chats = p["_chats"]
        tallies["route_ending"][p["name"]] = (Counter(f"{c['route']} -> {_ending(c)}" for c in chats), len(chats))
        friction = Counter(k for c in chats for k, v in c["friction"].items() if v > 0)
        tallies["friction"][p["name"]] = (friction, len(chats))
        found = p["shipyard_findings"]
        tallies["findings"][p["name"]] = (Counter(f"{f['skill']} / {f['class']}" for f in found), len(found))
    result: dict[str, list[dict[str, Any]]] = {}
    for kind, by_person in tallies.items():
        rows: list[dict[str, Any]] = []
        for key in sorted({k for c, _ in by_person.values() for k in c}):
            cells = {name: {"n": c[key], "N": total} for name, (c, total) in by_person.items()}
            heads = sum(x["n"] >= 1 for x in cells.values())
            rows.append({"signature": key, "people": cells, "head_count": heads, "three_or_more": heads >= 3})
        result[kind] = sorted(rows, key=lambda r: (-r["head_count"], r["signature"]))
    return result


def _signal_rates(entries: list[dict[str, Any]]) -> dict[str, Any] | str:
    """Per-session rates and context medians over the pooled Shipyard signal entries."""
    if not entries:
        return ABSENT

    def rate(key: str) -> float | str:
        carried = [n for s in entries if (n := _signal_count(s, key)) is not None]
        return round(sum(carried) / len(carried), 2) if carried else ABSENT

    return {
        "sessions": len(entries),
        "median_first_context": _median([v for s in entries if _number(v := s.get("first_context"))]),
        "median_peak_context": _median([v for s in entries if _number(v := s.get("peak_context"))]),
        **{f"{k}_per_session": rate(k) for k in SIGNAL_COUNTS},
    }


def _signal_count(s: dict[str, Any], key: str) -> float | None:
    """One session signal's number, its clears and its errors by tool summed; None when it was not recorded."""
    if key == "clears_with_agents_in_flight":
        clears = s.get("clears")
        return sum(1 for c in _dicts(clears) if c.get("agents_in_flight")) if isinstance(clears, list) else None
    if key == "tool_errors":
        errors = s.get("tool_errors")
        return sum(_counts(errors).values()) if isinstance(errors, dict) else None
    return v if _number(v := s.get(key)) else None


def _interview(windows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    """Each window's interview items, concatenated newest first, each tagged with its window."""
    items: dict[str, list[dict[str, Any]]] = {
        k: [] for k in ("vision_closeness", "patterns", "not_applicable", "pain_points", "control")
    }
    items |= {"tried": [], "skipped": [], "suggestions": []}
    for w in windows:
        d = w["disc"]
        tag = {"window": f"{_dig(d, 'window', 'since')}..{_dig(d, 'window', 'until')}"}
        if isinstance(d.get("vision_closeness"), dict):
            items["vision_closeness"].append({**d["vision_closeness"], **tag})
        na = d.get("not_applicable") if isinstance(d.get("not_applicable"), dict) else {}
        items["not_applicable"] += [{"goal": g, **x, **tag} for g, x in na.items() if isinstance(x, dict)]
        for key in ("patterns", "pain_points", "control", "suggestions"):
            items[key] += [{**x, **tag} for x in _dicts(d.get(key))]
        for key in ("tried", "skipped"):
            items[key] += [{**x, **tag} for x in _dicts(_dig(d, "shipyard_usage", key))]
    return items


def _own_skills(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Own skill records merged by name, the newest window's text kept and runs summed."""
    merged: dict[str, dict[str, Any]] = {}
    for w in windows:
        for x in _dicts(w["disc"].get("own_skills")):
            if not isinstance(x.get("name"), str):
                continue
            runs = x["runs"] if _number(x.get("runs")) else ABSENT
            if x["name"] in merged:
                had = merged[x["name"]]["runs"]
                merged[x["name"]]["runs"] = ABSENT if ABSENT in (had, runs) else had + runs
            else:
                merged[x["name"]] = {**x, "runs": runs}
    return list(merged.values())


def _findings(windows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [
        {
            **{k: str(f.get(k) or UNKNOWN) for k in ("skill", "class")},
            **{k: f.get(k) for k in ("what", "fix")},
            "version": w["version"] or "unrecorded",
        }
        for w in windows
        for f in _dicts(_dig(w["disc"], "shipyard_feedback", "findings"))
    ]


def _collation_md(
    people: list[dict[str, Any]],
    estimates: dict[str, dict[str, Any]],
    signatures: dict[str, list[dict[str, Any]]],
    drift: list[dict[str, Any]],
    checked: list[dict[str, Any]],
) -> str:
    names = [p["name"] + _status(p) for p in people]
    head = "| | " + " | ".join(names) + " |\n|---|" + "---|" * len(names)
    lines = [f"# Retro collation: {len(people)} people", "", "## Who and windows", ""]
    for p in people:
        lines += [
            f"- {p['name']}: {_have(w['since'])} to {_have(w['until'])}, {w['approval']}, {_have(w['schema'])},"
            f" Shipyard {w['shipyard_version'] or 'unrecorded'}, {_have(w['sessions'])} sessions,"
            f" facets {'yes' if w['facets'] else 'no'}, level {_have(w['shipyard_level'])} ({w['file']})"
            for w in p["windows"]
        ]
    lines += ["", "## Drift", ""]
    lines += [f"- {d['file']} {d['kind']} {d['path']}: {d['detail']}" for d in drift] or ["- none"]
    lines += _hypotheses_md(checked)

    def row(label: str, fn: Any) -> str:
        return f"| {label} | " + " | ".join(retro._cell(_fmt(fn(p))) for p in people) + " |"

    def matrix(title: str, fn: Any) -> None:
        keys = sorted({k for p in people if isinstance(fn(p), dict) for k in fn(p)})
        lines.extend(["", f"## {title}", "", head])
        lines.extend(row(k, lambda p, k=k: fn(p).get(k, 0) if isinstance(fn(p), dict) else fn(p)) for k in keys)
        if not keys:
            lines.append(row("any", lambda p: "none" if isinstance(fn(p), dict) else fn(p)))

    lines += ["", "## Outcomes over merged PRs", "", head]
    lines += [row(k.replace("_", " "), lambda p, k=k: p["outcomes"][k]) for k in next(iter(people))["outcomes"]]
    lines += ["", "## Team estimates: PR size against each outcome"]
    for outcome, e in estimates.items():
        lines += ["", f"### size -> {outcome}", "", f"- team: {_estimate_text(e['estimate'])}", "", head]
        lines.append(row("rho (n)", lambda p, e=e: _person_rho(e["people"][p["name"]])))
        lines.append(
            row(
                "team without this person",
                lambda p, e=e: (
                    _estimate_text(e["leave_one_out"][p["name"]])
                    if p["name"] in e["leave_one_out"]
                    else "not in the estimate"
                ),
            )
        )
    lines += ["", "## Signatures"]
    titles = {
        "route_ending": "Route -> ending, per chat",
        "friction": "Friction class, per chat",
        "findings": "Shipyard skill / class, per finding",
    }
    for kind, rows in signatures.items():
        lines += ["", f"### {titles[kind]}", "", "| signature | " + " | ".join(names) + " | people | 3 or more |"]
        lines.append("|---" * (len(names) + 3) + "|")
        for r in rows:
            cells = " | ".join(f"{r['people'][p['name']]['n']}/{r['people'][p['name']]['N']}" for p in people)
            lines.append(f"| {r['signature']} | {cells} | {r['head_count']} | {'yes' if r['three_or_more'] else ''} |")
    lines += ["", "## Per chat", "", head]
    for label, fn in (
        ("sessions with facets", lambda p: p["sessions"]["with_facets"]),
        ("sessions without facets", lambda p: p["sessions"]["without_facets"]),
        ("chats", lambda p: p["sessions"]["chats"]),
        ("achieved", lambda p: p["achieved_share"]),
        ("vision", lambda p: ", ".join(f"{x.get('rating')} ({x['window']})" for x in p["vision_closeness"])),
        ("answers by source", lambda p: p["answer_sources"]),
        ("still unknown", lambda p: ", ".join(p["unknown"])),
    ):
        lines.append(row(label, fn))
    matrix("Human turns, share by class", lambda p: p["human_turn_share"])
    matrix("Friction per chat", lambda p: p["friction_per_chat"])
    matrix("Outputs", lambda p: p["outputs"])
    matrix("Work types", lambda p: p["work_types"])
    matrix("Approaches", lambda p: p["approaches"])
    matrix("Planning layers", lambda p: p["planning_layers"])
    lines += ["", f"## Aggregates, {WEIGHTED}", "", head]
    lines.append(row("subagent share", lambda p: p["aggregates"]["subagent_share"]))
    lines.append(row("median peak context", lambda p: p["aggregates"]["median_peak_context"]))
    matrix(f"Cost share by token class, {WEIGHTED}", lambda p: p["aggregates"]["cost_share"])
    lines += _interview_md(people)
    if any(p["own_skills"] for p in people):
        lines += _own_skills_md(people)
    if any(p["shipyard_findings"] for p in people) or any(isinstance(p["shipyard_signals"], dict) for p in people):
        lines += _feedback_md(people, head)
    return "\n".join(lines) + "\n"


def _hypotheses_md(checked: list[dict[str, Any]]) -> list[str]:
    """Each checked hypothesis: its verdict first, then the change, what the verdict rests on and what was left out."""
    lines = ["", "## Hypotheses", ""]
    if not checked:
        return [*lines, "- none"]
    for h in checked:
        shipped = h["shipped_version"] or h["shipped_on"] or "not yet"
        sides = ", ".join(
            f"{k} {h[k]['n']}" + (f" (median {h[k]['median']})" if h[k]["median"] is not None else "")
            for k in ("before", "after")
        )
        lines += [
            f"- {h['verdict']}{' (closed)' * bool(h['closed'])}: {h['id']} [{h['goal']}], {h['change']}",
            f"  - {h['measure']} should go {h['direction']}; shipped: {shipped}. {h['why']}.",
            f"  - rows: {sides}, {h['people']} people"
            + (f", 90% range {h['range'][0]} to {h['range'][1]}" if h["range"] else ""),
            f"  - left out: {_flat_value(h['left_out']) or 'none'}",
        ]
        if h["shared_with"]:
            lines.append(f"  - shipped near {', '.join(h['shared_with'])} with the same measure")
    if any(h["measure"] == retro_hypotheses.HOURS for h in checked):
        limit = round(retro_hypotheses.FOLLOW_UP.total_seconds() / 3600)
        lines += ["", f"{limit} hours to merge stands for every PR that took longer or is still open."]
    return [*lines, "", CLOUD_LINE]


def _interview_md(people: list[dict[str, Any]]) -> list[str]:
    lines = ["", "## Vision closeness, own words first", ""]
    closeness = [(p, v) for p in people for v in p["vision_closeness"]]
    lines += [
        f"- {p['name']} [{v['window']}] ({v.get('rating')}): {retro._quote(v.get('why'), v.get('source'))}"
        for p, v in sorted(closeness, key=lambda pv: not retro._own_words(pv[1].get("source")))
    ]
    items = [x for p in people for x in [*p["patterns"], *p["not_applicable"]]]
    goals = sorted({g for x in items if isinstance(g := x.get("goal"), str)})
    for g in goals:
        found = sorted(
            ((p, x) for p in people for x in p["patterns"] if x.get("goal") == g),
            key=lambda px: not retro._own_words(px[1].get("source")),
        )
        sources = _by_source(x.get("source") for _, x in found if x.get("why") not in (None, "", "unknown"))
        lines += ["", f"## {g} patterns (whys by source: {_flat_value(sources) or 'none'})", ""]
        for p, x in found:
            evidence = ", ".join(str(e) for e in _list(x.get("evidence")))
            why = retro._quote(x.get("why"), x.get("source"))
            lines.append(f"- {p['name']} [{x['window']}] {x.get('id')}: {x.get('pattern')} Why: {why} [{evidence}]")
        na = [(p["name"], x) for p in people for x in p["not_applicable"] if x["goal"] == g]
        if na:
            lines.append(f"- does not apply for {len({n for n, _ in na})} of {len(people)}:")
            lines += [
                f"  - {name} [{x['window']}]: {retro._quote(x.get('why'), x.get('source'))}"
                + (f" (planned path: {x['planned_path']})" if x.get("planned_path") else "")
                for name, x in na
            ]
    lines += ["", "## Pain points, control, Shipyard use, suggestions", ""]
    for p in people:
        n = p["name"]
        lines += [f"- {n} [{x['window']}] pain: {x.get('what')}" for x in p["pain_points"]]
        lines += [f"- {n} [{x['window']}] control/{x.get('stage')}: {x.get('wants')}" for x in p["control"]]
        for k in ("tried", "skipped"):
            lines += [f"- {n} [{x['window']}] {k}/{x.get('skill')}: {x.get('why')}" for x in p[k]]
        lines += [
            f"- {n} [{x['window']}] try ({x.get('targets') or 'untargeted'}): {x.get('try')}. Why: {x.get('why')}"
            for x in p["suggestions"]
        ]
    return lines


def _own_skills_md(people: list[dict[str, Any]]) -> list[str]:
    """Own skills grouped by closest Shipyard path; a skill sharing its name with an earlier person's counts once."""
    groups: dict[str, list[tuple[str, dict[str, Any]]]] = {}
    for p in people:
        for x in p["own_skills"]:
            groups.setdefault(c if isinstance(c := x.get("closest"), str) and c else "unknown", []).append(
                (p["name"], x)
            )
    lines = ["", "## Own skills, by closest Shipyard path", ""]
    for closest, items in sorted(groups.items(), key=lambda g: (-len({n for n, _ in g[1]}), g[0])):
        seen: set[str] = set()
        independent = 0
        for name in dict.fromkeys(n for n, _ in items):
            mine = {x["name"].lower() for n, x in items if n == name}
            independent += not mine <= seen
            seen |= mine
        people_n = len({n for n, _ in items})
        lines += ["", f"### {closest}: {people_n} people, {independent} independent{' (shared)' * (independent >= 2)}"]
        for name, x in items:
            twins = sorted({n for n, y in items if n != name and y["name"].lower() == x["name"].lower()})
            lines.append(
                f"- {name} {x['name']} ({x.get('kind')}, {x['runs']} runs): {x.get('purpose')} Ends: {x.get('ending')}."
                f" Asks: {x.get('approval_points')}. Writes: {x.get('writes')}. Records: {x.get('records')}."
                + (f" Possibly one origin with: {', '.join(twins)}." if twins else "")
            )
    return lines


def _feedback_md(people: list[dict[str, Any]], head: str) -> list[str]:
    """Findings per (skill, class) and version across people, then each person's pooled signals and the fixes."""
    counts = {p["name"]: Counter((f["skill"], f["class"]) for f in p["shipyard_findings"]) for p in people}
    versions: dict[tuple[str, str], set[str]] = {}
    for p in people:
        for f in p["shipyard_findings"]:
            versions.setdefault((f["skill"], f["class"]), set()).add(f["version"])
    keys = sorted({k for c in counts.values() for k in c}, key=lambda k: (-sum(c[k] > 0 for c in counts.values()), k))
    names = [p["name"] for p in people]
    lines = ["", "## Shipyard feedback", "", "| skill / class | " + " | ".join(names) + " | shared | versions |"]
    lines.append("|---" * (len(names) + 3) + "|")
    for k in keys:
        shared = sum(c[k] > 0 for c in counts.values())
        cells = " | ".join(str(counts[p["name"]][k] or "") for p in people)
        tags = ", ".join(sorted(versions[k]))
        lines.append(f"| {k[0]} / {k[1]} | {cells} | {'yes' if shared >= 2 else ''} | {tags} |")
    signal_keys = sorted({k for p in people if isinstance(p["shipyard_signals"], dict) for k in p["shipyard_signals"]})
    lines += ["", "### Shipyard signals per person, pooled by session", "", head]
    lines += [
        f"| {k} | "
        + " | ".join(
            retro._cell(_fmt(p["shipyard_signals"].get(k) if isinstance(p["shipyard_signals"], dict) else ABSENT))
            for p in people
        )
        + " |"
        for k in signal_keys
    ]
    lines += ["", "### Shipyard fixes proposed", ""]
    lines += [
        f"- {p['name']} [{f['skill']} / {f['class']}, {f['version']}]: {f['what']} Fix: {f['fix']}"
        for p in people
        for f in p["shipyard_findings"]
    ]
    return lines


def _leaks(out: Path, names: list[str]) -> list[dict[str, Any]]:
    """Leak kinds left in `collation.md` and `themes.md`, and people named under themes' proposed changes."""
    found = _scan("collation.md", (out / "collation.md").read_text(encoding="utf-8").splitlines())
    themes = out / "themes.md"
    if not themes.is_file():
        return found
    lines = themes.read_text(encoding="utf-8").splitlines()
    found += _scan("themes.md", lines)
    heads = [i for i, line in enumerate(lines) if line.rstrip() == PROPOSED]
    if not heads:
        return [*found, {"file": "themes.md", "kind": "no_section", "line": None}]
    patterns = [re.compile(rf"(?<!\w){re.escape(n)}(?!\w)", re.I) for n in names]
    for i in range(heads[0] + 1, len(lines)):
        if lines[i].startswith("## "):
            break
        found += [{"file": "themes.md", "kind": "name", "line": i + 1} for p in patterns if p.search(lines[i])]
    return found


def _named_changes(record: list[dict[str, Any]], names: Iterable[str]) -> list[dict[str, Any]]:
    """A leak for each saved change that names a person: it leaves the group that shared."""
    patterns = [re.compile(rf"(?<!\w){re.escape(n)}(?!\w)", re.I) for n in names]
    return [
        {"file": retro_hypotheses.RECORD, "kind": "name", "id": e["id"]}
        for e in record
        if any(p.search(f"{e['id']} {e['change']}") for p in patterns)
    ]


def _scan(file: str, lines: list[str]) -> list[dict[str, Any]]:
    return [
        {"file": file, "kind": kind, "line": n}
        for n, line in enumerate(lines, 1)
        for kind, pattern in LEAKS.items()
        if pattern.search(line)
    ]


def _redact(value: Any, counts: Counter) -> Any:
    """`value` with every leak kind in its strings and keys replaced by `[redacted <kind>]`, each one counted."""
    if isinstance(value, str):
        for kind, pattern in LEAKS.items():
            value, n = pattern.subn(f"[redacted {kind}]", value)
            counts[kind] += n
        return value
    if isinstance(value, dict):
        out: dict[Any, Any] = {}
        for k, v in value.items():
            k, v = _redact(k, counts), _redact(v, counts)
            out[k] = out[k] + v if _number(out.get(k)) and _number(v) else v
        return out
    if isinstance(value, list):
        return [_redact(v, counts) for v in value]
    return value


def _undeclared(node: Any, schema: dict[str, Any], root: dict[str, Any], path: str = "$") -> list[str]:
    """JSON paths of keys in `node` its schema does not declare; follows `$ref`, `items`, `additionalProperties`."""
    seen: set[str] = set()
    while isinstance(ref := schema.get("$ref"), str) and ref.startswith("#/") and ref not in seen:
        seen.add(ref)
        schema = _pointer(root, ref)
    if isinstance(node, dict):
        props = schema.get("properties")
        extra = schema.get("additionalProperties")
        found = []
        for k, v in node.items():
            if isinstance(props, dict) and k in props:
                found += _undeclared(v, props[k], root, f"{path}.{k}")
            elif isinstance(extra, dict):
                found += _undeclared(v, extra, root, f"{path}.{k}")
            elif isinstance(props, dict):
                found.append(f"{path}.{k}")
        return found
    if isinstance(node, list) and isinstance(schema.get("items"), dict):
        return [x for i, v in enumerate(node) for x in _undeclared(v, schema["items"], root, f"{path}[{i}]")]
    return []


def _pointer(root: dict[str, Any], ref: str) -> dict[str, Any]:
    node: Any = root
    for part in ref[2:].split("/"):
        node = node.get(part, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, dict) else {}


def _answers(disc: dict[str, Any]) -> list[tuple[str, str | None]]:
    """Every answered interview `why` as `(why, source)`; `source` is None in runs that predate it."""
    found = [(x.get("why"), x.get("source")) for x in _dicts(disc.get("patterns"))]
    usage = [x for k in ("tried", "skipped") for x in _dicts(_dig(disc, "shipyard_usage", k))]
    found += [(x.get("why"), x.get("source")) for x in usage]
    na = disc.get("not_applicable")
    found += [(x.get("why"), x.get("source")) for x in _dicts(list(na.values()) if isinstance(na, dict) else None)]
    found += [
        (x.get("what"), x.get("answer_source"))
        for x in _dicts(disc.get("pain_points"))
        if x.get("source") == "interview"
    ]
    if isinstance(v := disc.get("vision_closeness"), dict):
        found.append((v.get("why"), v.get("source")))
    return [(why, src) for why, src in found if why not in (None, "", "unknown")]


def _still_unknown(disc: dict[str, Any]) -> list[str]:
    listed = [u for u in _list(disc.get("unknown")) if isinstance(u, str)]
    try:
        return retro.still_unknown({**disc, "unknown": listed})
    except (AttributeError, TypeError):
        return listed


def _by_source(sources: Iterable[str | None]) -> dict[str, int]:
    counts = Counter(s if isinstance(s, str) and s else "unmarked" for s in sources)
    return {k: counts[k] for k in ("own_words", "both", "option", "unmarked") if counts[k]}


def _status(p: dict[str, Any]) -> str:
    pending = sorted({w["approval"] for w in p["windows"] if w["approval"] != "approved"})
    return f" ({', '.join(pending)})" if pending else ""


def _estimate_text(e: dict[str, Any]) -> str:
    if "rho" not in e:
        return f"{e['note']} (k {e['k']})"
    return f"rho {e['rho']:+.3f} [{e['lo']:+.3f}, {e['hi']:+.3f}], k {e['k']}"


def _person_rho(x: dict[str, Any]) -> str:
    return f"{x['rho']:+.3f} ({x['n']})" if "rho" in x else f"{x['note']} ({x['n']})"


def _have(v: Any) -> Any:
    return ABSENT if v is None else v


def _fmt(v: Any) -> str:
    if v is None:
        return "none"
    return _flat_value(v)


def _flat_value(v: Any) -> str:
    if isinstance(v, dict):
        return ", ".join(f"{k} {x}" for k, x in v.items())
    return "" if v is None else str(v)


def _shares(counts: Counter) -> dict[str, float]:
    whole = sum(counts.values()) or 1
    return {k: round(v / whole, 2) for k, v in counts.most_common()}


def _overlap(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """Whether windows `a` and `b` share a day of `[since, until]`; a window without both dates may overlap any."""
    (s1, u1), (s2, u2) = ((_dig(w["disc"], "window", "since"), _dig(w["disc"], "window", "until")) for w in (a, b))
    if not all(isinstance(x, str) for x in (s1, u1, s2, u2)):
        return True
    return s1 <= u2 and s2 <= u1


def _newness(w: dict[str, Any]) -> tuple[str, str]:
    return str(_dig(w["disc"], "window", "until") or ""), str(w["disc"].get("generated_at") or "")


def _drift(file: str, kind: str, path: str, detail: str) -> dict[str, str]:
    return {"file": file, "kind": kind, "path": path, "detail": detail}


def _missing(disc: dict[str, Any], dotted: str) -> bool:
    node: Any = disc
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            return True
        node = node[part]
    return node is None


def _dig(d: Any, *keys: str) -> Any:
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    return d


def _list(v: Any) -> list[Any]:
    return v if isinstance(v, list) else []


def _dicts(v: Any) -> list[dict[str, Any]]:
    return [x for x in _list(v) if isinstance(x, dict)]


def _strings(v: Any) -> bool:
    return isinstance(v, list) and all(isinstance(x, str) for x in v)


def _counts(v: Any) -> dict[str, int]:
    return {k: n for k, n in v.items() if isinstance(n, int) and not isinstance(n, bool)} if isinstance(v, dict) else {}


def _number(v: Any) -> TypeGuard[int | float]:
    return isinstance(v, int | float) and not isinstance(v, bool)


def _median(vals: list[float]) -> float | None:
    return round(median(vals), 2) if vals else None

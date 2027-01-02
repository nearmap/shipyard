"""One review scope's inputs, built once per GATE round and read by `sy:gate` and the repository's review skills.

The bundle is a directory under the repository's scratch root, named for the reviewed head:

- `metadata.json`: `tree`, `base_sha`, `head_sha`, `description` (the change's purpose, when given), `files`
  (path, status, additions, deletions, `skip`), and `governing` (each governing doc and the paths it applies to);
- `diff.patch`: `git diff <base>..<head>` of the files not skipped, a notebook as its cell sources without outputs;
- `files.txt`: the changed paths not skipped, one per line;
- `known.json`: findings earlier rounds already dispositioned, when a ship state is given.
"""

from __future__ import annotations

import difflib
import fnmatch
import json
from pathlib import Path, PurePosixPath
import posixpath
import subprocess
from typing import Any

import yaml

from . import config, ship_events

GOVERNING = ("CLAUDE.md", "AGENTS.md", "CONTRIBUTING.md", "REVIEW.md")
STANDARDS_DOCS = (*GOVERNING, "AUTHORING.md")
SKIP = ("*.lock", "*.lock.json", "pixi.lock", "package-lock.json", "*.min.js", "*.snap", "*.svg", "*.png")


def build(tree: Path, base: str, head: str, description: str = "", state: Path | None = None) -> Path:
    """Write the bundle for `base..head` as checked out at `tree`, and return its directory.

    `tree` must be at `head`. The diff is between the two trees, so `base` need not be an ancestor: after a
    rebase it is the prior reviewed head, which has left the branch. Skipped paths are lock files, binary files and
    anything the git attributes mark `linguist-generated`; they stay in `metadata.json`.
    """
    at = _git(tree, "rev-parse", "HEAD")
    assert at == _git(tree, "rev-parse", head), f"{tree} is at {at}, not {head}"
    head, base = at, _git(tree, "rev-parse", base)
    out = config.repo_scratch_dir(tree) / f"review-bundle-{head[:12]}"
    out.mkdir(parents=True, exist_ok=True)
    named = _git(tree, "diff", "-z", "--name-status", "--no-renames", f"{base}..{head}").split("\0")[:-1]
    status = dict(zip(named[1::2], named[::2], strict=True))
    rows = [
        r.split("\t", 2)
        for r in _git(tree, "diff", "-z", "--numstat", "--no-renames", f"{base}..{head}").split("\0")[:-1]
    ]
    generated = generated_paths(tree, [path for _, _, path in rows])
    files: list[dict[str, Any]] = []
    for added, deleted, path in rows:
        skip = added == "-" or path in generated or any(fnmatch.fnmatch(Path(path).name, g) for g in SKIP)
        files.append({"path": path, "status": status[path], "additions": added, "deletions": deleted, "skip": skip})
    kept: list[str] = [f["path"] for f in files if not f["skip"]]
    meta = {
        "tree": str(tree),
        "base_sha": base,
        "head_sha": head,
        "description": description,
        "files": files,
        "governing": _governing(tree, kept),
    }
    (out / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    (out / "files.txt").write_text("".join(f"{p}\n" for p in kept), encoding="utf-8")
    plain = [p for p in kept if not p.endswith(".ipynb")]
    args = ("--literal-pathspecs", "diff", "-M", f"{base}..{head}", "--", *plain)
    diff = _git(tree, *args, strip=False) if plain else ""
    diff += "".join(_notebook_diff(tree, base, head, p) for p in kept if p.endswith(".ipynb"))
    (out / "diff.patch").write_text(diff, encoding="utf-8")
    known = out / "known.json"
    if state is None:
        known.unlink(missing_ok=True)  # a ship's review of the same head can have left it
    else:
        known.write_text(json.dumps(_known(state), indent=2) + "\n", encoding="utf-8")
    return out


def standards_scope(tree: Path, base: str, head: str, since: str, sources: list[str]) -> dict[str, Any]:
    """The scope of `base..head` a standards conformance pass must review, given an earlier pass cleared `since`.

    `since` is the head an earlier full-resolve standards pass covered and `sources` the repo paths of the rules it
    resolved. The pass narrows to `{"scope": "since", "files": [...]}`, the paths changed in both `since..head` and
    `base..head`, only when every source exists at `since` and at `head` unchanged, `since` is an ancestor of `head`,
    and since then no standards doc outside the sources changed and no new file of a source's kind joined its
    directory. Otherwise it is `{"scope": "full", "reason": ...}`.
    """
    if sources and not since:
        raise ValueError("standards_sources needs the standards_reviewed_sha of the pass that resolved them")
    if not since:
        return {"scope": "full", "reason": "no earlier standards pass was named"}
    if not sources:
        return {"scope": "full", "reason": "the earlier standards pass named no sources in the repository"}
    sources = [posixpath.normpath(s) for s in sources]
    absent = [
        f"{sha[:12]}:{s}" for sha in (since, head) for s in sources if not _git_ok(tree, "cat-file", "-e", f"{sha}:{s}")
    ]
    if absent:
        return {"scope": "full", "reason": f"sources not in the repository: {', '.join(absent)}"}
    if not _git_ok(tree, "merge-base", "--is-ancestor", since, head):
        return {"scope": "full", "reason": f"{since[:12]} is not an ancestor of {head[:12]}"}
    moved = _changed(tree, since, head)
    edited = [p for p in moved if any(p == s or p.startswith(f"{s}/") for s in sources)]
    kinds = {(PurePosixPath(s).parent, PurePosixPath(s).suffix) for s in sources}
    added = [
        p
        for p in moved
        if p not in edited
        and (
            _is_standards_doc(p)
            or (
                (PurePosixPath(p).parent, PurePosixPath(p).suffix) in kinds
                and not _git_ok(tree, "cat-file", "-e", f"{since}:{p}")
            )
        )
    ]
    if edited or added:
        return {"scope": "full", "reason": f"standards docs changed since {since[:12]}: {', '.join(edited + added)}"}
    return {"scope": "since", "files": sorted(set(moved) & set(_changed(tree, base, head)))}


def generated_paths(tree: Path, paths: list[str], source: str | None = None) -> set[str]:
    """The `paths` whose `linguist-generated` attribute is set or true, as git resolves it in the checkout `tree`.

    With `source`, a tree-ish such as `HEAD`, the attributes are read from that commit's `.gitattributes` rather than
    the working tree's. Name-based skips (`SKIP`) are the caller's to apply.
    """
    if not paths:
        return set()
    flags = ["--source", source] if source else []
    out = _git(
        tree, "check-attr", "-z", *flags, "--stdin", "linguist-generated", strip=False, input="\0".join(paths) + "\0"
    )
    fields = out.split("\0")[:-1]
    return {path for path, value in zip(fields[::3], fields[2::3], strict=True) if value in ("set", "true")}


def _changed(tree: Path, base: str, head: str) -> list[str]:
    return _git(tree, "diff", "-z", "--no-renames", "--name-only", base, head).split("\0")[:-1]


def _git(tree: Path, *args: str, strip: bool = True, input: str | None = None) -> str:
    run = subprocess.run(["git", "-C", str(tree), *args], input=input, capture_output=True, text=True, check=True)
    return run.stdout.strip() if strip else run.stdout


def _git_ok(tree: Path, *args: str) -> bool:
    return subprocess.run(["git", "-C", str(tree), *args], capture_output=True).returncode == 0


def _is_standards_doc(path: str) -> bool:
    return Path(path).name in STANDARDS_DOCS or "/.claude/rules/" in f"/{path}"


def _notebook_diff(tree: Path, base: str, head: str, path: str) -> str:
    """A unified diff of one notebook's cell sources, outputs left out."""

    def cells(sha: str) -> list[str]:
        shown = subprocess.run(["git", "-C", str(tree), "show", f"{sha}:{path}"], capture_output=True, text=True)
        if shown.returncode != 0:
            return []
        out = []
        for cell in json.loads(shown.stdout).get("cells", []):
            source = cell.get("source", "")
            out += [
                f"# %% [{cell.get('cell_type')}]\n",
                *("".join(source) if isinstance(source, list) else source).splitlines(True),
            ]
        return [line if line.endswith("\n") else line + "\n" for line in out]

    lines = difflib.unified_diff(cells(base), cells(head), f"a/{path}", f"b/{path}")
    return "".join(lines)


def _governing(tree: Path, paths: list[str]) -> list[dict[str, Any]]:
    """Each governing doc at the head, sorted by path, with the changed paths under it."""
    docs: dict[str, list[str]] = {}
    for path in paths:
        for parent in [*Path(path).parents]:
            for name in GOVERNING:
                if (tree / parent / name).is_file():
                    docs.setdefault((parent / name).as_posix(), []).append(path)
    return [{"doc": d, "applies_to": p} for d, p in sorted(docs.items())]


def _known(state: Path) -> list[dict[str, Any]]:
    """Every finding an earlier GATE round recorded, in the log's form, with its round and disposition."""
    loaded = yaml.safe_load(state.read_text(encoding="utf-8")) or {}
    return [
        {"round": e.get("round"), "reviewed_sha": e.get("reviewed_sha"), **ship_events.as_logged(f)}
        for e in loaded.get("gate_round_log") or []
        if isinstance(e, dict)
        for f in e.get("findings") or []
        if isinstance(f, dict)
    ]

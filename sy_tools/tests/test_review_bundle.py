"""`review_bundle`: one review scope's diff, files, governing docs and known findings, written once."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess

import pytest
import yaml

from sy_tools import config, review_bundle, server


def _git(repo: Path, *args: str) -> str:
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t"}
    run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, env=env)
    return run.stdout.strip()


def _notebook(source: str, output: str) -> str:
    cell = {"cell_type": "code", "source": [source], "outputs": [{"text": [output]}]}
    return json.dumps({"cells": [cell], "nbformat": 4})


def test_a_bundle_holds_the_reviewable_diff_its_governing_docs_and_earlier_findings(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "pkg").mkdir(parents=True)
    _git(repo, "init", "-q")
    (repo / "CLAUDE.md").write_text("root rules\n")
    (repo / "pkg" / "a.py").write_text("x = 1\n")
    (repo / "nb.ipynb").write_text(_notebook("y = 1", "out-before"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "pkg" / "CLAUDE.md").write_text("pkg rules\n")
    (repo / "pkg" / "a.py").write_text("x = 2\n")
    (repo / "pixi.lock").write_text("lock\n")
    (repo / "logo.ico").write_bytes(b"\x00\x01\x02")
    (repo / "nb.ipynb").write_text(_notebook("y = 2", "out-after"))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "head")
    head = _git(repo, "rev-parse", "HEAD")
    state = tmp_path / "scratch" / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    finding = {"root_cause_key": "k", "disposition": "rejected"}
    state.write_text(yaml.safe_dump({"gate_round_log": [{"round": 1, "reviewed_sha": base, "findings": [finding]}]}))
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch" / "repo")
    monkeypatch.setattr(config, "scratch_dir", lambda key: tmp_path / "scratch" / key)

    out = server.review_bundle(str(repo), base, head, task="TASK-1")
    bundle = Path(out["path"])
    assert out["skipped"] == ["logo.ico", "pixi.lock"] and out["files"] == 3, "a binary file is skipped"
    assert (bundle / "files.txt").read_text().split() == ["nb.ipynb", "pkg/CLAUDE.md", "pkg/a.py"]
    diff = (bundle / "diff.patch").read_text()
    assert "x = 2" in diff and "lock" not in diff
    assert "+y = 2" in diff and "out-after" not in diff, "a notebook diffs by cell source, outputs left out"
    governing = json.loads((bundle / "metadata.json").read_text())["governing"]
    assert {g["doc"] for g in governing} == {"CLAUDE.md", "pkg/CLAUDE.md"}, governing
    assert json.loads((bundle / "known.json").read_text()) == [{"round": 1, "reviewed_sha": base, **finding}]
    with pytest.raises(server.ToolError, match="is at"):
        server.review_bundle(str(repo), head, base)
    assert server.review_bundle(str(repo), base, head)["path"] == out["path"]
    assert not (bundle / "known.json").exists(), "a review outside that ship sees nothing of its earlier findings"


def test_known_findings_carry_the_id_the_place_and_the_issue_a_round_recorded(tmp_path, monkeypatch):
    """An issue an older build stored whole is one line here too, as every reviewer of every round reads this file."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.py").write_text("x = 2\n")
    _git(repo, "commit", "-qam", "head")
    state = tmp_path / "scratch" / "TASK-1" / "ship-state.yaml"
    state.parent.mkdir(parents=True)
    ruled = {"root_cause_key": "k", "disposition": "rejected"}
    placed = {
        **ruled,
        "finding": "H1",
        "file": "a.py",
        "line": "3-9",
        "issue": "The lock\nis never freed. " + "x" * 400,
    }
    log = [{"round": 1, "reviewed_sha": base, "findings": [ruled, placed]}]
    state.write_text(yaml.safe_dump({"gate_round_log": log}))
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch" / "repo")
    monkeypatch.setattr(config, "scratch_dir", lambda key: tmp_path / "scratch" / key)
    out = server.review_bundle(str(repo), base, _git(repo, "rev-parse", "HEAD"), task="TASK-1")
    bare, known = json.loads((Path(out["path"]) / "known.json").read_text())
    assert bare == {"round": 1, "reviewed_sha": base, **ruled}, "a round that recorded no place has none to show"
    assert (known["finding"], known["file"], known["line"]) == ("H1", "a.py", "3-9")
    assert known["disposition"] == "rejected"
    assert known["issue"] == "The lock is never freed. " + "x" * 274 + "…"


def test_a_focused_delta_after_a_rebase_diffs_from_the_reviewed_head_that_left_the_branch(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    (repo / "base.py").write_text("b = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "checkout", "-qb", "layer")
    (repo / "a.py").write_text("x = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "layer")
    reviewed = _git(repo, "rev-parse", "HEAD")
    _git(repo, "checkout", "-q", "main")
    (repo / "base.py").write_text("b = 2\n")
    _git(repo, "commit", "-qam", "blocker moved")
    _git(repo, "checkout", "-q", "layer")
    _git(repo, "rebase", "-q", "main")
    (repo / "a.py").write_text("x = 2\n")
    _git(repo, "commit", "-qam", "fix")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch")

    out = server.review_bundle(str(repo), reviewed, "HEAD")
    diff = (Path(out["path"]) / "diff.patch").read_text()
    assert "-x = 1" in diff and "+x = 2" in diff, diff


def test_a_non_ascii_path_is_listed_raw_and_its_hunk_is_in_the_diff(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "base.py").write_text("b = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "café.py").write_text("accent = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "head")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch")

    bundle = Path(server.review_bundle(str(repo), base, "HEAD")["path"])
    assert (bundle / "files.txt").read_text(encoding="utf-8") == "café.py\n"
    files = json.loads((bundle / "metadata.json").read_text(encoding="utf-8"))["files"]
    assert [(f["path"], f["status"]) for f in files] == [("café.py", "A")], files
    assert "+accent = 1" in (bundle / "diff.patch").read_text(encoding="utf-8")


def test_a_trailing_blank_context_line_survives_in_the_diff(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / "f.txt").write_text("a\nb\n\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "f.txt").write_text("a\nc\n\n")
    _git(repo, "commit", "-qam", "head")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch")

    bundle = Path(server.review_bundle(str(repo), base, "HEAD")["path"])
    patch = bundle / "diff.patch"
    assert patch.read_text().endswith(" \n"), "the blank context line the hunk header counts was stripped"
    _git(repo, "checkout", "-q", base)
    _git(repo, "apply", "--check", str(patch))


def test_a_path_the_git_attributes_mark_generated_is_skipped_wherever_the_attribute_is_set(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    (repo / "gen").mkdir(parents=True)
    _git(repo, "init", "-q")
    macro = "[attr]made linguist-generated\nmacro.txt made\n"
    (repo / ".gitattributes").write_text(f"{macro}false.txt linguist-generated=false\nunset.txt -linguist-generated\n")
    (repo / "gen" / ".gitattributes").write_text("*.py linguist-generated\nkeep.py -linguist-generated\n")
    (repo / "gen" / "old.py").write_text("old = 1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "gen" / "old.py").unlink()
    for name in ("gen/a.py", "gen/keep.py", "macro.txt", "false.txt", "unset.txt", "plain.txt"):
        (repo / name).write_text(f"{name}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "head")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch")

    out = server.review_bundle(str(repo), base, "HEAD")
    assert out["skipped"] == ["gen/a.py", "gen/old.py", "macro.txt"], out["skipped"]
    kept = (Path(out["path"]) / "files.txt").read_text().split()
    assert kept == ["false.txt", "gen/keep.py", "plain.txt", "unset.txt"], "only set or true skips a path"


def test_generated_paths_reads_the_attributes_of_a_named_commit_not_the_working_tree(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q")
    (repo / ".gitattributes").write_text("gen/** linguist-generated\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    (repo / ".gitattributes").write_text("")
    paths = ["gen/a.py", "src/b.py"]
    assert review_bundle.generated_paths(repo, paths, source="HEAD") == {"gen/a.py"}
    assert review_bundle.generated_paths(repo, paths) == set(), "without source the working tree's attributes apply"


@pytest.mark.parametrize(
    ("change", "sources", "off_branch", "expected"),
    [
        ({}, ["CLAUDE.md", ".claude/rules"], False, {"scope": "since", "files": ["b.py"]}),
        ({}, ["./CLAUDE.md", "./.claude/rules/"], False, {"scope": "since", "files": ["b.py"]}),
        ({"CLAUDE.md": "edited\n"}, ["./CLAUDE.md"], False, "full"),
        ({".claude/rules/new.md": "new\n"}, [".claude/rules/py.md"], False, "full"),
        ({"pkg/AGENTS.md": "new\n"}, ["CLAUDE.md"], False, "full"),
        ({}, [], False, "full"),
        ({}, ["CLAUDE.md", "rules.md"], False, "full"),
        ({"CLAUDE.md": "edited\n"}, ["CLAUDE.md", ".claude/rules"], False, "full"),
        ({".claude/rules/new.md": "new\n"}, ["CLAUDE.md", ".claude/rules"], False, "full"),
        ({"pkg/CONTRIBUTING.md": "new\n"}, ["CLAUDE.md", ".claude/rules"], False, "full"),
        ({"pkg/.claude/rules/x.md": "new\n"}, ["CLAUDE.md", ".claude/rules"], False, "full"),
        ({}, ["CLAUDE.md", ".claude/rules"], True, "full"),
    ],
    ids=[
        "narrows",
        "dot-slash-narrows",
        "dot-slash-source-edited",
        "new-sibling-rule",
        "new-agents-doc",
        "sha-without-sources",
        "source-absent",
        "source-edited",
        "doc-in-source-dir",
        "new-doc",
        "nested-rules",
        "rebased",
    ],
)
def test_the_standards_pass_narrows_to_what_moved_since_its_last_head_only_while_its_rules_stand(
    tmp_path, monkeypatch, change, sources, off_branch, expected
):
    repo = tmp_path / "repo"
    (repo / ".claude" / "rules").mkdir(parents=True)
    (repo / "pkg").mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for name in ("CLAUDE.md", ".claude/rules/py.md", "a.py", "b.py", "pkg/c.py"):
        (repo / name).write_text("v1\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "base")
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "a.py").write_text("v2\n")
    _git(repo, "commit", "-qam", "cleared by the earlier standards pass")
    since = _git(repo, "rev-parse", "HEAD")
    if off_branch:
        _git(repo, "checkout", "-q", "-b", "rebased", base)
        (repo / "a.py").write_text("v2\n")
        _git(repo, "commit", "-qam", "same change, rebased away from the cleared head")
    (repo / "b.py").write_text("v2\n")
    for name, text in change.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "head")
    monkeypatch.setattr(config, "repo_scratch_dir", lambda start=None: tmp_path / "scratch")

    standards = server.review_bundle(str(repo), base, "HEAD", standards_reviewed_sha=since, standards_sources=sources)[
        "standards"
    ]
    if expected == "full":
        assert standards["scope"] == "full" and standards["reason"], standards
    else:
        assert standards == expected, "a.py changed only before the cleared head, so only b.py is reviewed again"

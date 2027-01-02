"""`rulings`: the two files a ruler saves, what is refused or warned of, and what a round can take back."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import mcp
import pytest

from sy_tools import records, rulings, server

SHA = "0123456789abcdef0123456789abcdef01234567"
ACCEPTED = {
    "finding": "G1 = S1",
    "source": "gate",
    "kind": "build_defect",
    "severity": "HIGH",
    "impact": "serious",
    "disposition": "accept",
    "root_cause_key": "lock-never-freed",
    "file": "app/queue.py",
    "line": "12-20",
    "issue": "The lock is never freed\nwhen the write fails.",
    "fix": "queue.py: free it in a `finally`.\n\nTest: a write that fails twice.",
    "enumerate": "`grep -n acquire app/` → 2 hits",
}
REJECTED = {
    "finding": "S2",
    "source": "repo-review",
    "kind": "taste",
    "severity": "NIT",
    "impact": "non-breaking",
    "disposition": "reject",
    "root_cause_key": "short-name",
    "issue": "`q` is a short name.",
    "why": "The code reads well.",
}
WAITING = {
    "finding": "G2",
    "source": "gate",
    "kind": "spec_gap",
    "severity": "MED",
    "impact": "serious",
    "disposition": None,
    "root_cause_key": "no-limit",
    "issue": "Nobody said how long a job may wait.",
    "escalate": "owner-choice",
    "options": ["a limit of an hour", "a config field"],
    "notes": "Both keep the plan's goal.",
}
TEXT = """\
NOTES: `short` is the patch of G1.

FINDING: G1 = S1; SOURCE: gate; KIND: build_defect; SEVERITY: HIGH; IMPACT: serious; DISPOSITION: accept; \
ROOT_CAUSE_KEY: lock-never-freed
AT: app/queue.py:12-20
ISSUE: The lock is never freed
  when the write fails.
FIX: queue.py: free it in a `finally`.

  Test: a write that fails twice.
ENUMERATE: `grep -n acquire app/` → 2 hits
ESCALATE: none

FINDING: S2; SOURCE: repo-review; KIND: taste; SEVERITY: NIT; IMPACT: non-breaking; DISPOSITION: reject; \
ROOT_CAUSE_KEY: short-name
ISSUE: `q` is a short name.
WHY: The code reads well.
ESCALATE: none

FINDING: G2; SOURCE: gate; KIND: spec_gap; SEVERITY: MED; IMPACT: serious; DISPOSITION: none; \
ROOT_CAUSE_KEY: no-limit
ISSUE: Nobody said how long a job may wait.
ESCALATE: owner-choice
OPTIONS: (a) a limit of an hour; (b) a config field
NOTES: Both keep the plan's goal.
"""


@pytest.fixture
def folder(tmp_path: Path, monkeypatch) -> Path:
    monkeypatch.setattr(server.config, "repo_scratch_dir", lambda: tmp_path)
    monkeypatch.setattr(server.config, "repo_name", lambda: "app")
    return tmp_path


def _saved(folder: Path, *rows: object, sha: str = SHA, notes: str = "") -> rulings.Saved:
    given: dict[str, Any] = {"on": "app", "program": "1.0.0", "clean": lambda text: text}
    return rulings.save(list(rows), reviewed_sha=sha, notes=notes, folder=folder, **given)


def test_rulings_become_the_readable_file_of_today_and_the_same_rows_as_data(folder):
    out = server.rulings_file(SHA, [ACCEPTED, REJECTED, WAITING], notes="`short` is the patch of G1.")
    path = Path(out["path"])
    assert (out["rulings"], out["severities"]) == (
        {"accept": 1, "reject": 1, "escalated": 1},
        {"HIGH": 1, "NIT": 1, "MED": 1},
    )
    assert out["warnings"] == []
    assert path.read_text(encoding="utf-8") == TEXT
    data = json.loads(path.with_suffix(".json").read_text(encoding="utf-8"))
    write = data["write"]
    assert path.name == f"{SHA}-dispositions-{write}.md" and path.parent == folder
    assert sorted(file.name for file in folder.iterdir()) == [f"{path.stem}.json", path.name]
    assert (data["schema"], data["kind"], data["form"]) == ("shipyard.record.v1", "rulings", 1)
    assert (data["on"], data["name"]) == ("app", f"0123456789ab-{write}")
    assert data["sources"] == []
    assert data["body"]["reviewed_sha"] == SHA and data["body"]["notes"] == "`short` is the patch of G1."
    empty = dict.fromkeys(rulings.Row.model_fields) | {"escalate": "none", "options": []}
    assert data["body"]["rows"] == [empty | row for row in (ACCEPTED, REJECTED, WAITING)]


def test_a_ship_names_its_task_in_the_record(folder):
    out = server.rulings_file(SHA, [REJECTED], task=" PROJ-1 ")
    assert json.loads(Path(out["path"]).with_suffix(".json").read_text())["on"] == "PROJ-1"


def _row(**changes: object) -> dict[str, Any]:
    return {**ACCEPTED, "finding": "X", **changes}


@pytest.mark.parametrize(
    ("row", "fault"),
    [
        (_row(issue=None), "row 1 (X): has no `issue`"),
        (_row(issue=" \n "), "row 1 (X): has no `issue`"),
        ({"finding": "X", "disposition": "accept"}, "row 1 (X): has no `issue`"),
        (_row(issue=["a"]), "row 1 (X): `issue`: Input should be a valid string"),
        (_row(disposition="defer"), "row 1 (X): defer is no ruling: the controller defers, rule `accept` or `reject`"),
        (_row(disposition="Deferred"), "row 1 (X): Deferred is no ruling: the controller defers"),
        (_row(disposition="fix\x1blater"), "row 1 (X): fixlater is no ruling: give `accept`, `reject` or null"),
        (_row(disposition=None), "row 1 (X): has no ruling: give `accept` or `reject`, or name why it is escalated"),
        (_row(disposition=None, escalate=" None "), "row 1 (X): has no ruling"),
        (_row(options="a; b"), "row 1 (X): `options`: Input should be a valid list"),
        (_row(fix={"a": 1}), "row 1 (X): `fix`: Input should be a valid string"),
        (_row(kind=["taste"]), "row 1 (X): `kind`: Input should be a valid string"),
        ("G1: accept", "row 1 (None): must be an object with the finding's fields"),
        ({}, "row 1 (F1): has no `issue`; row 1 (F1): has no ruling"),
    ],
)
def test_a_row_that_says_no_finding_or_no_ruling_is_refused(folder, row, fault):
    with pytest.raises(server.ToolError) as refused:
        server.rulings_file(SHA, [row])
    assert str(refused.value).startswith("No file was written. ")
    assert fault in str(refused.value), refused.value
    assert list(folder.iterdir()) == []


def test_every_fault_stands_in_one_message(folder):
    rows = [_row(disposition="later", issue=None, options=3), REJECTED, _row(), {**REJECTED, "finding": " S2\n"}]
    with pytest.raises(server.ToolError) as refused:
        server.rulings_file("0123abc", rows)
    assert str(refused.value) == (
        "No file was written. reviewed_sha: must be the full commit SHA that was reviewed, 40 lower-case hex digits; "
        "row 1 (X): has no `issue`; row 1 (X): later is no ruling: give `accept`, `reject` or null; "
        "row 1 (X): `options`: Input should be a valid list; "
        "finding: X stands on 2 rows; finding: S2 stands on 2 rows"
    )
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize("rows", [[], None, {"finding": "G1"}])
def test_no_rows_make_no_file(folder, rows):
    with pytest.raises(server.ToolError, match="rows: must be a list with one row for each finding"):
        server.rulings_file(SHA, rows)
    assert list(folder.iterdir()) == []


@pytest.mark.parametrize(
    ("row", "warnings"),
    [
        (_row(fix=None), ["X: accepted without `fix`"]),
        (_row(enumerate=""), ["X: accepted without `enumerate`"]),
        (_row(root_cause_key=None), ["X: no `root_cause_key`, so no later round knows the cause again"]),
        (_row(severity=None), ["X: no `severity`"]),
        (_row(severity="BAD"), ["X: `severity` is not one of HIGH, LOW, MED, NIT"]),
        (_row(impact=None), ["X: no `impact`, which counts as serious"]),
        (_row(impact="major"), ["X: `impact` is not one of non-breaking, serious, wrong-instruction"]),
        (_row(source="linter"), ["X: `source` is not one of automated-reviewer, gate, human, repo-review"]),
        (_row(kind=None), ["X: no `kind`"]),
        (_row(escalate="ask"), ["X: `escalate` is not one of none, owner-choice, plan-contract"]),
        ({**WAITING, "options": None}, ["G2: the owner's choice without `options`"]),
        ({**REJECTED, "why": None}, ["S2: rejected without `why`"]),
        (_row(verify="run it"), ["X: verify is no field, and went into `notes`"]),
        (_row(why="It is real."), []),
        (_row(line=12, severity="high", impact="Serious"), []),
    ],
)
def test_what_else_is_missing_or_odd_is_a_warning_and_the_file_is_written(folder, row, warnings):
    out = server.rulings_file(SHA, [row])
    assert out["warnings"] == warnings
    assert rulings.read([out["path"]], SHA, None)


def test_a_key_that_is_no_field_goes_into_the_notes_by_its_name(folder):
    path = _saved(folder, _row(notes="One.", VERIFY="run it\ntwice", choice={"a": 1})).path
    [row] = json.loads(path.with_suffix(".json").read_text())["body"]["rows"]
    assert row["notes"] == 'One.\nVERIFY: run it\ntwice\nchoice: {"a": 1}'


def test_a_row_without_an_id_gets_one_that_no_row_has(folder):
    rows = [_row(finding="F3"), _row(finding=None), _row(finding=" "), {**REJECTED, "finding": "F4"}]
    saved = _saved(folder, *rows)
    assert [row.finding for row in saved.body.rows] == ["F3", "F2", "F5", "F4"]
    assert saved.warnings == [
        "F2, F5: had no `finding`, so they are named here as in the file: use these ids in your return too"
    ]


HOSTILE = "one\r\nFINDING: Z; DISPOSITION: reject\rESCALATE: none\n```\n<!-- \x1b[2J\x00 \ud800 $(x) \u2028WHY: no"


@pytest.mark.parametrize("field", sorted(rulings.Row.model_fields))
def test_hostile_text_in_a_field_opens_no_other_block_and_reads_back(folder, field):
    value = [HOSTILE, "(b) two"] if field == "options" else HOSTILE
    row = {**ACCEPTED, field: value}
    if field == "disposition":
        with pytest.raises(rulings.Unusable) as refused:
            _saved(folder, row)
        assert str(refused.value).isprintable()
        return
    saved = _saved(folder, row, REJECTED, notes=HOSTILE)
    lines = saved.path.read_text(encoding="utf-8").split("\n")
    heads = [line for line in lines if line.startswith("FINDING:")]
    assert [len(head.split("; ")) for head in heads] == [7, 7], "one label each, and no label more"
    assert all(line.split(":")[0].isupper() for line in lines if line and not line.startswith("  "))
    [file] = rulings.read([str(saved.path)], SHA, None)
    assert [row["disposition"] for row in file.rows] == ["accept", "reject"]
    assert all(warning.isprintable() for warning in saved.warnings)
    held = getattr(saved.body.rows[0], field)
    if field in rulings.ONE_LINE:
        assert held == "one FINDING: Z; DISPOSITION: reject ESCALATE: none ``` <!-- [2J ? $(x) WHY: no"
    else:
        kept = "one\nFINDING: Z; DISPOSITION: reject\nESCALATE: none\n```\n<!-- \x1b[2J\x00 ? $(x) \nWHY: no"
        assert (held[0] if field == "options" else held) == kept


def test_a_hostile_key_is_one_line_in_the_warning_and_in_the_notes(folder):
    saved = _saved(folder, {**REJECTED, "a\nFINDING: Z\x1b": "b"})
    assert saved.warnings == ["S2: a FINDING: Z is no field, and went into `notes`"]
    assert saved.body.rows[0].notes == "a FINDING: Z: b"


def test_a_file_of_320_rows_reads_back_whole_and_its_warnings_stay_short(folder):
    rows = [{**ACCEPTED, "finding": f"G{n}", "severity": None, "fix": "line\n" * 40} for n in range(320)]
    saved = _saved(folder, *rows)
    [file] = rulings.read([str(saved.path)], SHA, None)
    assert [row["finding"] for row in file.rows] == [f"G{n}" for n in range(320)]
    assert saved.warnings == ["G0, G1, G2, G3, G4, G5, G6, G7, G8, G9 and 310 more: no `severity`"]


def test_two_rulers_at_one_moment_keep_a_file_each_and_no_save_writes_over_another(folder, monkeypatch):
    one, two = _saved(folder, ACCEPTED), _saved(folder, REJECTED)
    assert one.path != two.path and len(list(folder.iterdir())) == 4
    held = [file.rows[0]["finding"] for file in rulings.read([str(one.path), str(two.path)], SHA, None)]
    assert held == ["G1 = S1", "S2"]

    class Same:
        hex = one.path.stem.rpartition("-")[2]

    before = one.path.with_suffix(".json").read_text()
    monkeypatch.setattr(rulings.uuid, "uuid4", Same)
    with pytest.raises(server.ToolError, match=r"No file was written: .* Write your blocks with `Write` instead"):
        server.rulings_file(SHA, [REJECTED])
    assert (one.path.with_suffix(".json").read_text(), one.path.read_text().count("FINDING:")) == (before, 1)


def test_a_credential_reaches_neither_file_nor_the_answer(folder, monkeypatch):
    monkeypatch.setenv("APP_TOKEN", "s3cret-value")
    monkeypatch.setattr(server, "_known_secrets", lambda: ({"APP_TOKEN": "s3cret-value"}, [], []))
    row = {**ACCEPTED, "finding": "s3cret-value", "fix": "use s3cret-value", "s3cret-value": "s3cret-value", "kind": ""}
    out = server.rulings_file(SHA, [row], notes="s3cret-value", task="s3cret-value")
    path = Path(out["path"])
    for text in (path.read_text(), path.with_suffix(".json").read_text(), json.dumps(out)):
        assert "s3cret-value" not in text
    assert "The value of APP_TOKEN was taken out: leave it out of your return too" in out["warnings"]
    assert rulings.read([str(path)], SHA, None)[0].rows[0]["finding"] == "<REDACTED:APP_TOKEN>"


def test_a_mark_inside_or_around_a_label_hides_nothing(folder, monkeypatch):
    """Marks go before spaces are joined, and what a taken-out mark makes whole is cleaned again."""
    monkeypatch.setattr(server, "_known_secrets", lambda: ({"APP_TOKEN": "s3cret-value"}, [], []))
    with pytest.raises(server.ToolError, match="finding: X stands on 2 rows"):
        server.rulings_file(SHA, [_row(), _row(finding="\x00 X")])
    with pytest.raises(server.ToolError, match="finding: X Y stands on 2 rows"):
        server.rulings_file(SHA, [_row(finding="X Y"), _row(finding="X \x00 Y")])
    with pytest.raises(server.ToolError, match=r"row 1 \(X\): has no ruling"):
        server.rulings_file(SHA, [_row(disposition=None, escalate="\x07 none")])
    with pytest.raises(server.ToolError, match=r"^No file was written. task: is no text$"):
        server.rulings_file(SHA, [_row()], task="\x00 \x00")
    out = server.rulings_file(SHA, [_row(finding="s3cret\x00-value")], task="s3cret\x00-value")
    assert "s3cret-value" not in Path(out["path"]).with_suffix(".json").read_text() + json.dumps(out)


def test_a_credential_with_a_quote_inside_an_object_is_taken_out(folder, monkeypatch):
    monkeypatch.setattr(server, "_known_secrets", lambda: ({"APP_TOKEN": 's3"cret-value'}, [], []))
    out = server.rulings_file(SHA, [_row(verify={'s3"cret-value': ['use s3"cret-value', 1, None, True]})])
    [row] = json.loads(Path(out["path"]).with_suffix(".json").read_text())["body"]["rows"]
    assert row["notes"] == 'verify: {"<REDACTED:APP_TOKEN>": ["use <REDACTED:APP_TOKEN>", 1, null, true]}'


def test_the_data_is_written_before_the_text(folder, monkeypatch):
    """A text that stands without data would read as one written by hand."""
    written = []
    opened = Path.open
    monkeypatch.setattr(Path, "open", lambda self, *a, **k: written.append(self.suffix) or opened(self, *a, **k))
    _saved(folder, REJECTED)
    assert written == [".json", ".md"]


def test_a_label_written_as_none_is_one_nobody_gave(folder):
    labels = ("source", "kind", "severity", "impact", "root_cause_key")
    said, left = ({**WAITING, "disposition": word, **dict.fromkeys(labels, word)} for word in (" None", None))
    one, two = _saved(folder, said), _saved(folder, left)
    assert (one.body, one.warnings) == (two.body, two.warnings) and one.body.rows[0].disposition is None


def test_a_credential_that_two_fields_make_together_is_refused(folder, monkeypatch):
    monkeypatch.setattr(server, "_known_secrets", lambda: ({"APP_TOKEN": "queue.py:12-20"}, [], []))
    with pytest.raises(server.ToolError, match="A credential stands across two fields"):
        server.rulings_file(SHA, [ACCEPTED])
    assert list(folder.iterdir()) == []


@pytest.mark.anyio
async def test_a_client_gives_the_rows_as_a_list_or_as_json_text(folder):
    async with mcp.Client(server.mcp) as client:
        for rows in ([REJECTED], json.dumps([REJECTED])):
            done = await client.call_tool("rulings_file", {"reviewed_sha": SHA, "rows": rows})
            assert done.is_error is False, done.content
        refused = await client.call_tool("rulings_file", {"reviewed_sha": SHA, "rows": [{"finding": "G1"}]})
    assert refused.is_error and "row 1 (G1): has no `issue`" in str(refused.content)
    assert len(list(folder.iterdir())) == 4


@pytest.mark.anyio
async def test_no_tracker_tool_offers_or_takes_rulings(folder):
    assert "rulings" not in records.KINDS
    with pytest.raises(server.ToolError, match="kind: must be one of") as refused:
        await server.record_check({"kind": "rulings"})
    assert "rulings" not in str(refused.value)


def _bad(folder: Path, how: str) -> str:
    """The path of a file with one thing wrong."""
    path = _saved(folder, ACCEPTED, REJECTED).path
    data = path.with_suffix(".json")
    text, held = path.read_text(encoding="utf-8"), json.loads(data.read_text(encoding="utf-8"))
    if how == "by hand":
        data.unlink()
    elif how == "gone":
        path.unlink()
    elif how == "text cut":
        path.write_text(text[: len(text) // 2], encoding="utf-8")
    elif how == "text changed":
        path.write_text(text.replace("DISPOSITION: reject", "DISPOSITION: accept"), encoding="utf-8")
    elif how == "data cut":
        data.write_text(data.read_text()[:-40], encoding="utf-8")
    elif how == "data no text":
        data.write_bytes(b"\xff\xfe\x00")
    elif how == "data changed":
        held["body"]["rows"][1]["disposition"] = "accept"
    elif how == "a row less":
        held["body"]["rows"].pop()
    elif how == "newer":
        held["form"] = 2
    elif how == "unknown ruling":
        held["body"]["rows"][1]["disposition"] = "later"
    elif how == "another record":
        held["kind"] = "bail"
    if how in ("data changed", "a row less", "newer", "unknown ruling", "another record"):
        data.write_text(json.dumps(held), encoding="utf-8")
    return str(data if how == "the data" else path.name if how == "relative" else path)


BAD = {
    "by hand": "has no data beside it, so it was written by hand",
    "gone": "is not there",
    "text cut": "was changed after it was written",
    "text changed": "was changed after it was written",
    "data cut": "has damaged or cut data",
    "data no text": "cannot be read",
    "data changed": "was changed after it was written",
    "a row less": "was changed after it was written",
    "newer": "is from a newer Shipyard",
    "unknown ruling": "has data that does not fit its form",
    "another record": "has damaged or cut data",
    "the data": "has no data beside it",
    "relative": "is no absolute path",
}


@pytest.mark.parametrize("how", BAD)
def test_a_file_that_is_not_what_was_saved_is_refused_by_name_with_the_way_out(folder, how):
    path, good = _bad(folder, how), str(_saved(folder, REJECTED).path)
    with pytest.raises(rulings.Unusable) as refused:
        rulings.read([good, path], SHA, None)
    assert str(refused.value).startswith(f"{path} {BAD[how]}"), refused.value
    assert "Nothing was written." in str(refused.value) and "as `entry.findings`" in str(refused.value)
    assert good not in str(refused.value)


def test_every_bad_file_and_one_of_another_commit_stand_in_one_message(folder):
    other = "f" * 40
    bad = [_bad(folder, "by hand"), str(_saved(folder, ACCEPTED, sha=other).path), "/no\nfile\x1b", "/a\0b"]
    with pytest.raises(rulings.Unusable) as refused:
        rulings.read(bad, SHA, None)
    message = str(refused.value)
    assert message.isprintable()
    assert f"{bad[0]} has no data" in message
    assert f"{bad[1]} rules on {other}, and this round reviews {SHA}" in message
    assert r"'/no\nfile\x1b' is not there" in message and r"'/a\x00b'" in message


def test_a_file_that_came_back_with_windows_line_ends_is_the_same(folder):
    path = _saved(folder, ACCEPTED).path
    path.write_bytes(path.read_bytes().replace(b"\n", b"\r\n"))
    assert rulings.read([str(path)], SHA, None)


def test_a_file_named_twice_or_copied_is_taken_once(folder):
    path = _saved(folder, ACCEPTED).path
    copy = folder / "copy.md"
    copy.write_bytes(path.read_bytes())
    copy.with_suffix(".json").write_bytes(path.with_suffix(".json").read_bytes())
    files = rulings.read([str(path), f" {path.parent}//{path.name}", str(copy)], SHA, None)
    assert [file.path for file in files] == [str(path)]
    with pytest.raises(rulings.Unusable, match="that is not in `rulings`"):
        rulings.read([str(path), str(copy)], SHA, [{"path": str(copy), "finding": "G1 = S1"}])


def test_what_the_round_log_takes_of_each_row(folder):
    bare = {"finding": "B", "disposition": "accept", "issue": "Two\nlines."}
    [file] = rulings.read([str(_saved(folder, ACCEPTED, WAITING, bare).path)], None, None)
    assert file.reviewed_sha == SHA
    assert file.rows == [
        {k: v for k, v in ACCEPTED.items() if k not in ("fix", "enumerate")},
        {k: v for k, v in WAITING.items() if k not in ("options", "notes", "disposition")},
        bare,
    ], "a label nobody gave is left out, `impact` above all"


def test_only_an_accepted_finding_of_a_named_file_can_be_deferred(folder):
    path = str(_saved(folder, ACCEPTED, REJECTED, WAITING).path)
    [file] = rulings.read([path], SHA, [{"path": path, "finding": " G1 =  S1"}, {"path": path, "finding": "G1 = S1"}])
    assert [row.get("disposition") for row in file.rows] == ["deferred", "reject", None]
    wrong = [
        {"path": path, "finding": "S2"},
        {"path": path, "finding": "G2"},
        {"path": path, "finding": "G9\x1b"},
        {"path": "/other.md", "finding": "G1 = S1"},
        {"finding": "G1 = S1"},
    ]
    with pytest.raises(rulings.Unusable) as refused:
        rulings.read([path], SHA, wrong)
    assert str(refused.value) == (
        "deferred: S2 is not ruled `accept`, and only an accepted finding is deferred; "
        "deferred: G2 is not ruled `accept`, and only an accepted finding is deferred; "
        f"deferred: G9 is not in {path}; "
        "deferred: G1 = S1 has /other.md as its `path`, and that is not in `rulings`; "
        "deferred: G1 = S1 has . as its `path`, and that is not in `rulings`. Nothing was written."
    )

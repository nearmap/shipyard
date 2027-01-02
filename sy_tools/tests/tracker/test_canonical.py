"""The canonical status/type vocabulary shared by every adapter, in `sy_tools/tracker/__init__.py`.

One table drives both adapters, so a change here moves issues on every board at once.
"""

from __future__ import annotations

from typing import get_args, get_type_hints

import pytest

from sy_tools import server, tracker

COLUMNS = {
    "columns.backlog": "Created",
    "columns.ready_to_spec": "Ready to Spec",
    "columns.ready": "Ready for Build",
    "columns.in_progress": "In Progress",
    "columns.in_review": "In Review",
    "columns.done": "Closed",
}


@pytest.fixture
def columns(monkeypatch) -> None:
    """Column names as a repo really sets them, including one with different casing to the token."""
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: COLUMNS.get(key, default))


def test_the_lifecycle_columns_are_the_whole_vocabulary():
    assert set(tracker.STATUS_CONFIG_KEYS) == {"backlog", "ready-to-spec", "ready", "in-progress", "in-review", "done"}
    assert set(tracker.TYPE_NAMES) == {"epic", "task", "bug"}


def test_a_column_name_round_trips_through_its_canonical_token(columns):
    for canonical, name in COLUMNS.items():
        token = canonical.removeprefix("columns.").replace("_", "-")
        assert tracker.native_status(token) == name, token
        assert tracker.canonical_status(name) == token, name


def test_matching_ignores_case_and_surrounding_space(columns):
    assert tracker.canonical_status("in progress") == "in-progress"
    assert tracker.canonical_status("  IN PROGRESS  ") == "in-progress"
    assert tracker.canonical_type("EPIC") == "epic"


def test_an_unmapped_column_passes_through_rather_than_being_dropped(columns):
    assert tracker.canonical_status("On Hold") == "On Hold", (
        "an issue parked in an extra column must still report where it is"
    )
    assert tracker.canonical_status(None) is None


def test_an_unset_column_name_fails_loudly_rather_than_defaulting(monkeypatch):
    """Guessing a column name would move an issue on whichever board happens to have that label."""
    partial = {**COLUMNS, "columns.in_review": ""}
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: partial.get(key, default))
    with pytest.raises(tracker.TrackerError, match=r"columns\.in_review"):
        tracker.column_names()


def test_an_unset_ready_to_spec_column_moves_to_backlog(monkeypatch):
    """A board without the column still takes the move, and its backlog issues still read as `backlog`."""
    partial = {k: v for k, v in COLUMNS.items() if k != "columns.ready_to_spec"}
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: partial.get(key, default))
    assert tracker.native_status("ready-to-spec") == "Created"
    assert tracker.canonical_status("Created") == "backlog"


THREE_COLUMNS = {
    **{key: "Open" for key in ("columns.backlog", "columns.ready_to_spec", "columns.ready")},
    "columns.in_progress": "In Progress",
    "columns.in_review": "in progress",
    "columns.done": "Closed",
}


@pytest.mark.parametrize("ready_to_spec", ["Open", None], ids=["named", "unset"])
def test_a_board_with_fewer_columns_than_statuses_moves_and_names_every_status_it_reads(monkeypatch, ready_to_spec):
    """The board cannot tell the sharing statuses apart, so a read must not claim only one of them."""
    values = {**THREE_COLUMNS, "columns.ready_to_spec": ready_to_spec}
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: values.get(key, default))
    assert (tracker.native_status("ready-to-spec"), tracker.native_status("ready")) == ("Open", "Open")
    assert tracker.native_status("in-review") == "in progress"
    assert tracker.status_fields("Open") == {"status": "backlog", "status_also": ["ready-to-spec", "ready"]}
    assert tracker.status_fields("In Progress") == {"status": "in-progress", "status_also": ["in-review"]}
    assert tracker.status_fields("Closed") == {"status": "done"}, "an unshared column reads as it always did"
    assert tracker.status_fields("On Hold") == {"status": "On Hold"}
    assert tracker.shared_columns() == {
        "Open": ["backlog", "ready-to-spec", "ready"],
        "In Progress": ["in-progress", "in-review"],
    }


def test_an_unset_ready_to_spec_column_alone_is_not_a_shared_column(monkeypatch):
    partial = {k: v for k, v in COLUMNS.items() if k != "columns.ready_to_spec"}
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: partial.get(key, default))
    assert tracker.shared_columns() == {}
    assert tracker.status_fields("Created") == {"status": "backlog"}


@pytest.mark.parametrize("name", ["Closed", "closed"], ids=["identical", "differing-only-in-case"])
def test_a_column_shared_with_done_is_refused_naming_every_key_that_shares_it(monkeypatch, name):
    """Detection sits in `column_names`, so the whole vocabulary refuses to resolve, not one lookup."""
    values = {**COLUMNS, "columns.ready": name, "columns.in_review": name}
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: values.get(key, default))
    with pytest.raises(tracker.TrackerError) as failure:
        tracker.column_names()
    message = str(failure.value)
    assert all(key in message for key in ("columns.ready", "columns.in_review", "columns.done")), message
    assert "columns.backlog" not in message, f"only the keys that share the column: {message}"
    # One sentence feeds both: a validator that words it differently from the session's own failure misleads.
    assert tracker.column_collisions() == [message]
    for call in (lambda: tracker.canonical_status("Created"), lambda: tracker.native_status("done")):
        with pytest.raises(tracker.TrackerError, match=r"columns\.done"):
            call()


def test_an_unconfigured_repo_has_no_collision_and_no_shared_column(monkeypatch):
    monkeypatch.setattr(tracker.config, "get", lambda key, *, default=None: default)
    # Reporting an unset column here too would name one fault twice for every unconfigured repo.
    assert (tracker.column_collisions(), tracker.shared_columns()) == ([], {})


@pytest.mark.parametrize("read", ["column_collisions", "shared_columns"])
def test_a_refusing_config_read_propagates(monkeypatch, read):
    """A config that will not answer at all must not read as "nothing shared" to the validator."""

    def refuses(key, *, default=None):
        raise tracker.config.ConfigError(f"config key {key!r} could not be read")

    monkeypatch.setattr(tracker.config, "get", refuses)
    with pytest.raises(tracker.config.ConfigError):
        getattr(tracker, read)()


def test_every_adapter_implements_the_whole_protocol():
    """Every Protocol attribute is present on both adapters. Signatures are *not* checked here.

    `isinstance` against a runtime-checkable Protocol tests attribute presence only, so a verb whose
    parameters drifted still passes; argument wiring is pinned by `WIRING` in `sy_tools/tests/test_server.py`.
    """
    # imported in-function, not at module scope: naming a concrete adapter is legal only in this directory
    from sy_tools.tracker.github.adapter import GithubAdapter
    from sy_tools.tracker.jira.adapter import JiraAdapter

    methods = {v for v in vars(tracker.TrackerAdapter) if not v.startswith("_")}
    # pinned exactly, not counted: a lower bound let four verbs be dropped. Eighteen of the methods serve twenty-one
    # canonical verbs — `create-child`, `post-log` and `link-pr` are `create_issue`/`post_comment` renamed.
    # `post-log` has its own *tool*; the split it added is above this seam, so no method comes with it.
    # `read_comments` and `as_read` are no verbs and have no tool: core checks its own comments with them.
    # `is_public` is none either: core asks it who could read a comment.
    assert methods == {
        "create_issue",
        "get_issue",
        "update_issue",
        "add_line",
        "find_issues",
        "set_status",
        "assign",
        "link_parent",
        "add_dependency",
        "remove_dependency",
        "add_link",
        "add_label",
        "post_comment",
        "attach_artifact",
        "preflight",
        "type_convert",
        "attachment_download",
        "attachment_update",
        "read_comments",
        "as_read",
        "is_public",
    }, f"the Protocol's method set moved: {sorted(methods)}"
    for adapter in (GithubAdapter(), JiraAdapter()):
        assert isinstance(adapter, tracker.TrackerAdapter), f"{type(adapter).__name__} is missing a method"


def test_a_tracker_error_does_not_claim_a_refusal_unless_an_adapter_proves_one():
    assert tracker.TrackerError("the tracker is down").refused is False


def test_neither_adapter_guesses_whether_a_comment_was_edited():
    """What the tracker does not say comes back as None: `False` would vouch for a text nobody checked."""
    from sy_tools.tracker.github import adapter as github
    from sy_tools.tracker.jira import adapter as jira

    at, later = "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"
    on_github = [{"includesCreatedEdit": True}, {"includesCreatedEdit": False}, {}, {"includesCreatedEdit": "no"}]
    on_jira = [{"created": at, "updated": later}, {"created": at, "updated": at}, {"created": at}, {"updated": at}]

    assert [c["edited"] for c in github._comments({"comments": on_github})] == [True, False, None, None]
    assert [c["edited"] for c in jira._comments("AM-1", {"comments": on_jira})[0]] == [True, False, None, None]


@pytest.mark.parametrize(
    "drift",
    ["field", "entry", "wrapper", "value"],
    ids=[
        "whole-field-of-the-wrong-shape",
        "one-malformed-entry",
        "a-relation-wrapper-neither-adapter-unwraps",
        "an-entry-whose-name-is-not-a-string",
    ],
)
@pytest.mark.parametrize("field", ["labels", "comments"])
def test_neither_adapter_shortens_a_labels_or_comments_field_it_cannot_read(field, drift):
    """`labels` and `comments` are read from both trackers, so one adapter's refusal is both adapters'.

    The caller cannot see which tracker replied, so a shape one side refuses and the other quietly drops
    turns one drift into a loud failure or a short list depending only on which tracker a repo uses.
    """
    from sy_tools.tracker.github import adapter as github
    from sy_tools.tracker.jira import adapter as jira

    base = "https://example.atlassian.net"
    gh_value, jira_value = {
        ("labels", "field"): ("not-a-list", "not-a-list"),
        ("labels", "entry"): ([{"name": "shipyard"}, 7], ["shipyard", 7]),
        # `{"nodes": [...]}` is `gh`'s own relation wrapper, so it is the most plausible drift of all: a
        # guard admitting any `dict` handed it to a parser that answers `[]` for a wrapper it cannot address.
        ("labels", "wrapper"): ({"nodes": [{"name": "shipyard"}]}, {"nodes": ["shipyard"]}),
        # measured: github coerced a `name` of `3` into `"3"` where jira refused it — aligned on refusing
        ("labels", "value"): ([{"name": 3}], ["shipyard", 3]),
        ("comments", "field"): ("not-a-list", "not-a-list"),
        ("comments", "entry"): ([{"id": "1", "body": "x"}, 7], [{"id": "1"}, 7]),
        ("comments", "wrapper"): ({"nodes": [{"id": "1"}]}, {"nodes": [{"id": "1"}]}),
        # a comment carries no name, so the author is where a non-string value shows: measured, github
        # refused a string-shaped author while jira reported it as an absent one.
        ("comments", "value"): ([{"id": "1", "author": "alice"}], [{"id": "1", "author": "alice"}]),
    }[(field, drift)]
    # the field readers are called directly: both transports are faked per-adapter in the two adapter
    # modules, and duplicating either fake here would test the fake.
    readers = {
        ("labels", "github"): lambda: github._labels({"labels": gh_value}),
        ("labels", "jira"): lambda: jira._summary(base, "AM-1", {"labels": jira_value}),
        ("comments", "github"): lambda: github._comments({"comments": gh_value}),
        ("comments", "jira"): lambda: jira._comments("AM-1", {"comments": jira_value}),
    }
    for name in ("github", "jira"):
        with pytest.raises(tracker.TrackerError) as failure:
            readers[(field, name)]()
        assert field.removesuffix("s") in str(failure.value), (
            f"{name}'s refusal must name what it could not read: {failure.value}"
        )


def test_neither_adapter_drops_a_related_issue_it_cannot_name():
    """`dependencies` and `children` are relational lists on both sides, so one refusal is both refusals.

    Catches one side dropping a malformed entry and returning the rest: a list quietly one issue short
    reads, to a caller who cannot see which tracker replied, as "not blocked" or "not decomposed".
    """
    from sy_tools.tracker.github import adapter as github
    from sy_tools.tracker.jira import adapter as jira

    # the countless shape on purpose: where github's relation carries a `totalCount`, `_refs` skips the
    # entry and `_relation` reports the shortfall as truncated instead (pinned in `test_github.py`).
    with pytest.raises(tracker.TrackerError, match="entry 1"):
        github._refs([{"url": "https://github.com/o/r/issues/1"}, "junk"])
    with pytest.raises(tracker.TrackerError, match="entry 1"):
        jira._keys([{"key": "AM-1"}, "junk"], "subtasks")
    assert github._refs([{"url": "https://github.com/o/r/issues/1"}]) == (["https://github.com/o/r/issues/1"], 0)
    assert jira._keys([{"key": "AM-1"}], "subtasks") == ["AM-1"], "and a well-formed list still reads"


def test_an_unknown_canonical_token_is_refused(columns):
    with pytest.raises(tracker.TrackerError, match="unknown canonical status"):
        tracker.native_status("blocked")
    with pytest.raises(tracker.TrackerError, match="unknown canonical type"):
        tracker.native_type("chore")


def test_the_add_link_tool_offers_exactly_the_canonical_link_kinds():
    """The tool's closed `kind` set and `LINK_KINDS` are written twice, so they must not drift apart."""
    annotation = get_type_hints(server.add_link, include_extras=True)["kind"]
    offered = next(get_args(arg) for arg in get_args(annotation) if get_args(arg))
    assert offered == tracker.LINK_KINDS, offered

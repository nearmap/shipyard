"""`advisories`: what each check flags and leaves alone, and that a warning reaches the model without a denial."""

from __future__ import annotations

import io
import json
from pathlib import Path
import time
from typing import Any

import pytest

from sy_tools import context_watch, session_check, stop_guard
from sy_tools.guards import advisories, review_guard

TYPED = "<command-message>sy:spec</command-message>\n<command-name>/sy:spec"
SPEC = {"type": "user", "message": {"content": TYPED}}
ASK = "The plan is ready.\n\nShould I post it to the ticket?"


@pytest.fixture(autouse=True)
def recorded(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str, str]]:
    rows: list[tuple[str, str, str]] = []
    monkeypatch.setattr("sy_tools.problems.record", lambda *row, once: rows.append(row))
    monkeypatch.setattr(advisories, "PENDING_ROOT", tmp_path / "pending")
    monkeypatch.setattr(context_watch, "hook_output", lambda event: None)
    return rows


def _event(tmp_path: Path, *rows: dict[str, Any], command: str = "", **extra: Any) -> dict[str, Any]:
    path = tmp_path / "s1.jsonl"
    path.write_text("".join(json.dumps(row, separators=(",", ":")) + "\n" for row in rows))
    base = {"session_id": "s1", "transcript_path": str(path), "cwd": str(tmp_path), "tool_name": "Bash"}
    return {**base, "tool_input": {"command": command}, **extra}


def _call(name: str, **tool_input: Any) -> dict[str, Any]:
    return {
        "type": "assistant",
        "message": {"content": [{"type": "tool_use", "name": name, "input": tool_input}]},
    }


def _run(module: Any, event: dict[str, Any], monkeypatch: pytest.MonkeyPatch, capsys: Any) -> dict[str, Any]:
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(event)))
    monkeypatch.setattr("sys.argv", ["hook", "hook"])
    module.main()
    return json.loads(capsys.readouterr().out or "{}")


@pytest.mark.parametrize(
    "command",
    [
        "sleep 60",
        "sleep 5; echo waiting",
        "until [ -s out/verdict.md ]; do sleep 10; done; cat out/verdict.md",
        "timeout 175 bash -c 'until grep -q exit= run.log; do sleep 5; done'; tail -1 run.log",
        "while pgrep -f 'ci_poll.sh poll 12' >/dev/null; do sleep 15; done",
        "for i in $(seq 1 60); do test -f done.txt && break; sleep 5; done",
        "sleep 120; tail -5 tasks/b1.output",
    ],
)
def test_waiting_by_hand_is_flagged(command: str) -> None:
    assert advisories.waits_by_hand(command)


@pytest.mark.parametrize(
    "command",
    [
        "scripts/ci_poll.sh poll 12 --repo o/r --head abc",
        "until curl -sf https://example.com/health | grep ok; do sleep 5; done",
        'K="kubectl -n x"; until $K get pod p | grep -q Done; do sleep 9; done',
        "./serve & until grep -q 'listening on' serve.log; do sleep 1; done; ./smoke",
        "for f in a b; do ./load $f; sleep 1; done; ls",
        "sleep 1; cat out.txt",
        "cat > wait.sh <<'E'\nuntil [ -f x ]; do sleep 5; done\nE",
        "rg 'sleep 60' scripts",
    ],
)
def test_other_sleeps_are_left_alone(command: str) -> None:
    assert not advisories.waits_by_hand(command)


@pytest.mark.parametrize("headless", [True, False])
def test_the_wait_that_stop_guard_prints_is_allowed(tmp_path: Path, headless: bool) -> None:
    text = stop_guard._how_to_wait(tmp_path / "agent-a1.jsonl", headless=headless, paused=True)
    wait = next(line for line in text.splitlines() if "stop_guard wait" in line).split(": ", 1)[1]
    assert not advisories.waits_by_hand(wait), wait


@pytest.mark.parametrize(
    "message",
    [
        ASK,
        "Two ways to fix it.\n\nWhich do you prefer: the retry, or the longer timeout?",
        "Merged.\n\nWant me to remove the stale worktree?",
        "Nothing is deployed.\n\nSay go and I'll build it.",
    ],
)
def test_asking_in_prose_is_flagged(message: str) -> None:
    assert advisories.asks_in_prose(message)


@pytest.mark.parametrize(
    "message",
    [
        "Done. All checks pass.",
        'The reviewer asked "should we merge this?" and the thread is closed.',
        "> Should I retry?\n\nThat was the old prompt; it now retries by itself.",
        "Should we have caught this? No, the fixture never ran.",
        "Should I retry first?\n\nI did, and it passed.\n\nEverything is merged.",
        "It is merged.\n\nShould I also tidy the docs, if you want?",
        "Why did it fail? The lock was stale.",
        "I asked them whether we should wait.\n\nWhich one wins? They answer tomorrow.",
    ],
)
def test_other_questions_are_left_alone(message: str) -> None:
    assert not advisories.asks_in_prose(message)


@pytest.mark.parametrize(
    ("command", "flagged"),
    [
        ("git push && gh pr comment 12 --body-file note.md", True),
        ("gh api repos/o/r/pulls/12/comments/34/replies -f body='Claude: fixed'", True),
        ("gh api repos/o/r/pulls/12/comments/34/replies", False),
        ("gh pr comment 12 --body '/deploy staging'", False),
        ("rg 'gh pr comment' skills", False),
        ("gh pr view 12 --comments", False),
    ],
)
def test_comments_posted_with_gh(command: str, flagged: bool) -> None:
    assert advisories.posts_comment(command) is flagged


def test_a_pr_needs_the_session_trailer(tmp_path: Path) -> None:
    def lacks(command: str, *rows: dict[str, Any]) -> bool:
        event = _event(tmp_path, *rows, command=command)
        return advisories.lacks_trailer(command, event, [tmp_path / "s1.jsonl"])

    (tmp_path / "bare.md").write_text("Why.\n")
    (tmp_path / "full.md").write_text("Why.\n\nClaude-Code-Session-Id: s1\n")
    assert lacks("gh pr create --title t --body 'Why.'")
    assert lacks("gh pr create --title t --body-file bare.md")
    assert not lacks("gh pr create --title t --body-file full.md")
    assert not lacks('printf "Claude-Code-Session-Id: $S" >> $B; gh pr create --body-file $B')
    written = _call("Bash", command='printf "Claude-Code-Session-Id: $S" >> $B')
    quoted = {"type": "user", "message": {"content": "the body ends with Claude-Code-Session-Id: <id>"}}
    assert not lacks("gh pr create --body-file $B", written)
    assert lacks("gh pr create --body-file $B", quoted), "skill text that names the trailer writes none"


def test_a_merge_needs_an_earlier_listing_of_its_dependents(tmp_path: Path) -> None:
    def unlisted(command: str, *rows: dict[str, Any]) -> bool:
        _event(tmp_path, *rows)
        return advisories.merges_unlisted(command, [tmp_path / "s1.jsonl"])

    listing = "gh pr list --base topic --state open --json number"
    assert unlisted("gh pr merge 12 --squash")
    assert unlisted("gh pr merge 12 --squash", {"type": "user", "message": {"content": listing}})
    assert not unlisted("gh pr merge 12 --squash", _call("Bash", command=listing))
    assert not unlisted(f"{listing}; gh pr merge 12 --squash")
    assert not unlisted("gh pr merge 12 --squash --delete-branch=false")


def test_only_a_workflow_the_session_started_counts(tmp_path: Path) -> None:
    def flow(*rows: dict[str, Any]) -> str | None:
        return advisories.workflow(Path(_event(tmp_path, *rows)["transcript_path"]))

    result = {"type": "tool_result", "content": TYPED}
    assert flow(SPEC) == "spec"
    assert flow(SPEC, _call("Skill", skill="sy:ship"), _call("Skill", skill="sy:ci")) == "ship", "a helper starts none"
    assert flow({"type": "user", "message": {"content": [result]}}) is None, "a quoted transcript starts none"
    assert flow({"type": "user", "message": {"content": "see <command-name>/sy:spec"}}) is None
    assert advisories.workflow(tmp_path / "absent.jsonl") is None


def test_a_bash_warning_reaches_the_model_and_never_denies(tmp_path: Path, recorded, monkeypatch, capsys) -> None:
    def said(*rows: dict[str, Any], **extra: Any) -> dict[str, Any]:
        return _run(review_guard, _event(tmp_path, *rows, command="sleep 60", **extra), monkeypatch, capsys)

    assert said() == {}, "no workflow, no warning"
    assert recorded == []
    warned = {"hookEventName": "PreToolUse", "additionalContext": advisories.WAITING}
    assert said(SPEC) == {"hookSpecificOutput": warned}
    assert said(agent_type="sy:gate", agent_id="a1") == {"hookSpecificOutput": warned}
    assert [where for _, where, _ in recorded] == ["main session", "sy:gate"]


def test_a_prose_ask_is_raised_once_with_the_next_prompt(tmp_path: Path, recorded, monkeypatch, capsys) -> None:
    def reminded(*rows: dict[str, Any], **extra: Any) -> bool:
        event = _event(tmp_path, *rows, hook_event_name="Stop", last_assistant_message=ASK, **extra)
        assert _run(context_watch, event, monkeypatch, capsys) == {}, "text from a Stop hook would continue the turn"
        out = _run(session_check, {**event, "prompt": "yes"}, monkeypatch, capsys)
        assert _run(session_check, {**event, "prompt": "and?"}, monkeypatch, capsys) == {}
        return out == {
            "hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": advisories.ASKING}
        }

    asked = _call("AskUserQuestion", questions=[])
    assert reminded(SPEC)
    assert len(recorded) == 1
    assert not reminded(SPEC, asked), "the same turn already used the tool"
    assert reminded(SPEC, asked, {"type": "user", "message": {"content": "next"}})
    assert not reminded(SPEC, {**asked, "message": {"content": []}, "entrypoint": "sdk-cli"}), "nobody can answer"
    assert not reminded(_call("Skill", skill="sy:whiteboard")), "a whiteboard round asks in prose by design"
    assert not reminded(SPEC, agent_id="a1")


def test_a_prose_ask_in_a_colab_turn_is_flagged(tmp_path: Path, recorded, monkeypatch, capsys) -> None:
    typed = {"type": "user", "message": {"content": "<command-name>/sy:colab</command-name>"}}
    event = _event(tmp_path, typed, hook_event_name="Stop", last_assistant_message=ASK)
    assert advisories.workflow(Path(event["transcript_path"])) == "colab"
    _run(context_watch, event, monkeypatch, capsys)
    out = _run(session_check, {**event, "prompt": "yes"}, monkeypatch, capsys)
    assert out["hookSpecificOutput"]["additionalContext"] == advisories.ASKING


@pytest.mark.parametrize("command", [None, ["sleep 60"], "gh pr create --body-file ~nouser/x"])
def test_an_odd_payload_never_crashes_the_bash_hook(command: Any, tmp_path: Path, monkeypatch, capsys) -> None:
    _run(review_guard, {**_event(tmp_path, SPEC), "tool_input": {"command": command}}, monkeypatch, capsys)


def test_a_check_that_fails_leaves_its_hook_s_own_output(tmp_path: Path, monkeypatch, capsys) -> None:
    def broken(*row: Any, once: bool) -> None:
        raise PermissionError("read-only")

    monkeypatch.setattr("sy_tools.problems.record", broken)
    monkeypatch.setattr(context_watch, "hook_output", lambda event: {"systemMessage": "its own notice"})
    stop = _event(tmp_path, SPEC, hook_event_name="Stop", last_assistant_message=ASK)
    said = _run(context_watch, stop, monkeypatch, capsys)["systemMessage"]
    assert "its own notice" in said and "read-only" in said, said
    out = _run(review_guard, _event(tmp_path, SPEC, command="sleep 60"), monkeypatch, capsys)
    assert advisories.WAITING in out["hookSpecificOutput"]["additionalContext"], "an unlogged warning is still given"


def test_long_text_does_not_hold_up_the_hook() -> None:
    start = time.monotonic()
    advisories.waits_by_hand("for x in a; do sleep 1\n" * 400)
    advisories.asks_in_prose("word " * 4000)
    assert time.monotonic() - start < 2

"""Warn a session running a `/sy:` workflow that it is breaking a rule, and never block it.

Three checks, each advisory:

- waiting: a `sleep`, `until` or `while` command that polls the session's own background work;
- prose ask: a main session ends its turn asking the user to choose or approve without `AskUserQuestion`;
- PR hygiene: `gh` posts a PR comment, opens a PR with no session trailer, or merges one with no earlier listing
  of the PRs based on its branch.

No process of its own: `review_guard` calls `bash_warning` on PreToolUse, `context_watch` calls `note_stop` on
Stop, and `session_check` calls `take_reminder` on UserPromptSubmit. A Stop hook that returns text to the model also
continues the turn, so a prose ask is remembered at Stop and mentioned with the next prompt. Each kind of warning goes
to the `report_problem` log once per session and agent type, where `/sy:retro` counts it. A missed case costs nothing
and a false one nags, so each pattern prefers to miss.
"""

from __future__ import annotations

# Loaded by hooks on whatever bare `python` is on `PATH`: stdlib only, heavy imports where they are used.
from collections.abc import Callable, Iterator
from functools import partial
import json
from pathlib import Path
import re
from typing import Any

PENDING_ROOT = Path.home() / ".claude" / "shipyard" / "advisories"
WORKFLOWS = frozenset(
    {
        "plan",
        "spec",
        "ship",
        "doit",
        "spike",
        "mvp",
        "shutdown",
        "afk",
        "retro",
        "report",
        "pr",
        "explain",
        "whiteboard",
    }
)
"""The skills that talk to the user (`user-interaction.md`); a helper such as `/sy:ci` starts no workflow."""
PROSE_ROUND = "whiteboard"
TRAILER = "Claude-Code-Session-Id"
ASK_TOOL = "AskUserQuestion"

WAITING = (
    "sy: this command waits by hand for your own background work. A dispatched agent or a `run_in_background` command "
    "announces its own completion: do other work or end the turn, and the notice wakes you. A subagent in a headless "
    "session runs it in the foreground instead: ending its turn there returns. Start a job with `run_in_background`, "
    "not `&` or `nohup`, so that it is announced."
)
COMMENTING = (
    "sy: post PR comments and thread replies through the `pr_comment` tool, not `gh`: it marks the comment with this "
    "session. Leave this one as it is and use the tool from the next one on."
)
CREATING = (
    f"sy: this PR body has no `{TRAILER}: <session id>` line, so nothing links the PR to its session. Add it as the "
    "body's last paragraph with `gh pr edit --body-file` (/sy:pr § 2)."
)
MERGING = (
    "sy: no listing of the PRs based on this branch came before this merge. Deleting a merged branch closes every PR "
    "based on it: run `gh pr list --base <merged branch> --state all` now, then reopen and retarget any it closed. "
    "Next time, list and retarget them before the merge (/sy:pr § 4)."
)
ASKING = (
    f"sy: your last turn asked the user to choose or approve in prose. If that is still unanswered, ask it with "
    f"`{ASK_TOOL}`, and use that tool for every later choice or approval."
)

_HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1.*?^\s*\2$", re.S | re.M)
_SHELL_QUOTED = re.compile(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", re.S)

_IDLE = re.compile(
    r"(?:\s|;|&&|sleep [\d.]+[smh]?|true|:|date"
    r"|echo(?: -n)?(?: (?:\"[^\"]*\"|'[^']*'|[\w.=-]+))*|for \w+ in [^;]+; do|done|do )+"
)
_LOOP = re.compile(r"\b(until|while|for)\b(?:(?!\bdone\b).)*?\bdo\b.*?(?<![\w./-])done\b(?![\w./-])", re.S)
_LEADING_SLEEP = re.compile(r"\s*(?:sleep (\d+)\b|for \w+ in [^;]+; do sleep \d+; done)")
_LOCAL_CHECK = re.compile(r"\b(?:grep|pgrep|ps|stat|ls|tail|wc|cat|find|kill -0)\b|(?:\[|\btest) (?:! )?-[a-z] ")
_REMOTE = re.compile(
    r"\b(?:gh|curl|wget|kubectl|helm|aws|gcloud|docker|podman|ssh|tmux|psql|redis-cli|git (?:ls-remote|fetch))\b|https?://"
)
_SERVER_UP = re.compile(r"\b(?:ready|listening|serving|running on|started|startup)\b", re.I)
_STOP_GUARD_WAIT = "finished.:true"
_BRIEF_SECONDS = 10
_LONGEST_READ = 2000
"""The patterns backtrack, so a long script or paragraph would hold up the hook for seconds."""

_AT_COMMAND = r"(?:^|[;&|\n({]|\bdo|\bthen)\s*(?:\w+=\S*\s+)*"
_COMMENT = re.compile(_AT_COMMAND + r"gh pr comment\b(?![^\n;|]*--help)")
_REPLY = re.compile(
    r"\bgh api\b(?=[^\n|]*\bpulls/[^\s/]+/comments/[^\s/]+/replies\b)(?=[^\n|]*\s(?:-f|-F|--input|--(?:raw-)?field)\b)"
)
_CHAT_COMMAND = re.compile(r"(?:--body|-b)[ =]?[\"']?/\w")
_CREATE = re.compile(_AT_COMMAND + r"gh pr create\b(?![^\n;|]*--help)")
_BODY_FILE = re.compile(r"(?:--body-file|-F)[ =][\"']?([^\s\"'$`]+)[\"']?(?=\s|$)")
_MERGE = re.compile(_AT_COMMAND + r"gh pr merge\b(?![^\n;|]*--(?:help|disable-auto|delete-branch=false))")
_LISTING = re.compile(r"\bgh pr list\b[^\n]*(?:\s(?:--base|-B)\b|\bbaseRefName\b)|\bpulls\?[^\s\"']*\bbase=")

_TYPED = re.compile(r"\s*(?:<command-(?!name>)\w+>[^<]*</command-\w+>\s*)*<command-name>/sy:([a-z-]+)")

_PROSE_QUOTED = re.compile(r"```.*?```|`[^`\n]*`|\"[^\"\n]*\"|“[^”\n]*”|^\s*>.*$", re.S | re.M)
_QUESTION = re.compile(r"(?:[^.?!\n]|\.(?=\S))*\?(?![*_\s]*(?:No|Yes|Not|Because)\b)")
_CHOICE = re.compile(
    r"\b(?:(?:should|shall|may|can|could|do|must) (?:I|we)|should|do you want|want me to"
    r"|would you (?:like|rather|prefer)|which|are you (?:happy|ok|okay)|(?:ok|okay|happy) (?:to|for me)|approve"
    r"|go ahead)\b|, or\b|\bis (?:that|this) (?:right|ok|okay|acceptable|fine)\b"
    r"|^\W*(?:merge|apply|post|push|deploy|file|create|start|run|save|proceed|continue|remove|delete)\b",
    re.I,
)
_SAY_THE_WORD = re.compile(r"(?:^|[.?!:]\s+)(?:say|reply)\b[^.?!\n]{0,60}\band I(?:\Wll| will)\b", re.I | re.M)
_OFFER = re.compile(r"\bif you(?:\Wd)? (?:want|like|prefer)\b", re.I)
_ASKED_ELSEWHERE = re.compile(r"\bI\Wll (?:put|ask|bring)\b|\basked (?:it|them|the|both)\b", re.I)


def safely(check: Callable[[dict[str, Any]], str | None], event: dict[str, Any]) -> tuple[str | None, str | None]:
    """What `check` says about `event`, and a notice for the user when it failed instead.

    The hooks that call these checks have work of their own, which no fault here may stop.
    """
    try:
        return check(event), None
    except Exception as exc:  # any fault is reported, and none may crash the hook around it
        return None, f"sy: a check that only warns failed, so it said nothing: {type(exc).__name__}: {exc}"


def bash_warning(event: dict[str, Any]) -> str | None:
    """The warnings for one PreToolUse Bash event, each recorded, or None when no rule is broken."""
    command = str((event.get("tool_input") or {}).get("command") or "")
    transcripts = _transcripts(event)
    found = {
        "waits by hand for its own background work": WAITING if waits_by_hand(command) else None,
        "PR comment posted with gh": COMMENTING if posts_comment(command) else None,
        "PR opened without the session trailer": CREATING if lacks_trailer(command, event, transcripts) else None,
        "PR merged without listing its dependents": MERGING if merges_unlisted(command, transcripts) else None,
    }
    warnings = {what: text for what, text in found.items() if text}
    if not warnings or not _in_workflow(event):
        return None
    faults = [fault for _, fault in (safely(partial(_record, what), event) for what in warnings) if fault]
    return "\n".join([*warnings.values(), *faults])


def note_stop(event: dict[str, Any]) -> None:
    """Record a main-session turn that ended asking in prose, and leave a reminder for the session's next prompt."""
    if event.get("agent_id") or not asks_in_prose(str(event.get("last_assistant_message") or "")):
        return
    transcript = Path(str(event.get("transcript_path") or ""))
    if workflow(transcript) in (None, PROSE_ROUND) or _asked_or_headless(transcript):
        return
    PENDING_ROOT.mkdir(parents=True, exist_ok=True)
    _pending(event).touch()
    _record("asked the user in prose", event)


def take_reminder(event: dict[str, Any]) -> str | None:
    """The reminder `note_stop` left for this session, once; None when it left none."""
    try:
        _pending(event).unlink()
    except FileNotFoundError:
        return None
    return ASKING


def waits_by_hand(command: str) -> bool:
    """Whether `command` idles, or polls a local file or process, until something finishes."""
    if "sleep " not in command or _STOP_GUARD_WAIT in command:
        return False
    shell = _HEREDOC.sub("", command)
    if len(shell) > _LONGEST_READ:
        return False
    if _IDLE.fullmatch(shell):
        return "sleep " in shell
    for loop in _LOOP.finditer(shell):
        body, through = loop.group(0), shell[: loop.end()]
        polls = "sleep " in body and (loop.group(1) != "for" or re.search(r"\b(?:break|exit|until|while)\b", body))
        elsewhere = _REMOTE.search(through) or _SERVER_UP.search(body)
        if polls and not elsewhere and _LOCAL_CHECK.search(body):
            return True
    lead = _LEADING_SLEEP.match(shell)
    brief = lead is None or int(lead.group(1) or _BRIEF_SECONDS) < _BRIEF_SECONDS
    return not brief and bool(_LOCAL_CHECK.search(shell)) and not _REMOTE.search(shell)


def posts_comment(command: str) -> bool:
    """Whether `command` posts a PR comment or thread reply with `gh`, other than a `/command` a bot reads."""
    shell = _unquoted(command)
    return bool(_REPLY.search(command) or (_COMMENT.search(shell) and not _CHAT_COMMAND.search(command)))


def lacks_trailer(command: str, event: dict[str, Any], transcripts: list[Path]) -> bool:
    """Whether `command` opens a PR whose body shows no session trailer: not inline, in its file, or written earlier."""
    if not _CREATE.search(_unquoted(command)) or TRAILER in command:
        return False
    named = _BODY_FILE.search(command)
    path = Path(str(event.get("cwd") or ".")) / Path(named.group(1)).expanduser() if named else None
    if path and path.is_file():
        return TRAILER not in path.read_text(encoding="utf-8", errors="replace")
    return not any(TRAILER in json.dumps(call) for call in _calls(transcripts, TRAILER))


def merges_unlisted(command: str, transcripts: list[Path]) -> bool:
    """Whether `command` merges a PR and neither it nor an earlier command listed the PRs based on a branch."""
    if not _MERGE.search(_unquoted(command)) or _LISTING.search(command):
        return False
    return not any(_LISTING.search(str(call.get("command") or "")) for call in _calls(transcripts, "base"))


def asks_in_prose(message: str) -> bool:
    """Whether the last two paragraphs of `message` ask its reader to choose or approve something."""
    tail = [p[-_LONGEST_READ:] for p in _PROSE_QUOTED.sub("X", message).strip().split("\n\n") if p.strip()][-2:]
    if _ASKED_ELSEWHERE.search("\n".join(tail)):
        return False
    asks = [ask for p in tail for ask in (*_QUESTION.findall(p), *(m.group(0) for m in _SAY_THE_WORD.finditer(p)))]
    return any(not _OFFER.search(ask) and (_CHOICE.search(ask) or "?" not in ask) for ask in asks)


def workflow(transcript: Path) -> str | None:
    """The `/sy:` workflow the session in `transcript` started last, or None when it started none."""
    try:
        data = transcript.read_bytes()
    except (FileNotFoundError, IsADirectoryError):
        return None  # a session's first event can come before its transcript
    end = len(data)
    while (at := max(data.rfind(mark, 0, end) for mark in (b"<command-name>/sy:", b'"skill":"sy:'))) >= 0:
        stop = data.find(b"\n", at)
        started = _started(_row(data[data.rfind(b"\n", 0, at) + 1 : stop if stop >= 0 else len(data)]))
        if started in WORKFLOWS:
            return started
        end = at
    return None


def _started(row: dict[str, Any]) -> str | None:
    """The `/sy:` skill `row` itself starts; a tool result that quotes another transcript starts none."""
    content = (row.get("message") or {}).get("content")
    blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content or []
    for block in blocks:
        if block.get("type") == "tool_use" and block.get("name") == "Skill":
            return str((block.get("input") or {}).get("skill") or "").removeprefix("sy:")
        typed = _TYPED.match(block["text"]) if block.get("type") == "text" and row.get("type") == "user" else None
        if typed:
            return typed.group(1)
    return None


def _in_workflow(event: dict[str, Any]) -> bool:
    if str(event.get("agent_type") or "").startswith("sy:"):
        return True
    return workflow(Path(str(event.get("transcript_path") or ""))) is not None


def _asked_or_headless(transcript: Path) -> bool:
    """Whether the turn just ended already used `AskUserQuestion`, or runs where nobody can answer one."""
    for line in reversed(transcript.read_bytes().splitlines()):
        row = _row(line)
        if str(row.get("entrypoint") or "").startswith("sdk"):
            return True
        content = (row.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []
        if any(b.get("type") == "tool_use" and b.get("name") == ASK_TOOL for b in blocks):
            return True
        prompt = isinstance(content, str) or any(b.get("type") == "text" for b in blocks)
        if row.get("type") == "user" and prompt and not row.get("isMeta"):
            return False
    return False


def _transcripts(event: dict[str, Any]) -> list[Path]:
    """The transcripts that show what the caller did before: the session's, and a subagent's own."""
    session = Path(str(event.get("transcript_path") or ""))
    agent = event.get("agent_id")
    own = [session.with_suffix("") / "subagents" / f"agent-{agent}.jsonl"] if agent else []
    return [path for path in (*own, session) if path.is_file()]


def _calls(transcripts: list[Path], needle: str) -> Iterator[dict[str, Any]]:
    """The input of each earlier tool call whose transcript line contains `needle`."""
    for path in transcripts:
        for line in path.read_bytes().splitlines():
            if needle.encode() not in line or b'"tool_use"' not in line:
                continue
            content = (_row(line).get("message") or {}).get("content")
            for block in content if isinstance(content, list) else []:
                if block.get("type") == "tool_use":
                    yield block.get("input") or {}


def _row(line: bytes) -> dict[str, Any]:
    try:
        row = json.loads(line)
    except ValueError:
        return {}  # a line still being written
    return row if isinstance(row, dict) else {}


def _unquoted(command: str) -> str:
    return _SHELL_QUOTED.sub("''", _HEREDOC.sub("", command))


def _pending(event: dict[str, Any]) -> Path:
    return PENDING_ROOT / re.sub(r"[^A-Za-z0-9_-]", "_", str(event.get("session_id") or "unknown")[:100])


def _record(what: str, event: dict[str, Any]) -> None:
    from .. import problems  # startup time: most calls warn about nothing

    problems.record(
        f"advisory: {what}",
        str(event.get("agent_type") or "main session"),
        str(event.get("session_id") or ""),
        once=True,
    )

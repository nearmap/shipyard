#!/usr/bin/env python3
"""PreToolUse guard for the review agents.

Reads Claude Code hook JSON on stdin and denies obvious mutation on two sides: the local
checkout (filesystem verbs and mutating `git` subcommands) and the remote (`gh`
subcommands that write, and `curl`/`wget` carrying a mutating method or a request body).
This is a backstop, not a shell sandbox: the review prompts still require read-only work.

Both sides are deny-lists, so an unrecognised command is allowed. That direction is
deliberate for an agent whose job is reading: a missed write shape is a gap, but a wrongly
denied read breaks the review outright. The remote leg denies both a named mutating method
and a field flag with no explicit method (gh's own docs call that an implicit POST); every
`gh api graphql` call is exempted from that second check, because the plugin's own PR flows
run through that shape (`skills/pr/SKILL.md`) and review threads are enumerated through it.

The threat model is an honest mistake, not an attacker: a review agent reaching for a
write has misread its brief, it is not trying to get past this file. So the deny-lists
cover writes spelled the natural way, and adversarial spellings are out of scope and stay
out -- a separator hidden inside a quoted value, a curl short flag bundled or glued past
a flag-name match (`-sXPOST`, `-d@body.json`), interpreter indirection (`bash -c`,
`python -c`) whose argument nothing here reads, and a mutation query carried by the exempt
`gh api graphql` shape, whose body nothing here inspects. Catching those means reimplementing
bash's quoting and curl's option parsing in this module, and every attempt at it here has cost
more real false denies and fail-open holes than the shapes it closed. A bypass of that
kind is an accepted limit of a backstop, not a defect to file against this module.

Runs as a single plugin-level PreToolUse hook for every agent, so it selects its mode
from the event's agent_type (`sy:gate` or a project install's bare `gate`, per `actor.py`) and fails
open — allowing the tool — for any agent that is not a review agent, so build agents
can still mutate. An explicit argv naming a review mode, or `self-test`, still forces
that mode.

The write sandbox the `SANDBOX_WRITE_MODES` subset gets is the repository's own scratch
directory, resolved exactly as the `scratch_dir` MCP tool resolves it (see `scratch_root`).
Resolving it and `retro_root()` are the only things this script asks of the config resolver, and a
resolution it cannot make fails closed. The `RETRO_WRITE_MODES` readers may write only their own output
file shape under `retro_root()`. Every other review mode is purely read-only.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shlex
import sys

from sy_tools.guards.actor import event_agent

REVIEW_MODES = {
    "gate",
    "gate-triage",
    "trace",
    "spec-gate",
    "debate",
    "seam",
    "hunt",
    "repo-standards",
    "repo-review",
    "sweep",
    "img-inspector",
    "debater",
    "explain-author",
    "session-read",
    "comment-tag",
}
# The subset that may write into the resolved scratch root. Everything in REVIEW_MODES but not here is
# read-only; anything here but not in REVIEW_MODES would be unguarded entirely, which `_self_test` pins.
SANDBOX_WRITE_MODES = {
    "gate",
    "gate-triage",
    "trace",
    "spec-gate",
    "debate",
    "seam",
    "hunt",
    "repo-standards",
    "repo-review",
    "explain-author",
}
# The retro readers: each may write only its own output file shape under `retro_root()`, and nothing from Bash.
RETRO_WRITE_MODES = {"session-read", "comment-tag"}
RETRO_WRITE_SHAPES = {"session-read": "*/facets/facets-*.json", "comment-tag": "*/comments/tags-*.json"}
# The agents this guard deliberately leaves unguarded: they build, so they must mutate the checkout.
BUILD_AGENTS = frozenset({"ship-build", "ship-gate", "ship-start", "slice"})
WRAPPERS = {"sudo", "env", "nice", "ionice", "nohup", "time", "timeout", "stdbuf", "xargs", "command"}
MUTATING_COMMANDS = {
    "rm",
    "mv",
    "cp",
    "install",
    "truncate",
    "touch",
    "dd",
    "rsync",
    "ln",
    "mkfifo",
    "shred",
    "chmod",
    "chown",
}
MUTATING_GIT = {
    "checkout",
    "switch",
    "reset",
    "clean",
    "add",
    "commit",
    "cherry-pick",
    "rebase",
    "merge",
    "push",
    "pull",
    "restore",
    "stash",
    "apply",
    "am",
    "branch",
    "tag",
    "worktree",
    "rm",
    "mv",
    "revert",
    "update-ref",
    "filter-branch",
}
GIT_LISTING_WORDS = {"worktree": {"list"}, "stash": {"list", "show"}}
GIT_LIST_MODE_FLAGS = {"-l", "--list", "--contains", "--no-contains", "--merged", "--no-merged", "--points-at"}
"""The `git tag` and `git branch` flags that make an operand a pattern or commit to list by, not a ref to create."""
_GIT_LISTING_FLAG = re.compile(
    r"-a|--all|-r|--remotes|-vv?|--verbose|--show-current|-n\d*|--(?:sort|format)=.*|--(?:no-)?column", re.S
)
MUTATING_GH = {
    "pr": {
        "merge",
        "close",
        "create",
        "edit",
        "ready",
        "comment",
        "review",
        "reopen",
        "lock",
        "unlock",
        "revert",
        "update-branch",
    },
    "release": {"create", "edit", "delete", "delete-asset", "upload"},
}
# Issue-level subcommands are deliberately absent, not overlooked: naming them here would put
# tracker-native vocabulary in a core module, which the seam rule forbids.
# They stay reachable, and the `gh api` method leg below still covers the same writes over REST.
MUTATING_HTTP_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
# Per command, because the same short flag means different things: `-d` is a request body to curl and
# `--debug` to wget, so one shared set would deny a plain wget read.
REMOTE_BODY_FLAGS = {
    "curl": {
        "-d",
        "--data",
        "--data-raw",
        "--data-binary",
        "--data-ascii",
        "--data-urlencode",
        "-F",
        "--form",
        "-T",
        "--upload-file",
    },
    "wget": {"--post-data", "--post-file", "--body-data", "--body-file"},
}
REMOTE_METHOD_FLAGS = {"curl": ("-X", "--request"), "wget": ("--method",)}
# `gh api` field flags. Per gh's own documentation the request method "is GET normally and POST if any
# parameters were added", so one of these with no explicit method is a write however it reads.
GH_API_FIELD_FLAGS = ("-f", "--raw-field", "-F", "--field", "--input")
# `gh` flags taking a separate value, skipped when locating the subcommand so that
# `gh -R owner/repo pr merge` is read as `pr merge` rather than as the repo argument. `gh api`'s own
# value-taking flags are here too, the field flags included: without them `gh api -H 'Accept: x' graphql`
# or `gh api -f query=x graphql` reads the flag's value as the endpoint, and the graphql exemption below
# -- which is positional -- denies a legitimate read.
#
# The skip is unconditional across every `gh` subcommand, not just `api`: a field flag written before its
# own subcommand (`gh pr -f merge 32`, `gh release --input create v1` -- not a spelling `gh --help` teaches)
# leaves the subcommand word sitting in the flag's value slot, so the two-token skip consumes it and the
# call reaches `MUTATING_GH` as an unrecognised shape, which fails open (a third token restores it, e.g.
# `gh pr -f x=1 merge 32` still denies). Accepted, same direction as this module's other documented
# bypasses.
_GH_VALUE_FLAGS = {
    "-R",
    "--repo",
    "--hostname",
    "-H",
    "--header",
    "-q",
    "--jq",
    "-t",
    "--template",
    "--cache",
    "-p",
    "--preview",
    *GH_API_FIELD_FLAGS,
}

_ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\+?=.*")
"""A leading `NAME=VALUE` or `NAME+=VALUE` assignment prefix, which names no command to check.

`+=` is here because this file once carried a narrower pattern: both bash and zsh run
`NAME+=VALUE cmd` as an assignment prefix (verified live in both, while `-=`/`*=`/`/=` are not
assignment syntax to either), so the walk below stopped on `FOO+=bar`, read *that* as the command,
matched it against nothing, and allowed whatever followed --
`FOO+=bar rm -rf src` and `FOO+=bar git commit -m x` both went through this guard untouched
(verified before the fix). A missed assignment prefix disarms the mutation check entirely rather
than narrowing it, which is why it is worth fixing here rather than deferring with this file's other
known gaps: this hook gates every review agent."""


_REDIRECT = re.compile(r"(?:^|\s)(?:\d*>>?[&|]?|&>>?)(?:\s*[`)]*[^\s;&|)`]+)?")
"""A redirect and its target, taken out of a segment before its operands are read."""
_UNRESOLVED = "the repository scratch root could not be resolved, so no write is allowed; put the output in your report"
_ADVISED = re.compile(r"\bsleep |\bgh (?:pr|api) ")
"""The commands `advisories.bash_warning` may have something to say about."""
_STREAM_EDITOR = re.compile(r"\b(?:sed(?=\s)|perl(?=\s+-))")
_QUOTED = r"""'[^']*'|"(?:\\.|[^"\\])*"|\\."""
"""A quoted string or an escaped character, stepped over whole."""
_QUOTED_PART = re.compile(_QUOTED, re.S)
_EDITOR_WORDS = re.compile(rf"""(?:{_QUOTED}|[<>]&|&>|[^;&|\n'"\\])*""", re.S)
"""The words of a call, from its end: a separator inside quotes, as in `'s/(a|b)/c/'`, does not end them."""
_SUBSTITUTION = re.compile(rf"({_QUOTED})|`(?:\\.|[^`\\])*`|\$\([^()]*\)", re.S)
"""A command substitution outside quotes with none inside it, or the quoted part (group 1) to step over."""
_IN_PLACE = {
    "sed": re.compile(r"-[bEnrsuz]*i.*|--in-place(?:=.*)?", re.S),
    "perl": re.compile(r"-[0-7aCDFglnpsSOEtTuUwWX]*i.*", re.S),
}
"""The in-place flag, bundled or not, with any backup suffix: `-i`, `-i.bak`, `-ni`, `-Ei`, `-0pi`."""


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def scratch_root() -> Path | None:
    """The sandbox-write modes' writable root, or None when it cannot be resolved.

    Exactly what the `scratch_dir` MCP tool returns for `repo=true`: `repo_scratch_dir()` from `repo_root()`,
    never from the event's cwd. Resolving from the cwd let guard and tool key on different checkouts whenever
    a session's cwd and `CLAUDE_PROJECT_DIR` named different repositories, so the guard denied every write
    into the directory the tool had just handed the agent.

    None means the root could not be resolved at all, and every caller treats it as deny: a guard
    that cannot say where the sandbox is must not grant a write into it. `SystemExit` is caught
    explicitly because it is no `Exception` subclass and so would escape the catch below; the
    `ConfigError` that is how `sy_tools.config` refuses lands there.
    """
    try:
        from sy_tools import config as sy_config

        return sy_config.repo_scratch_dir()
    except (SystemExit, Exception):
        return None


def retro_root() -> Path | None:
    """The retro reader modes' writable root, `<scratch.dir>/retro`, or None when it cannot be resolved.

    Keyed on `scratch.dir` rather than the repository scratch directory because a retro run spans repositories
    and may start outside a git checkout. None denies, as it does for `scratch_root`.
    """
    try:
        from sy_tools import config as sy_config

        return Path(str(sy_config.get("scratch.dir"))) / "retro"
    except (SystemExit, Exception):
        return None


def under_scratch(path: str, cwd: str, root: Path | None) -> bool:
    if root is None:
        return False
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = Path(cwd) / candidate
    try:
        candidate = candidate.resolve(strict=False)
        scratch = root.resolve(strict=False)
        return candidate == scratch or scratch in candidate.parents
    except OSError:
        return False


def decision(mode: str, tool: str, args: dict, cwd: str) -> str | None:
    """Return a deny reason, or None to allow."""
    root = scratch_root()
    if tool in {"Write", "Edit", "MultiEdit", "NotebookEdit"}:
        path = args.get("file_path") or args.get("path") or args.get("notebook_path") or ""
        if mode in SANDBOX_WRITE_MODES and path and under_scratch(path, cwd, root):
            return None
        if mode in RETRO_WRITE_MODES and path and _is_retro_output(mode, path, cwd):
            return None
        return f"{mode} review: {_write_reason(mode, path, path, root)}"
    if tool != "Bash":
        return None
    return _classify_bash(str(args.get("command", "")), mode, cwd, root)


def main() -> None:
    arg = sys.argv[1] if len(sys.argv) > 1 else None
    if arg == "self-test":
        _self_test()
        print("review_guard self-test passed")
        return
    try:
        event = json.load(sys.stdin)
    except json.JSONDecodeError:
        return
    if not isinstance(event, dict):
        return
    mode = arg if arg in REVIEW_MODES else _mode_from_event(event)
    tool, tool_input = event.get("tool_name", ""), event.get("tool_input") or {}
    # fail open: the guard restricts only review agents, never the build agents
    reason = decision(mode, tool, tool_input, event.get("cwd") or os.getcwd()) if mode in REVIEW_MODES else None
    if reason:
        deny(reason)
    elif tool == "Bash" and isinstance(tool_input, dict) and _ADVISED.search(str(tool_input.get("command"))):
        _advise(event)


def _advise(event: dict) -> None:
    from . import advisories  # startup time: this process runs on every Bash call and every edit

    warning, fault = advisories.safely(advisories.bash_warning, event)
    if warning:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "additionalContext": warning}}))
    elif fault:
        print(json.dumps({"systemMessage": fault}))


def _mode_from_event(event: dict) -> str | None:
    name = event_agent(event)
    return name if name in REVIEW_MODES else None


def _is_retro_output(mode: str, path: str, cwd: str) -> bool:
    resolved = (Path(cwd) / path).resolve(strict=False)
    return under_scratch(path, cwd, retro_root()) and resolved.match(RETRO_WRITE_SHAPES[mode])


def _write_reason(mode: str, target: str, spelled: str, root: Path | None) -> str:
    """Why `mode` may not write `target`, and the form of the same write this guard allows it.

    `spelled` is the write as the call has it: a redirect with its operator, or the path a write tool was given.
    """
    if mode in RETRO_WRITE_MODES:
        retro = retro_root()
        if retro is None:
            return "the retro root could not be resolved, so no write is allowed; put the output in your report"
        return f"write only your one output file, `{RETRO_WRITE_SHAPES[mode]}` under {retro}, with the `Write` tool"
    if mode not in SANDBOX_WRITE_MODES:
        return "this agent writes no files; pipe the output to the next command, or put it in your report"
    if root is None:
        return _UNRESOLVED
    if "$" in spelled or "`" in spelled:
        return f"the guard does not expand `$` or a backtick in a write target; write the path out in full under {root}"
    if not Path(target).is_absolute():
        in_code = (
            "; if that `>` is inside code, put the code in a file with the `Write` tool, then run the file"
            if ">" in spelled
            else ""
        )
        return f"the write target `{target}` is relative; write the path out in full under {root}{in_code}"
    return (
        f"`{target}` is not under {root}; write there, and if your brief named another folder, return the path you used"
    )


def _command_reason(cmd: str, mode: str, root: Path | None) -> str:
    reason = f"{cmd} mutates files"
    if mode not in SANDBOX_WRITE_MODES:
        return reason
    if root is None:
        return f"{reason}; {_UNRESOLVED}"
    if cmd == "rm":
        return f"{reason}; run plain `rm` with every operand written out in full, inside {root}"
    return (
        f"{reason}; create a file with the `Write` tool, or extract a tree with "
        f"`git archive <sha> | tar -x -C <path>`, either one under {root}"
    )


def _classify_bash(command: str, mode: str, cwd: str, root: Path | None) -> str | None:
    if _edits_in_place(command):
        allowed = f"; change a file under {root} with the `Edit` tool" if mode in SANDBOX_WRITE_MODES and root else ""
        return f"{mode} review: in-place edit mutates files{allowed}"
    for segment in re.split(r"[;&|\n]+", command):
        if mode in SANDBOX_WRITE_MODES and _removes_only_inside(segment, cwd, root):
            continue
        reason = _segment_reason(segment, mode, root)
        if reason:
            return f"{mode} review: {reason}"
    # Shell redirection is allowed to /dev/null, and for a sandbox-write mode to the resolved sandbox root.
    # `)`/backtick can open *or* close the target: `$(cmd 2>/dev/null)` and `` `cmd 2>/dev/null` `` both
    # close on one, and a leading `` `mktemp` `` opens on one -- so both ends are consumed outside the
    # captured class rather than trimmed off it after the fact. A trailer *inside* the target survives
    # (`"$(... 2>/dev/null)/suffix"`), so the class still excludes `)`/backtick, not just skips leading ones.
    for match in re.finditer(r"(?:^|\s)(\d*>>?[&|]?|&>>?|\btee\s+(?:-a\s+)?)\s*[`)]*([^\s;&|)`]+)", command):
        operator, target = match[1], match[2].strip("\"'")
        # Only `>&`/`2>&` *plus* a bare-digit target is fd duplication; `2>1` writes a file named `1`,
        # and `>& out` writes a file named `out`. The `[&|]` also covers `>|`/`n>|` clobber-override and
        # the `2>&-` fd-close form.
        if target == "/dev/null" or (operator.endswith("&") and (target.isdigit() or target == "-")):
            continue
        if mode in SANDBOX_WRITE_MODES and under_scratch(target, cwd, root):
            continue
        return f"{mode} review: {_write_reason(mode, target, match[0], root)}"
    return None


def _edits_in_place(command: str) -> bool:
    """Whether a `sed` or `perl` call carries its in-place flag among its own words, up to the end of its segment."""
    # A separator inside a command substitution ends no segment, so each one becomes a plain word, innermost first.
    while not _names_in_place(command):
        outer = _SUBSTITUTION.sub(lambda part: part[1] or "_", command)
        if outer == command:
            return False
        command = outer
    return True


def _names_in_place(command: str) -> bool:
    """Whether a `sed` or `perl` call in `command`, read as it stands, has its in-place flag."""
    read: set[int] = set()
    for call in _STREAM_EDITOR.finditer(command):
        tool = call[0]
        # An earlier call of this editor ends with these words. One inside its quotes is still read, from its own start.
        if call.start() in read:
            continue
        words = _EDITOR_WORDS.match(command, call.end())
        assert words is not None  # the pattern matches the empty string
        if any(_IN_PLACE[tool].fullmatch(word) for word in _tokens(words[0])):
            return True
        bare = _QUOTED_PART.sub(lambda part: "\0" * len(part[0]), words[0])
        # Only the same editor's: the flags of the other one have not been looked for in these words.
        read |= {call.end() + later.start() for later in _STREAM_EDITOR.finditer(bare) if later[0] == tool}
    return False


def _segment_reason(segment: str, mode: str, root: Path | None) -> str | None:
    tokens = _tokens(segment)
    i = 0
    while i < len(tokens):
        tok = tokens[i]
        base = tok.lstrip("\\").rsplit("/", 1)[-1]
        if _ASSIGNMENT.fullmatch(tok) or base in WRAPPERS or base.startswith("-") or re.fullmatch(r"\d+[smhd]?", base):
            i += 1
            continue
        break
    else:
        return None
    cmd = tokens[i].lstrip("\\").rsplit("/", 1)[-1]
    rest = tokens[i + 1 :]
    if cmd in MUTATING_COMMANDS:
        return _command_reason(cmd, mode, root)
    if cmd == "git":
        words = _git_words(rest)
        if words and words[0] in MUTATING_GIT and not _lists_only(segment, i):
            return f"git {words[0]} mutates the checkout or git state"
    if cmd in REMOTE_BODY_FLAGS or cmd == "gh":
        return _remote_reason(cmd, rest)
    if cmd == "find":
        if "-delete" in rest:
            return "find -delete mutates files"
        for flag in ("-exec", "-execdir", "-ok", "-okdir"):
            if flag in rest and flag != rest[-1]:
                exe = rest[rest.index(flag) + 1].lstrip("\\").rsplit("/", 1)[-1]
                if exe in MUTATING_COMMANDS or exe == "git":
                    return f"find {flag} {exe} mutates files"
    return None


def _remote_reason(cmd: str, rest: list[str]) -> str | None:
    """A deny reason for a remote-side mutation, or None to allow.

    A deny-list: an unrecognised remote command, subcommand or flag is allowed. Reads are the reviewer's
    whole job, so a shape this does not recognise fails open rather than breaking one.
    """
    if cmd == "gh":
        words = _gh_words(rest)
        group = words[0] if words else None
        if group == "api":
            # On the named method, plus the implicit POST a field flag makes of an unmethoded call.
            # The exemption keys on the literal `gh api graphql` shape and never reads the query, so it
            # covers reads and writes alike: the plugin's own PR flows use this shape and some of them
            # mutate (`skills/pr/SKILL.md`'s `requestReviews`). An uninspected mutation query is therefore
            # an accepted gap, on the terms the module docstring's threat model sets out.
            method = _flag_value(rest, ("-X", "--method"))
            if method is not None and method.upper() != "GET":
                return f"gh api names method {method.upper()}, which writes to the remote"
            if method is None and words[1:2] != ["graphql"] and _flag_value(rest, GH_API_FIELD_FLAGS) is not None:
                return (
                    "gh api with a field flag and no --method is a POST, which writes to the remote; "
                    "name --method GET for a read"
                )
            return None
        sub = words[1] if len(words) > 1 else None
        if group in MUTATING_GH and sub in MUTATING_GH[group]:
            return f"gh {group} {sub} writes to the remote; a review reports, it never changes what it reviews"
        return None
    method = _flag_value(rest, REMOTE_METHOD_FLAGS[cmd])
    if method is not None and method.upper() in MUTATING_HTTP_METHODS:
        return f"{cmd} names method {method.upper()}, which writes to the remote"
    for tok in rest:
        # Also split on a space: `curl "-d hello"` is one shell word, and the flag is only its first.
        flag = tok.split("=", 1)[0].split(" ", 1)[0]
        if flag in REMOTE_BODY_FLAGS[cmd]:
            return f"{cmd} {flag} sends a request body, which writes to the remote"
    return None


def _removes_only_inside(segment: str, cwd: str, root: Path | None) -> bool:
    """An `rm` whose every operand is strictly inside the sandbox root: how a sandbox mode clears build outputs."""
    tokens = _tokens(_REDIRECT.sub(" ", segment))
    operands = [t for t in tokens[1:] if not t.startswith("-")]
    return (
        root is not None
        and bool(operands)
        and tokens[0] == "rm"
        and all(under_scratch(o, cwd, root) and (Path(cwd) / o).resolve() != root.resolve() for o in operands)
    )


def _tokens(segment: str) -> list[str]:
    """A segment's words, quote-aware, falling back to a whitespace split when the quoting is unbalanced."""
    try:
        # Quoted spaces are one word to the shell: unsplit, `gh api -H "Accept: x" graphql` read `x` as the
        # endpoint and denied a legitimate GraphQL read (verified before the fix).
        return shlex.split(segment)
    except ValueError:
        return [t.strip("\"'") for t in segment.split()]


def _gh_words(rest: list[str]) -> list[str]:
    """`gh`'s positional words, with global flags and their values stepped over."""
    words: list[str] = []
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in _GH_VALUE_FLAGS:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        words.append(tok)
        i += 1
    return words


def _flag_value(rest: list[str], flags: tuple[str, ...]) -> str | None:
    """The value of the first of `flags` present, across the `-X V`, `-XV` and `--flag=V` spellings."""
    for i, tok in enumerate(rest):
        for flag in flags:
            if tok == flag:
                return rest[i + 1] if i + 1 < len(rest) else ""
            if tok.startswith(f"{flag}="):
                return tok[len(flag) + 1 :]
            # `-XPOST`: a short flag with its value glued on, which curl and gh both accept.
            if len(flag) == 2 and tok.startswith(flag) and len(tok) > 2:
                return tok[2:]
    return None


def _lists_only(segment: str, git: int) -> bool:
    """Whether the `git` call at word `git` of `segment` is a form that only lists worktrees, stashes, tags or branches.

    A `tag` or `branch` operand names a ref to create unless a list-mode flag is present. One may be missing when a
    separator inside quotes ended the segment early, which leaves its quotes unbalanced: that needs the flag too.
    """
    words = _tokens(_REDIRECT.sub(" ", segment))
    if any(w.endswith("xargs") for w in words[:git]):
        return False
    sub, *args = _git_words(words[git + 1 :]) or [""]
    if sub in GIT_LISTING_WORDS:
        return bool(args) and args[0] in GIT_LISTING_WORDS[sub]
    if sub not in {"tag", "branch"}:
        return False
    flags = [a for a in args if a.startswith("-")]
    if not all(f in GIT_LIST_MODE_FLAGS or _GIT_LISTING_FLAG.fullmatch(f) for f in flags):
        return False
    return any(f in GIT_LIST_MODE_FLAGS for f in flags) or (flags == args and _balanced(segment))


def _balanced(segment: str) -> bool:
    try:
        shlex.split(segment)
    except ValueError:
        return False
    return True


def _git_words(rest: list[str]) -> list[str]:
    """The subcommand and what follows it, with git's own global flags stepped over."""
    i = 0
    while i < len(rest):
        tok = rest[i]
        if tok in {"-C", "-c"}:
            i += 2
            continue
        if tok.startswith("-"):
            i += 1
            continue
        return rest[i:]
    return []


def _self_test() -> None:
    """Containment is asserted against a temporary sandbox root swapped in for the resolved one.

    The root is monkeypatched and restored rather than resolved, so the cases assert this guard's own
    logic and not whatever `scratch.dir` this checkout happens to configure — and so the
    unresolvable-root case is reachable at all.
    """
    import tempfile

    # A mode granted the sandbox but absent from REVIEW_MODES is never dispatched to `decision` at all: the
    # guard fails open on it and the grant silently becomes unrestricted write. Asserted, not assumed,
    # because the two sets are edited independently and only one of them is what `main` gates on.
    assert SANDBOX_WRITE_MODES <= REVIEW_MODES, (
        f"{sorted(SANDBOX_WRITE_MODES - REVIEW_MODES)} may write the sandbox but is not guarded at all"
    )
    assert RETRO_WRITE_MODES <= REVIEW_MODES, f"{sorted(RETRO_WRITE_MODES - REVIEW_MODES)} is not guarded at all"
    assert not RETRO_WRITE_MODES & SANDBOX_WRITE_MODES, "a retro reader must not get Bash writes into the sandbox"
    assert set(RETRO_WRITE_SHAPES) == RETRO_WRITE_MODES, "every retro reader needs exactly one output shape"

    original = globals()["scratch_root"]
    original_retro = globals()["retro_root"]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "scratch" / "logical-repo"
        root.mkdir(parents=True)
        outside = Path(tmp) / "outside"
        outside.mkdir()
        (root / "link").symlink_to(outside, target_is_directory=True)
        retro = Path(tmp) / "scratch" / "retro"
        globals()["scratch_root"] = lambda: root
        globals()["retro_root"] = lambda: retro
        try:
            _run_cases(root)
            _run_retro_cases(retro, root)
            _run_remote_cases()
            globals()["retro_root"] = lambda: None
            for mode in sorted(RETRO_WRITE_MODES):
                tool_input = {"file_path": str(retro / "run" / "facets" / "facets-1.json")}
                assert decision(mode, "Write", tool_input, cwd="/repo") is not None, (
                    f"an unresolvable retro root must deny {mode} Write, never allow it"
                )
            globals()["scratch_root"] = lambda: None
            for mode in sorted(SANDBOX_WRITE_MODES):
                for tool, tool_input in (
                    ("Write", {"file_path": str(root / "repro.py")}),
                    ("Bash", {"command": f"echo data > {root / 'out.txt'}"}),
                ):
                    assert decision(mode, tool, tool_input, cwd="/repo") is not None, (
                        f"an unresolvable sandbox root must deny {mode} {tool}, never allow it"
                    )
        finally:
            globals()["scratch_root"] = original
            globals()["retro_root"] = original_retro


def _run_remote_cases() -> None:
    """The remote leg, both directions, for every review mode -- new modes included automatically.

    The allowed half is the load-bearing half: this is a deny-list guarding an agent whose entire job is
    reading, so a case that wrongly denies a read is a worse defect than one that misses a write.
    """
    deny = [
        "gh pr merge 32 --squash",
        "gh pr close 32",
        "gh pr edit 32 --body x",
        "gh pr ready 32",
        "gh pr comment 32 --body-file report.md",
        "gh pr review 32 --approve",
        "gh pr reopen 32",
        "gh pr create --title x --body y",
        "gh pr lock 32",
        "gh pr unlock 32",
        "gh pr revert 32",
        "gh pr update-branch 32",
        "gh release create v1",
        "gh release delete-asset v1.0.0 asset.zip",
        "gh api -X POST repos/o/r/issues/1/comments",
        "gh api --method DELETE repos/o/r/issues/1",
        "gh api -XPATCH repos/o/r/pulls/comments/1",
        "gh api --method=PUT repos/o/r/x",
        # No method named, but a field flag makes each one a POST: a REST approval and a REST comment.
        "gh api repos/o/r/pulls/32/reviews -f event=APPROVE -f body=lgtm",
        "gh api repos/o/r/issues/1/comments -f body=x",
        # A global flag with its own value must not be mistaken for the subcommand.
        "gh -R nearmap/shipyard pr merge 32",
        "curl -X POST https://example.test/x",
        "curl --request PUT https://example.test/x",
        "curl -XDELETE https://example.test/x",
        "curl -d @body.json https://example.test/x",
        "curl --data-binary @body.json https://example.test/x",
        "curl -F k=v https://example.test/x",
        "curl -T upload.txt https://example.test/x",
        "curl --data-urlencode k=v https://example.test/x",
        # A short flag quoted together with its value is one shell word, so the flag is only its first part.
        'curl "-d hello" https://example.test/x',
        "curl '-F k=v' https://example.test/x",
        "wget --post-data=x https://example.test/x",
        "wget --method=DELETE https://example.test/x",
    ]
    allow = [
        "gh pr view 32",
        "gh pr diff 32",
        "gh pr checks 32",
        "gh pr list --state open",
        "gh run view 12345 --log-failed",
        # No method named at all, so nothing to deny on -- and `graphql`, which is exempt by shape.
        "gh api repos/o/r/pulls/32/comments",
        "gh api graphql -f query=query{viewer{login}}",
        # A value-taking flag before `graphql` must not shift it out of the position the exemption reads.
        'gh api -H "Accept: application/vnd.v3+json" graphql -f query=query{viewer{login}}',
        "gh api --jq .data graphql -f query=query{viewer{login}}",
        # A field flag before the endpoint is valid gh syntax, and its value must be stepped over too:
        # unskipped, `query=x` reads as the endpoint and pushes `graphql` past the exemption's position.
        "gh api -f query=x graphql",
        "gh api -F query=x graphql",
        "gh api --input body.json graphql",
        "gh api -X GET repos/o/r",
        "gh api --method GET repos/o/r",
        "gh api repos/o/r/pulls/32",
        "gh api repos/o/r/pulls/32 --method GET -f foo=bar",
        "curl https://example.test/x",
        "curl -s -L https://example.test/x",
        "curl -X GET https://example.test/x",
        "wget https://example.test/x",
        # `-d` is a request body to curl and `--debug` to wget; a shared flag set would deny this read.
        "wget -d https://example.test/x",
    ]
    for mode in sorted(REVIEW_MODES):
        for command, want_deny in [(c, True) for c in deny] + [(c, False) for c in allow]:
            got = decision(mode, "Bash", {"command": command}, cwd="/repo")
            assert (got is not None) == want_deny, (
                f"{mode} remote: {command!r} -> {got!r} (wanted {'deny' if want_deny else 'allow'})"
            )


def _run_retro_cases(retro: Path, root: Path) -> None:
    run = retro / "2026-11-01_2026-11-30"
    cases = [
        ("session-read", "Write", {"file_path": str(run / "facets" / "facets-3.json")}, False),
        ("comment-tag", "Write", {"file_path": str(run / "comments" / "tags-o__n-1.json")}, False),
        ("session-read", "Write", {"file_path": str(run / "discovery.json")}, True),
        ("session-read", "Write", {"file_path": str(run / "comments" / "tags-o__n-1.json")}, True),
        ("comment-tag", "Write", {"file_path": str(run / "facets" / "facets-3.json")}, True),
        ("session-read", "Write", {"file_path": str(root / "facets" / "facets-3.json")}, True),
        ("session-read", "Write", {"file_path": "/tmp/facets/facets-3.json"}, True),
        ("comment-tag", "Write", {"file_path": "comments/tags-o__n-1.json"}, True),
        ("session-read", "Bash", {"command": f"echo x > {run / 'facets' / 'facets-3.json'}"}, True),
        ("comment-tag", "Bash", {"command": f"rm {run / 'comments' / 'tags-o__n-1.json'}"}, True),
        ("session-read", "Bash", {"command": f"wc -l {run / 'digests' / 's.txt'}"}, False),
    ]
    for mode, tool, tool_input, want_deny in cases:
        got = decision(mode, tool, tool_input, cwd="/repo")
        assert (got is not None) == want_deny, f"{mode} {tool} {tool_input!r} -> {got!r}"


def _run_cases(root: Path) -> None:
    cases = [
        # Containment for every sandbox-write mode, generated from the set rather than hand-written for
        # whichever modes happened to hold the grant when these cases were written.
        *[
            case
            for mode in sorted(SANDBOX_WRITE_MODES)
            for case in (
                (mode, "Write", {"file_path": str(root / "repro.py")}, False),
                (mode, "Write", {"file_path": str(root / ".." / "elsewhere" / "a.py")}, True),
                (mode, "Write", {"file_path": "src/a.py"}, True),
                (mode, "Bash", {"command": f"echo data > {root / 'out.txt'}"}, False),
                (mode, "Bash", {"command": "echo data > /tmp/out.txt"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / 'build' / 'target'}"}, False),
                (mode, "Bash", {"command": f"rm -rf {root}"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / 'build'} src"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / 'build'} > /dev/null"}, False),
                (mode, "Bash", {"command": f"rm -rf {root / 'build'} >/dev/null 2>&1"}, False),
                (mode, "Bash", {"command": f"rm -rf {root / 'build'} > src/out.txt"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / 'build'} '>' src"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / '..' / 'other'}"}, True),
                (mode, "Bash", {"command": f"rm -rf {root / 'link'}"}, True),
            )
        ],
        # Shapes the generated set does not model: a nested path, a symlink pointing out of the root, and
        # the root itself.
        ("hunt", "Write", {"file_path": str(root / "a" / "b" / "repro.py")}, False),
        ("hunt", "Write", {"file_path": "/tmp/out.txt"}, True),
        ("hunt", "Write", {"file_path": str(root / "link" / "a.py")}, True),
        ("hunt", "Write", {"file_path": str(root)}, False),
        ("hunt", "Bash", {"command": f"echo data > {root / 'link' / 'out.txt'}"}, True),
        ("repo-review", "Bash", {"command": "git commit -m x"}, True),
        ("repo-review", "Bash", {"command": "git rev-parse HEAD"}, False),
        # `sweep` is guarded but ungranted: being in REVIEW_MODES and not SANDBOX_WRITE_MODES has to
        # deny a write *inside* the root too, which is the direction an accidental `in REVIEW_MODES` test
        # at either write site would invert.
        ("sweep", "Write", {"file_path": str(root / "repro.py")}, True),
        ("sweep", "Write", {"file_path": "src/a.py"}, True),
        ("sweep", "Bash", {"command": f"echo data > {root / 'out.txt'}"}, True),
        ("sweep", "Bash", {"command": "rm -rf src"}, True),
        ("sweep", "Bash", {"command": "grep -rn 'foo' skills/"}, False),
        ("gate-triage", "Bash", {"command": "git diff HEAD~1 -- src/"}, False),
        ("gate", "Bash", {"command": "git log --oneline -5"}, False),
        ("gate", "Bash", {"command": "git diff HEAD~1 -- src/"}, False),
        ("gate", "Bash", {"command": "rg -n 'foo' src/"}, False),
        ("gate", "Bash", {"command": "grep -rn 'rm -rf docs' src/"}, False),
        ("gate", "Bash", {"command": "cat notes/copy.txt"}, False),
        ("gate", "Bash", {"command": "pytest tests/ -x > /dev/null"}, False),
        ("gate", "Bash", {"command": "timeout 30 pytest -q"}, False),
        ("gate", "Bash", {"command": "find src -name '*.py' -exec grep -l foo {} +"}, False),
        ("gate", "Bash", {"command": "git commit -m x"}, True),
        # A `;` inside the quoted message splits the segment mid-quote, so this reaches `_tokens` unbalanced
        # and is denied only by its whitespace-split fallback.
        ("gate", "Bash", {"command": 'git commit -m "a; b"'}, True),
        ("gate", "Bash", {"command": "git -C /repo commit -m x"}, True),
        ("gate", "Bash", {"command": "git stash"}, True),
        ("gate", "Bash", {"command": "git apply patch.diff"}, True),
        ("gate", "Bash", {"command": "git worktree add /tmp/x"}, True),
        ("gate", "Bash", {"command": "git checkout main"}, True),
        ("gate", "Bash", {"command": "rm -rf src"}, True),
        ("gate", "Bash", {"command": "sudo rm -rf src"}, True),
        # An assignment prefix names no command, so the walk must step over it and check what follows.
        # Only `NAME=` was recognised, so `NAME+=` -- which both bash and zsh accept -- left the walk
        # holding `FOO+=bar` as the apparent command and let the mutation behind it through.
        ("gate", "Bash", {"command": "FOO=bar rm -rf src"}, True),
        ("gate", "Bash", {"command": "FOO+=bar rm -rf src"}, True),
        ("gate", "Bash", {"command": "FOO+=bar git commit -m x"}, True),
        ("gate", "Bash", {"command": "FOO+=bar sudo rm -rf src"}, True),
        ("gate", "Bash", {"command": "FOO+=bar ls"}, False),
        ("gate", "Bash", {"command": "FOO+=bar git log --oneline -5"}, False),
        ("gate", "Bash", {"command": "xargs rm < list.txt"}, True),
        ("gate", "Bash", {"command": "/bin/rm src/a.py"}, True),
        ("gate", "Bash", {"command": "find . -name '*.pyc' -delete"}, True),
        ("gate", "Bash", {"command": "find . -name x -exec rm {} +"}, True),
        ("gate", "Bash", {"command": "dd if=/dev/zero of=src/a.py"}, True),
        ("gate", "Bash", {"command": "touch src/a.py"}, True),
        ("gate", "Bash", {"command": "echo hi > src/a.py"}, True),
        # Redirection spelled with an fd prefix or `&>`/`>&` is the same write; only the bare `>` was read.
        ("gate", "Bash", {"command": "echo x 2> /etc/o"}, True),
        ("gate", "Bash", {"command": "echo x 1>/etc/o"}, True),
        ("gate", "Bash", {"command": "echo x &> /etc/o"}, True),
        ("gate", "Bash", {"command": "echo x >& /etc/o"}, True),
        ("gate", "Bash", {"command": "echo x 2>> /etc/o"}, True),
        ("gate", "Bash", {"command": "echo x >| /etc/o"}, True),
        ("gate", "Bash", {"command": "echo x 2>| /etc/o"}, True),
        ("gate", "Bash", {"command": "pytest -q 2>&1"}, False),
        ("gate", "Bash", {"command": "pytest -q > /dev/null 2>&1"}, False),
        ("gate", "Bash", {"command": "echo x >&2"}, False),
        ("gate", "Bash", {"command": "echo x 2>&-"}, False),
        # A redirect operator only reads as one after start-of-line or whitespace: widening that prefix to
        # `[\s;&|]` made every `>` inside a quoted alternation look like a write.
        ("gate", "Bash", {"command": "grep -rnoE '2>|&>' sy_tools/"}, False),
        ("gate", "Bash", {"command": "rg -n 'x;>y' src/"}, False),
        ("gate", "Bash", {"command": f"echo x 2> {root / 'err.log'}"}, False),
        # A redirect inside a command substitution ends at the `)` or backtick, not at the next whitespace:
        # a greedy target class captured `/dev/null)` and lost the exemption.
        ("gate", "Bash", {"command": "x=$(command -v gh 2>/dev/null)"}, False),
        ("gate", "Bash", {"command": '[ -n "$(git status --porcelain 2>/dev/null)" ]'}, False),
        ("gate", "Bash", {"command": "x=`git rev-parse HEAD 2>/dev/null`"}, False),
        ("gate", "Bash", {"command": "x=$(cmd 2>/tmp/out.txt)"}, True),
        # A leading backtick on the target -- not just a trailing one -- must still be stripped rather
        # than left in the target class, or the redirect loop never matches and the write is allowed.
        ("gate", "Bash", {"command": "echo pwned > `mktemp`"}, True),
        ("gate", "Bash", {"command": "cat x > `pwd`/out.txt"}, True),
        ("gate", "Bash", {"command": "echo x | tee `mktemp`"}, True),
        ("gate", "Bash", {"command": "pytest -q > `mktemp`"}, True),
        # An interior `)` -- one that closes the substitution but is followed by more target text -- must
        # still be read as a write to that trailing path, not as the end of the target.
        ("gate", "Bash", {"command": 'cat "$(git rev-parse --show-toplevel 2>/dev/null)/pyproject.toml"'}, False),
        ("gate", "Bash", {"command": "cat `git rev-parse --show-toplevel 2>/dev/null`/pyproject.toml"}, False),
        ("gate", "Bash", {"command": "echo x > )/tmp/o"}, True),
        # A quoted separator inside the target defeats the /dev/null exemption -- an accepted bypass
        # (docstring: "a separator hidden inside a quoted value"); closing it should update this case.
        ("gate", "Bash", {"command": 'echo x > "/dev/null)"'}, False),
        ("gate", "Bash", {"command": "echo x | tee src/a.py"}, True),
        ("gate", "Bash", {"command": "cd /tmp && git commit -m x"}, True),
        *[
            ("gate", "Bash", {"command": command}, True)
            for command in (
                "sed -i 's/a/b/' src/a.py",
                "sed -i.bak 's/a/b/' src/a.py",
                "sed -ni '1,5p' src/a.py",
                "sed -Ei 's/a/b/' src/a.py",
                "sed --in-place=.bak 's/a/b/' src/a.py",
                "bash -c 'sed -n 1p f'; sed -i 's/a/b/' g",
                "ls | xargs -I{} sh -c 'sed -n 1p {}'; sed -i 's/a/b/' g",
                "sed -n 1p f # it's here\nsed -i 's/a/b/' g",
                "sed -e 's/a/b/' 2>&1 -i f",
                "perl -gpi -e 's/a/b/' f",
                "perl -CSDpi -e 's/a/b/' f",
                "sed -E 's/(a|b)/c/' -i src/a.py",
                "grep -rl a src | xargs sed -i 's/a/b/'",
                "find src -name '*.py' -exec sed -n -i 1p {} +",
                "bash -c \"sed -i 's/a/b/' src/a.py\"",
                "perl -pi -e 's/a/b/' src/a.py",
                "perl -0pi.bak -e 's/a/b/' src/a.py",
                "perl -i -pe 's/a/b/' src/a.py",
            )
        ],
        *[
            (mode, "Bash", {"command": shape.format(form)}, False)
            for mode in sorted(REVIEW_MODES)
            for shape in ("git {}", "git {} | head -5", "git {} 2>/dev/null", "git -C /repo {}", "git {} 2>&1 | wc -l")
            for form in (
                "worktree list --porcelain",
                "stash list",
                "stash show -p",
                "tag",
                "tag -l 'v1*'",
                "tag -n3 --sort=-creatordate",
                "tag --contains HEAD --no-contains v1",
                "branch -a -vv",
                "branch --show-current",
                "branch -r --merged origin/main",
                "branch --format='%(refname) %(upstream)'",
            )
        ],
        ("gate", "Bash", {"command": "git tag -l --format='a|b'"}, False),
        *[
            ("gate", "Bash", {"command": command}, True)
            for command in (
                "git tag NAME",
                "git tag NAME 2>/dev/null",
                "git tag --sort=refname NAME",
                "git tag --format=X NAME",
                "git tag -d NAME",
                "git branch NAME",
                "git branch -v NAME",
                "git branch -vv NAME",
                "git branch --sort=refname NAME",
                "git branch -D NAME",
                "git branch --list -D NAME",
                "git branch -m OLD NEW",
                "git stash pop",
                "git worktree remove /tmp/x",
                "git tag -l | xargs git tag",
                # The quoted separator ends the segment before the operand that makes these writes.
                "git tag --format='a|b' NAME",
                "git branch --format='a|b' NAME",
            )
        ],
        # A later `i` at a word end is not the in-place flag.
        *[
            ("gate", "Bash", {"command": command}, False)
            for command in (
                "sed -n 1,80p x.py | grep -i y",
                "sed -n 1,5p scripts/a-ci",
                "sed -e 's/x -i y/z/' src/a.py",
                "sed -n 1,5p a.py && rg -i foo src/",
                "perl -ne 'print if /a|b/' src/a.py | grep api",
                "perl -pe 's/api/x/' src/pi",
            )
        ],
    ]
    for mode, tool, tool_input, want_deny in cases:
        got = decision(mode, tool, tool_input, cwd="/repo")
        assert (got is not None) == want_deny, f"{mode} {tool} {tool_input!r} -> {got!r}"


if __name__ == "__main__":
    main()

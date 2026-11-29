---
name: stepaway
description: >-
  Get this session ready to be cleared before you step away for an hour or more: make its resume
  state durable, settle what is in flight, and end with the one command that resumes it. With `all`,
  ask every other local session to do the same. Main session only; never from a `/sy:ship` worker or
  other subagent.
argument-hint: "[all]"
disable-model-invocation: true
---

After an hour idle the prompt cache expires, and the first turn back rewrites the whole context. A fresh session that resumes from durable state costs far less. A skill cannot run `/clear`, so this one makes clearing safe and names the resume command. It applies `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` on demand, whatever the context size.

$ARGUMENTS

## 1. Find what this session drives

Name the one workflow this session is driving and its resume command: an open `/sy:ship` (`ship-state.yaml` in the directory `scratch_dir {"identifier": "<task>"}` reports) resumes with `/sy:ship <task>`; `/sy:mvp` with `/sy:mvp <ticket>`; `/sy:doit` or `/sy:spec` whose plan is posted with `/sy:ship <task>`; a `/sy:spec` still drafting with `/sy:spec <task>`; the other rows of the context-recycle table likewise. With none, the resume is a fresh session.

## 2. Settle what is in flight

List this session's background agents and shells. For each agent or shell doing work, ask via `AskUserQuestion`, per context-recycle.md § When you ask to clear or hand over, with three options:

- "Wait for <x> to return, then clear (Recommended)": nothing runs while the user is away.
- "Leave it running, don't clear": the work continues. Each wake-up after an hour rewrites the whole context, so this costs more. While the user is away, every turn woken by a returning agent or shell updates the durable state from step 4 (ship state; for `/sy:mvp`, a ledger entry when its state changed) and ends with the step 5 line again, so the line the user reads on return is current.
- "Clear now": `/clear` stops background agents. Their uncommitted work stays in the worktree, and the resume adopts it (`${CLAUDE_PLUGIN_ROOT}/skills/ship/references/resume-checks.md` § Adopt in-flight work).

A shell that only waits on an external event can be left: name it.

## 3. Start what needs no answer

With a ship open, dispatch in the background whatever does not depend on the user, per `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract: a CI watch, review-thread triage.

## 4. Make resume state durable

Write the checkpoint the context-recycle table names for the workflow, where its resume reads it. For `/sy:mvp`, post a ledger entry if anything changed since the last one (`${CLAUDE_PLUGIN_ROOT}/skills/mvp/references/loop.md` § The ledger entry). A pending owner decision goes in the tracker or ship state, never only in chat. Never write a separate handover file.

## 5. Close

Ask any pending user decision via `AskUserQuestion` first. Then end with exactly one last line: "Safe to `/clear`. Resume with `<command>`." or "Not safe to clear: <reason>."

## 6. `all`

Run steps 1 to 5 here. Then list the local sessions with `ListAgents` and send each a short `SendMessage`: run your own `/sy:stepaway` steps and end with your resume line. Quote the user's `/sy:stepaway all` and claim no approval beyond it (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md` § Messages to other sessions). Report which sessions were messaged, before the last line. Each still needs its own `/clear`, typed by the user.

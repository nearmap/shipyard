---
name: stepaway
description: >-
  Get this session ready to be cleared before you step away for an hour or more: make its resume
  state durable, leave in-flight work running, and end with the one command that resumes it. With `all`,
  ask every other local session to do the same. Main session only; never from a `/sy:ship` worker or
  other subagent.
argument-hint: "[all]"
disable-model-invocation: true
---

After an hour idle the prompt cache expires, and the first turn back rewrites the whole context. A fresh session that resumes from durable state costs far less. A skill cannot run `/clear`, so this one makes clearing safe and names the resume command. It applies `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` on demand, whatever the context size.

$ARGUMENTS

## 1. Find what this session drives

Name the one workflow this session is driving and its resume command: an open `/sy:ship` (`ship-state.yaml` in the directory `scratch_dir {"identifier": "<task>"}` reports) resumes with `/sy:ship <task>`; `/sy:mvp` with `/sy:mvp <ticket>`; `/sy:doit` or `/sy:spec` whose plan is posted with `/sy:ship <task>`; a `/sy:spec` still drafting with `/sy:spec <task>`; the other rows of the context-recycle table likewise. With none, the resume is a fresh session.

## 2. Leave in-flight work running

Never stop or wait on this session's background agents and shells, and never ask about them: they keep working while the user is away. Name each one. When the user returns to work still running, there is nothing to clear.

From now until the user's next message, before any turn ends at a natural stop or asks the user for input (`AskUserQuestion`, an approval, an Action needed block), first write the durable state from step 4, then end with the step 5 line. The user can then `/clear` on return.

## 3. Start what needs no answer

With a ship open, dispatch in the background whatever does not depend on the user, per `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract: a CI watch, review-thread triage.

## 4. Make resume state durable

Write the checkpoint the context-recycle table names for the workflow, where its resume reads it. For `/sy:mvp`, post a ledger entry if anything changed since the last one (`${CLAUDE_PLUGIN_ROOT}/skills/mvp/references/loop.md` § The ledger entry). A pending owner decision goes in the tracker or ship state, never only in chat. Never write a separate handover file.

## 5. Close

Ask any pending user decision via `AskUserQuestion` first, after step 4. Then end with exactly one last line: "Safe to `/clear`. Resume with `<command>`." when nothing is in flight, or "Still working: <what>. When it stops or needs you, it saves its state and says it is safe to `/clear`." otherwise.

## 6. `all`

Run steps 1 to 5 here. Then list the local sessions with `ListAgents` and send each a short `SendMessage`: run your own `/sy:stepaway` steps and end with your resume line. Quote the user's `/sy:stepaway all` and claim no approval beyond it (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md` § Messages to other sessions). Report which sessions were messaged, before the last line. Each session still needs its own `/clear`, typed by the user once it says it is safe.

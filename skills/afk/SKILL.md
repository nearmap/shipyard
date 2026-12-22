---
name: afk
description: >-
  Get this session ready to be cleared before you step away for an hour or more: make its resume
  state durable, leave in-flight work running, and end with the one command that resumes it. With `all`,
  ask every other local session to do the same. Main session only; never from a `/sy:ship` worker or
  other subagent.
argument-hint: "[all]"
disable-model-invocation: true
---

A skill cannot run `/clear`, so this one makes clearing safe and names the resume command. It applies `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` on demand, whatever the context size.

$ARGUMENTS

## 1. Find what this session drives

Name the workflow this session drives and its resume command, from its `## Recycle` section. With none, the resume is a fresh session.

## 2. Leave in-flight work running

Never stop or wait on this session's background agents and shells, and never ask about them: they keep working while the user is away. Name each one. Work still running on return needs no clear.

While the user is away, report a problem in Shipyard itself once with `report_problem`, whose description says what counts, then carry on.

Until the user's next message, before any turn ends or asks for input (`AskUserQuestion`, an approval, an Action needed block), first write the step 4 state, then end with the step 5 line.

## 3. Start what needs no answer

With a ship open, dispatch in the background whatever does not depend on the user, per `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract: a CI watch, review-thread triage.

## 4. Make resume state durable

Write the checkpoint its Recycle section names, only at or past its boundary. Post a tracker record only when a decision changed since the last one. A pending owner decision goes there too, never only in chat.

## 5. Close

Ask any pending user decision via `AskUserQuestion` first, after step 4. Then end with exactly one last line, the first that applies: "Not safe to `/clear` until <boundary>: <what would be lost>." when the workflow is short of its Recycle boundary; "Safe to `/clear`. Resume with `<command>`." when it is at or past that boundary (or drives no workflow) and nothing is in flight; or "Still working: <what>. When it stops or needs you, it saves its state and says it is safe to `/clear`." otherwise.

## 6. `all`

Run steps 1 to 5 here. Then list the local sessions with `ListAgents` and send each a short `SendMessage`: run your own `/sy:afk` steps and end with your resume line. Quote the user's `/sy:afk all` and claim no approval beyond it (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md` § Messages to other sessions). Report which sessions were messaged, before the last line. Each session still needs its own `/clear`, typed by the user once it says it is safe.

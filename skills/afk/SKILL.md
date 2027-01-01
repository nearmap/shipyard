---
name: afk
description: >-
  Get this session ready to be cleared before you step away for an hour or more: make its resume
  state durable, leave in-flight work running, and end with the one command that resumes it. With `all`,
  ask every other local session to do the same; with `share`, post what this one knows on its ticket for a colleague.
  Main session only, never a subagent.
argument-hint: "[all | share [public]]"
disable-model-invocation: true
---

A skill cannot run `/clear`: this one makes it safe, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md`.

$ARGUMENTS

## 1. Find what this session drives

Name the workflow this session drives and, from its `## Recycle` section, its resume command: with none, a fresh session.

## 2. Leave in-flight work running

Never stop, wait on or ask about this session's background agents and shells. Name each one.

Report a problem in Shipyard itself once with `report_problem`, then carry on.

Until the user's next message, before any turn ends or asks for input (`AskUserQuestion`, an approval, an Action needed block), first write the step 4 state, then end with the step 6 line.

## 3. Start what needs no answer

With a ship open, dispatch in the background whatever does not depend on the user, as its worker contract says: a CI watch, review-thread triage.

## 4. Make resume state durable

Write the checkpoint its Recycle section names, only at or past its boundary; a pending question, saved in it instead of asked, is one. Post a tracker record only when a decision changed since the last one.

## 5. `share`

When the user typed it, call `share_context` once: typing it was the yes, so never ask, wait or retry. What it answers goes above the last line.

## 6. Close

With no state file to save it in, ask a pending question first. Then end with exactly one last line, the first that applies: "Not safe to `/clear` until <boundary>: <what would be lost>." when the workflow is short of its Recycle boundary; "Safe to `/clear`. Resume with `<command>`." when it is at or past that boundary (or drives no workflow) and nothing is in flight; or "Still working: <what>. When it stops or needs you, it saves its state and says it is safe to `/clear`." otherwise.

## 7. `all`

Run steps 1 to 6 here. Then send each local session in `ListAgents` a short `SendMessage`: run your own `/sy:afk` steps but `share`, and end with your resume line. Quote the user's `/sy:afk all` and claim no approval beyond it (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md` § Messages to other sessions). Above the last line, say which got it, and that each needs its own `/clear`.

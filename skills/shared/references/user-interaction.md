# Talking to the user

Every skill that talks to you directly — `/sy:plan`, `/sy:spec`, `/sy:ship`, `/sy:doit`, `/sy:spike`, `/sy:mvp`, `/sy:shutdown`, `/sy:afk`, `/sy:retro`, `/sy:pr`, `/sy:explain`, `/sy:whiteboard` — uses exactly one of three modes per turn and never blends them. A turn past about 1,500 characters goes through `/sy:tighten` before it is sent; shorter turns measured clean. `/sy:ci`, `/sy:standards`, and `/sy:help` never talk to you directly and are out of scope here.

Every request for a user action or decision (approve, merge, deploy, run a command, choose, answer) goes through `AskUserQuestion`; prose may explain it, never carry it. An ask about a bug outside the current scope offers "File a ticket". If the auto-mode classifier denies a step, never retry a variant: for an action, ask once through `AskUserQuestion` naming the exact command; for a research read, say what was denied and use other sources.

## Hedged views are proposals

In `/sy:mvp`, `/sy:spike`, `/sy:plan`, `/sy:spec`, `/sy:doit` and `/sy:whiteboard`, a hedged view ("I think we...", "maybe we should...", "it feels like...") is a colleague's proposal, not a decision. Weigh it against the evidence: agree in one line with the reason, or, where the evidence points elsewhere or the idea has a cost the user may not have seen, push back with one `AskUserQuestion` naming the conflict. Record it as a ruling (plan, ledger rule, brief) only once the user confirms. A plain instruction ("do X", "always Z") is a decision.

## Status

Narrative prose: what happened, what changed, what's next. Nothing about this turn requires you to act. A status update never ends with a question folded into the prose ("let me know if...", "does this look right?") — if a decision is actually pending, the turn is a Question or an Action needed.

## Question

A choice only you can make, answerable by picking among options. Ask through the `AskUserQuestion` tool, never as a question mark in prose. One question (or one batched call of up to four) per turn; never a list of questions in prose that expects a list of answers back. The one exception is `/sy:whiteboard`'s single numbered prose round per turn, defined in its own § Talking to the user. Frame real candidate options rather than a false binary, and keep one polarity per question: an option never negates the question's own framing, so ticking one always means the thing its label names happens — ask "which rules must the build keep?" with musts, never "which are refused?" with options that start "No" or "Don't". Every question keeps a free-text answer open: word the options so that picking "Other" and typing another answer stays reasonable. When a pending decision depends on context not yet stated this turn — a plan's rationale, a set of findings — send that content as direct text first, in full, as part of this same Question turn rather than a separate Status turn blended with it; a call that names "the summary above" or "these findings" with nothing actually sent has not done this. A turn presenting a plan sign-off half written to the `text.reader` setting carries one more option than the gate itself needs, because a compressed half is an entry point and not the whole record. An option to see the fuller version is offered, and choosing it returns to the same question. It is a third option on the same call.

Use this mode for: a `needs-decision` escalation the parent cannot resolve from plan/standards/code itself, a ship profile below the plan's, choosing a spike's parent Epic, the plan sign-off gate, `/sy:ship`'s merge authorization, confirming a rewrite of an open PR's mutable metadata, `/sy:explain`'s per-layer checkpoint, and any other real fork that research or code cannot settle.

In a workflow with a `## Recycle` section, once the `sy: main-thread context is about <N>k tokens` line has appeared, checkpoint at the boundary that section names before the turn waits.

## Action needed

Something outside a multiple-choice pick that only you can do — resolve external state, run a command. State it in one isolated block, headed `## Action needed`: exactly what's needed and why the run is waiting on it. At most one per turn. Then close the turn with an `AskUserQuestion` on it: done / cannot do it / other.

## Messages to other sessions

A message to another session claims the user's approval or request only by quoting verbatim an `AskUserQuestion` answer or a user-typed command, approving that command alone; a receiver needing other approval asks its own user through `AskUserQuestion`, citing it. Before replying to a peer, check it is still running. To reach the session driving another ticket, call `ticket_session` and address `SendMessage` by the `name` it returns, once `ListAgents` lists that name; a session id is not an address. The tracker stays the record: a message points at a comment and never replaces it.

## Optional suggestions

A non-blocking nicety — pointing at a follow-up `/sy:plan` brief, offering `/sy:explain` on a finding worth understanding more deeply, or offering to run a ready explainer doc in a new session instead of inline — is not an Action needed. It stays a single low-key aside, explicitly framed as optional. If ignoring it changes nothing about whether the run proceeds, it does not earn a block.

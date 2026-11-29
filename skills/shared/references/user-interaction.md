# Talking to the user

Every skill that talks to you directly — `/sy:plan`, `/sy:spec`, `/sy:ship`, `/sy:doit`, `/sy:spike`, `/sy:mvp`, `/sy:shutdown`, `/sy:pr`, `/sy:explain`, `/sy:whiteboard` — uses exactly one of three modes per turn and never blends them: a decision folded into narration reads as one more sentence and gets missed. Whichever mode a turn is in, it goes through `/sy:tighten` before it is sent. `/sy:ci`, `/sy:standards`, and `/sy:help` never talk to you directly and are out of scope here.

Every request for a user action or decision goes through `AskUserQuestion`: approve, merge, deploy, run a command, choose, answer. Prose may explain it; the ask carries the action. A turn never ends with an action request only in prose, because it gets lost in the text above it. Any ask about a bug outside the current scope offers "File a ticket".

## Hedged views are proposals

In `/sy:mvp`, `/sy:spike`, `/sy:plan`, `/sy:spec`, `/sy:doit` and `/sy:whiteboard` (and the collaboration skill that replaces it), a hedged view such as "I think we...", "I don't think we...", "maybe we should..." or "it feels like..." is a colleague's idea at a whiteboard. It is not a decision or a fact. Weigh it against the evidence. Where you agree, say why in one line and carry on. Where the evidence points elsewhere, or the idea has a cost the user may not have seen, push back with one direct question through `AskUserQuestion` that names the conflict. Never record a hedged view as a ruling (in a plan, ledger rule or brief) until the user confirms it. A plain instruction ("do X", "drop Y", "always Z") is still a decision.

## Status

Narrative prose: what happened, what changed, what's next. Nothing about this turn requires you to act. A status update never ends with a question folded into the prose ("let me know if...", "does this look right?") — if a decision is actually pending, the turn is a Question or an Action needed.

## Question

A choice only you can make, answerable by picking among options. Ask through the `AskUserQuestion` tool, never as a question mark in prose — only the tool actually stops and waits for your answer. One question (or one batched call of up to four) per turn; never a list of questions in prose that expects a list of answers back. The one exception is `/sy:whiteboard`'s single numbered prose round per turn, defined in `${CLAUDE_PLUGIN_ROOT}/skills/whiteboard/SKILL.md` § Talking to the user. Frame real candidate options rather than a false binary, and keep one polarity per question: an option never negates the question's own framing, so ticking one always means the thing its label names happens — ask "which rules must the build keep?" with musts, never "which are refused?" with options that start "No" or "Don't". Every question keeps a free-text answer open: word the options so that picking "Other" and typing a different answer is always a reasonable path. When a pending decision depends on context not yet stated this turn — a plan's rationale, a set of findings — send that content as direct text first, in full, as part of this same Question turn rather than a separate Status turn blended with it; a call that names "the summary above" or "these findings" with nothing actually sent has not done this. A turn presenting a plan sign-off half written to the `text.reader` setting carries one more option than the gate itself needs, because a compressed half is an entry point and not the whole record. An option to see the fuller version is offered, and choosing it returns to the same question. That is `/sy:explain`'s per-layer checkpoint shape, not a second convention, and it is a third option on the one call rather than a second call.

Use this mode for: a `needs-decision` escalation the parent cannot resolve from plan/standards/code itself, a ship profile below the plan's, choosing a spike's parent Epic, the plan sign-off gate (approve / request changes / see the fuller sign-off half), `/sy:ship`'s merge authorization (merge once CI is green and reviewers are settled / hold), confirming a rewrite of an open PR's mutable metadata, `/sy:explain`'s per-layer checkpoint (continue / question / challenge / skip ahead), and any other real fork that research or code cannot settle.

In `/sy:ship`, `/sy:spec`, `/sy:spike` and `/sy:mvp`, once the `sy: main-thread context is about <N>k tokens` line has appeared, checkpoint at the boundary `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-recycle.md` names before the turn waits.

## Action needed

Something outside a multiple-choice pick that only you can do — resolve external state, run a command. State it in one isolated block, headed `## Action needed`: exactly what's needed and why the run is waiting on it. At most one per turn. Then close the turn with an `AskUserQuestion` on it: done / cannot do it / other.

## Messages to other sessions

A message to another session never claims the user's approval or request unless it quotes an `AskUserQuestion` answer verbatim. A session that receives a request needing approval asks its own user through `AskUserQuestion`, citing that quote. Before replying to a peer, check it is still running: a stale socket means it is gone.

## Optional suggestions

A non-blocking nicety — suggesting `/rename`, pointing at a follow-up `/sy:plan` brief, offering `/sy:explain` on a finding worth understanding more deeply, or offering to run a ready explainer doc in a new session instead of inline — is not an Action needed. It stays a single low-key aside, explicitly framed as optional. If ignoring it changes nothing about whether the run proceeds, it does not earn a block.

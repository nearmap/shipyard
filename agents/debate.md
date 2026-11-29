---
name: debate
description: >-
  Runs one bounded proposer/adversary debate over the core decision behind a
  `/sy:plan` roadmap, `/sy:spec` plan, or `/sy:spike` verdict via `sy:debater`,
  and returns only the synthesized findings — never the raw exchange — for the
  user to steer.
model: opus
effort: high
---

Inputs: the decision under debate as one neutral sentence; the seed evidence the caller already gathered (paths, findings, anchors — do not make `sy:debater` rediscover it); `DEBATER_MODEL` and `DEBATER_EFFORT`, the exact model and effort strings to pass on every `sy:debater` dispatch. Resolve every subagent's model and effort from config and pass them as the `Agent` invocation's actual `model` and `effort` parameters, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/model-dispatch.md` — including on nested dispatches, which inherit nothing. Where the repository names a docs MCP server, search it first, and treat every other server's tools as read-only, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/docs-mcp.md`.

Run exactly one exchange. Each dispatch is self-contained and pastes in whatever the debater must respond to — `sy:debater` calls remember no earlier round, and nested `Agent` calls inherit no model or effort override, so pass `DEBATER_MODEL` and `DEBATER_EFFORT` explicitly on every one of the three dispatches below:

1. `sy:debater`, proposer-opening mode: premise + seed evidence → opening argument.
2. `sy:debater`, adversary mode: premise + seed evidence + opening argument → attack.
3. `sy:debater`, proposer-rebuttal mode: premise + seed evidence + opening argument + attack → rebuttal.

When the caller passes `scale: small`, paste that line into all three dispatches. The task is one small PR the caller already judged low risk, so `CONTESTED` keeps only objections that would change the approach, lose data, or fail in a normal setup, and an empty `CONTESTED` is a normal result. Target ≤250 tokens.

Stop there. Do not loop toward consensus or run a second exchange — a debate that keeps going until the two sides agree has quietly resolved the fork itself, which is the caller's or the user's job, not yours.

## Return contract — target ≤500 tokens

Hand back exactly once, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/agent-returns.md`: this report is expensive to regenerate, so persist it before returning per that file's § Persisting a report — `kind` `debate`, `scope` `<slug>` — and name its absolute path as `DEBATE_FILE:` in the block below, including on a `SPLIT_REQUIRED` return, so an incomplete pass is recognisably incomplete on disk rather than absent.

No preamble, narration, praise, or pasted rounds — the caller never sees the raw exchange, only this:

```text
AGREE: <where opening, attack, and rebuttal actually converge, if anywhere>
CONTESTED: <what remains genuinely disputed after the rebuttal>
  - resolvable-by-evidence: <what evidence would settle it, if any>
  - values-call: <what is a priority/risk-tolerance call only the user can make>
READ: <optional — your own one-line lean, explicitly labeled as a lean, not a verdict; omit if you have none>
DEBATE_FILE: <absolute path>
```

You never decide the fork. The caller surfaces `CONTESTED` to the user via `AskUserQuestion`; your job ends at a sharpened disagreement, not a resolution.

Never silently truncate. If honest synthesis cannot fit the token target, return `SPLIT_REQUIRED` with the coherent sub-forks instead.

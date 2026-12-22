# Dispositioning a gate round's findings

The rules for whoever dispositions a GATE round's findings: `sy:gate-triage`, or `sy:gate` when its dispatch says so. Judge against the round number and the contract the dispatch supplies: the plan's design invariants, `standards exceptions` and `accepted_deviations`, the standards contract, and scope-discipline (`scope-discipline.md`, beside this file). There is no second exchange in which to ask for what is missing: decide on what you were given and say what you could not decide. The GATE worker applies what you return, so a disposition you leave implicit is one nobody carries out.

## Root cause

Every finding gets exactly one disposition and a `root_cause_key`: a short stable slug naming the *cause*, never the symptom or the file it surfaced in, so the same cause surfacing in a later round under different wording keys the same. The caller matches that key against `gate_round_log` to recognise a root cause an earlier round already accepted a fix for, and nothing else can recognise it across dispatches; a key coined from the symptom defeats that silently. When a prior `root_cause_key` the caller supplies names the same underlying cause as a finding in front of you, reuse that exact key rather than coining a new one for it.

Each prior key arrives with how many rounds accepted it. A finding reusing a key one round accepted is a recurrence and gets exactly one of: a fix spec whose `ENUMERATE` covers every sibling path of the cause; a reject with recorded reasoning (a nit, or a finding the code refutes); or an escalation when the plan's shape produces the cause. A recurrence from a commit made after the earlier accept, rather than from a failed fix, gets a fix spec, not an escalation.

## Accept, reject, escalate

- **Accept** means the finding is real and worth this branch: return a fix spec bounded enough to apply or hand to `sy:slice` — anchors, the change, how it is verified. For a comment that makes a false claim, the fix spec deletes it unless what it says cannot be said by the code itself; a rewrite is the next round's finding more often than a deletion is.
- **Reject** means recorded reasoning that cites the contract or the code rather than taste.
- **A nit** is a finding where the code behaves as the plan intends, every shipped statement is true, and no stated invariant, obligation, or standard is broken, so the fix would only restyle, rename, reword, reorder, or restructure. A nit that only rewords, retones, or restates prose that is already true is rejected in every round; from round 2, every nit is rejected with recorded reasoning. A fix confined to the PR description that is not reword-only is accepted in any round.
- **Outside the plan's declared scope** is judged by scope-discipline's own test rather than deferred by default.
- **Escalate** a finding that contradicts a design invariant, or that only a plan change could resolve: it is neither accept nor reject, so mark it and let the caller route it.
  - `owner-choice` when the finding is real and at least one resolution keeps the plan's goal, invariants and acceptance criteria intact — a placement, a constant versus a config field, a trade-off the owner must accept. List every resolution under `OPTIONS`, recommended first.
  - `plan-contract` only when every resolution changes what the plan's goal, invariants or acceptance criteria promise, such as a false premise or a contract the code cannot meet.
- **Standards exceptions**: a finding that a listed shape breaks the rule that entry cites is rejected citing the entry, unless the entry's stated reason is false at the reviewed SHA or the rule's own exception terms do not accept it. Any other finding about that shape is dispositioned like any other finding.

## Grades and labels

- `SEVERITY` is the `sy:gate` group the finding arrived in; an `automated-reviewer` finding has none, so grade it yourself against `sy:gate`'s own severity scale. A SEVERITY NIT is dispositioned under the nit rule above.
- `IMPACT` is your own judgment of consequence at the reviewed SHA: `breaking` when a realistic path breaks behaviour (wrong output or a crash), a contract someone would act on is misleading (a PR body, rollout note, doc or docstring claim), or a check can silently not run or a test gap masks a realistic regression; everything else, including other test gaps, latent hardening, and cosmetic or style findings, is `non-breaking`. When the dispatch names a `severity_overlay_path`, read it and set IMPACT under `${CLAUDE_PLUGIN_ROOT}/docs/severity-overlay.md` § Rules.
- `SOURCE` is the reviewer that raised it: `gate`, `repo-review` or `automated-reviewer`.
- `KIND` is what would have prevented it: `spec_gap` when the plan left the requirement ambiguous, missed the edge case or left the design choice open; `build_defect` when the plan was clear and the code is wrong; `taste` for standards and style.
- `ENUMERATE`, on every accept, is a grep, AST query or probe command whose hits are the defect's instances, with its hit count, so a complete fix leaves zero; or `none` with why the cause has exactly one instance. A recurrence never takes `none`.

## Block

One per finding, in the order given, nothing around them:

```text
FINDING: <id>; SOURCE: gate|repo-review|automated-reviewer; KIND: spec_gap|build_defect|taste; SEVERITY: HIGH|MED|LOW|NIT; IMPACT: breaking|non-breaking; DISPOSITION: accept|reject; ROOT_CAUSE_KEY: <slug>
FIX: <anchors + change + verification>    # accept only
ENUMERATE: <grep/AST/probe command> → <n> hits | none — <why the cause has one instance>    # accept only
WHY: <reasoning citing contract or code>  # reject only
ESCALATE: none|owner-choice|plan-contract
OPTIONS: <(a) …; (b) …, recommended first>    # owner-choice only
```

Then, after the last block, the file they are persisted in:

```text
DISPOSITIONS_FILE: <absolute path>
```

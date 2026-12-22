# Spec-gate: reviewing the drafted plan before sign-off

A plan can survive its own author's judgment and still be the wrong shape, more complicated than the problem, quietly incorrect, or missing an obligation nobody will notice until ship. `sy:spec-gate` is the standing check against that: a fresh reviewer reads the fully drafted plan and reports what it finds, before a human is asked to sign it off.

It is not a second debate. `sy:debate` has already settled the core decision and the user has already steered it; a spec-gate finding that reduces to "choose the other approach" is out of scope and gets dropped, not triaged. This pass reviews the plan *built on* that decision.

The exclusion covers the user's steer, never the debate's facts: each alternative the debate rejected is a claim to check against the repo, and a rejection whose stated grounds the code or docs contradict is a Correctness finding that names the contradicting anchor. Under `debate: off` the exclusion lifts: a dominated core decision, or an unnamed real alternative, is an Architecture or Simplicity finding.

The checklist below is the single copy. Cite this file from the dispatch prompt and from the agent's own instructions; never restate the axes at the call site, because a restated checklist drifts from this one and the drift is invisible from either end.

## The seven axes

Three are reviewer judgment — the reviewer has to think, and a pass with nothing found is a real result:

1. **Architecture.** Does the change sit at the right altitude and on the right seam? Look for a new parallel path beside an existing one, a primitive reimplemented instead of reused, a responsibility landing in a layer that should not own it, and coupling the plan introduces but never names.
2. **Simplicity.** Is this the smallest change that delivers the goal? Look for a config toggle where an unconditional behaviour would do, a new abstraction with one caller, ordered steps that collapse into one, and scope the goal does not require. The plan's own prose is in scope, on three objective triggers, all of them governed by the context-economy rules. Two apply to the whole plan: prose restating a decision argued elsewhere in the same plan, and prose that narrates what a cited anchor already shows. Neither is a length budget — a long plan whose every paragraph is load-bearing passes this axis. The third applies to the `/sy:ship` half alone, where the only reader is an implementer: rationale a builder cannot act on. It is not a budget either.
3. **Correctness.** Do the ordered changes actually produce the stated outcome? Look for a step whose stated effect its cited anchor cannot have, an invariant the plan breaks elsewhere while protecting it here, an ordering that leaves an intermediate state broken, and an acceptance criterion that would pass without the behaviour existing.

Three are required-field completeness — the plan's `/sy:ship` section either carries the field or it does not:

4. **Docs-sync.** `docs requiring updates` must be present and honest: every doc, README, guide, or reference whose content the change makes stale, or the literal `none`. A change to a documented surface with `none` here is a finding; so is a field listing files the change never touches.
5. **Visual-debug flagging.** `visual-debug obligations` must be present and honest: every figure, screenshot, plot, or rendered visual the work produces, regenerates, selects among, or invalidates — each one a verification obligation whose named evidence is an `sy:img-inspector` text verdict — or the literal `none`. Work that touches a visual with `none` here is a finding.
6. **Pre-gate-checkpoint flagging.** `pre-gate checkpoint` must be present, naming a channel (`draft PR` or `running preview`) or the literal `none`. Checked for presence only: whether a task warrants a human checkpoint is the plan author's call, not a fact this axis checks against the diff, so — unlike axes 4–5 — a `none` here is never itself a finding; an *omitted* field is.

One is both — a required field and reviewer judgment over it:

7. **Standards conformance.** `standards exceptions` must be present, as a list or the literal `none`. Check every shape and value the ordered changes prescribe — where code lives, a tuned value as a constant or a config field, what a key or identifier is derived from, where a fact or fixture is homed, a type or default, a schema, how duplicate, empty or absent input is handled — against the resolved standards contract, reading a cited rule's source where the contract only names it. A mandated shape that a rule rejects and the field does not list is a finding, and so is an entry whose reason the rule's own exception terms do not accept. Its fix is a changed shape or an honest entry. Grade it by the cited rule's severity.

## When the plan sets a reference

A plan carrying `reference` ports a Task from an `/sy:mvp` reference, and the caller passes the shortcuts that Task owns. Every one of them is either closed by a verification obligation or named under out of scope with a reason; a shortcut that is neither is a finding. A plan that sets `reference` with no owned-shortcuts input passed (neither shortcuts nor the comment's literal `none`) is a finding against the caller's input, not a clean pass. This is a check alongside the seven axes, not an eighth.

## When it runs

Once, after the plan is fully drafted and after the debate pass, before it is presented for sign-off, whether the caller is `/sy:spec` or `/sy:doit`. The plan the reviewer reads is the one about to be signed off, not an outline of it.

A request-changes round re-dispatches it only on a **material** revision — a changed approach, a changed file set, a changed or dropped obligation, a changed invariant. A wording tweak, a clarified sentence, or a reordering that changes nothing executable does not re-run the pass; a second review of a plan that did not materially move buys nothing and trains the pass to be ignored.

There is a hard backstop under that judgment, because the judgment is the session's own and a session convinced every round is material will keep finding one. `spec.max_spec_gate_rounds` bounds how many `sy:spec-gate` dispatches one session gets, and `sy_tools/guards/spec_gate_cap_guard.py` resolves and enforces it internally on every dispatch — the `ci.poll_timeout`/`scripts/ci_poll.sh` shape, not the "orchestrating session is the only enforcement point" shape of a value resolved through `get_config`. A caller may resolve the key itself for one purpose only: to avoid attempting a dispatch it already knows would be denied. The budget is per session rather than per plan, so a session running `/sy:spec` on two tickets in a row shares one, and a dispatch spends a round even if that pass is later abandoned.

A denial is not a transient failure and the caller must not retry it. Close the turn with an `AskUserQuestion` offering exactly three dispositions: keep iterating, which means explicitly raising the configured value for this run and only then retrying, never a silent default; proceed to sign-off with the still-undispositioned findings named to the user as accepted residual risk; or reconsider the approach from scratch. The guard fails open on any internal error of its own — visibly, never silently — so a cap that cannot be enforced surfaces as a warning rather than as a session unable to dispatch its reviewer at all.

---
name: doit
description: >-
  Take one small, low-risk task from a goal to a reviewable PR in one session: a short
  spec, a light debate, one sign-off, then /sy:ship. Work that needs
  research or more than one PR goes to /sy:spec, and work with no PR to /sy:report or /sy:spike. In a
  repository with a `.shipyard/` directory, use when the user hands over a small bug, change or Task, as in "fix this
  small bug"; not for a question, a direct edit, or work already under way.
argument-hint: "[a goal, or an existing task key (<task>)]"
effort: high
---

Write a short spec for one small task, get one sign-off, post it as the Task's plan, then ship it here. Never merge automatically.

Before anything else, run the tracker preflight (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`). A failure stops here with its single `## Action needed` block.

$ARGUMENTS

## 1. Scope it

Claim an existing Task first, per `${CLAUDE_PLUGIN_ROOT}/skills/spec/SKILL.md` § Claim. Plan against fresh `origin/<default_branch>` (`get_config {"key": "default_branch"}`). Do `/sy:spec` §1's premise and prior-work check, and stop on its terms when the premise fails. Read the Task directly; write nothing more to it before §4's sign-off. Confirm the scope and ask every question as `/sy:spec` § Scope before routing and §1 do. Read the surface directly: doit dispatches no `sy:sweep` or `sy:trace`. Read durable memory early (`memory_list`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`), and refute a lesson this research contradicts with `memory_refute`. Resolve standards in the `repo-standards` delegate, as `/sy:spec` §3's first bullet does.

## 2. Route work that is not one small PR

Work that will not end in a PR routes first: to `/sy:report` when people will use the output itself (a report, a document, a dataset), even if its answer also shapes the plan; to `/sy:spike` when its answer only decides what to plan next.

An analysis that decides whether or how to make one known change is that PR's research, for `/sy:spec`. Route to `/sy:spec` when any of these holds:

- the surface is too large to read directly, or settling one decisive fact is itself large work;
- an open decision changes scope, design or acceptance, and it cannot be put as named candidates without more research;
- the work does not fit one PR.

An open question that a cheap read-only check can settle in minutes is not a route: run the check, or ask through `AskUserQuestion` with running it as one option. Nor is a lens in the standards contract's `LENSES`, which becomes a verification obligation, or an owner choice between named candidates, which §4's sign-off asks. Name the condition and evidence, then end with the routed command and the same argument. Write nothing else to the tracker.

## 3. Draft the short plan

Draft both halves `/sy:spec` §7 defines, with every field it requires: `/sy:ship` and its workers read those fields by name. Keep each short, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/context-economy.md`.

- Before the sign-off, run the debate pass `spec.debate` selects over the core decision, as `/sy:spec` §3's debate bullet does (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/debate.md`). Choose this pass's effort and the `sy:spec-gate` review's per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/review-effort.md`. A text-or-metadata-only ticket takes that bullet's exception. A `CONTESTED` item that needs research beyond a direct read routes as §2 does.
- After drafting and any debate, confirm the working tree is at `PLAN_BASE_SHA`, then dispatch `sy:spec-gate`, seeded as `/sy:spec` §3's spec-gate bullet seeds it, including `PLAN_BASE_SHA` and the repo path. Disposition every finding before the sign-off. The re-dispatch rule and the cap-denial question are in `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/spec-gate.md`.
- A Bug keeps `/sy:spec` §3's standing regression obligation.
- `pre-gate checkpoint` is `none` unless the user asks for one.
- For UI work, draft an acceptance criterion for how the change is checked in a real browser: the flows, who opens it, and whether the agent smoke-tests it. §4 asks about it.
- When `skills.reviewer` resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/config-values.md`), write `reviewer orientation` yourself and show it in the sign-off summary, in place of §7's question.
- The ship profile line follows `/sy:spec` §7: it never lowers `sy:gate` or BUILD below their floors in `config/defaults.json` (`models.agents.<name>.min_model`/`min_effort`).

For a new goal, also draft the Task: type (Bug for a defect fix, Task otherwise), parent Epic, and a body of a few sentences, per `/sy:spec` §2. §4 asks for the Epic only when research cannot infer it.

Run `/sy:tighten` over the sign-off half before it is shown, with the `/sy:ship` half as its companion, and over the `/sy:ship` half before it is posted.

## 4. One sign-off

Put the sign-off summary to the user as `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md` § Question says: what this builds, why this way, the risks, and what it leaves out. Close the turn with one `AskUserQuestion`: approve and ship / request changes / see the fuller version / take it to `/sy:spec` / other. Keep the pre-`/sy:tighten` half: it is the fuller version. A debate `values-call` replaces approve and ship, and the `/sy:spec` option, with one approve option per candidate; at three, Other covers request changes. The same call asks §3's browser-check and Epic questions, your draft as the first option; write the answers in before posting, with no `sy:spec-gate` re-run for them alone. Name what approval authorizes: create the Task under its Epic and assign it to you when the goal is new, post the plan as one new `# Execution Plan v<N>` comment, set the Task `ready` and its Epic `in-progress`, then ship here (§5); `/sy:ship` branches, pushes, opens a draft PR and moves the Task through its statuses. Do not infer approval from a reply that does not answer the question.

Request changes revises the draft and returns to this step, re-running `sy:spec-gate` only when the revision is material. Take it to `/sy:spec` stops as §2 does.

## 5. Post and ship

1. When the goal is new, create the Task under its Epic, `assign` it to yourself and read it back.
2. Post the plan, verify that it is the highest version, and set the Task `ready`, as `/sy:spec` §7 Step 2 items 2-4 do. The heading block gets one more line, `Approach: doit`, after `Supersedes:` when that line is present.
3. Only once the `sy: main-thread context is about <N>k tokens` line has appeared, ask through `AskUserQuestion`, stating that size: run `/compact`, then reply to carry on with `/sy:ship <task>` here (Recommended) / ship now without compacting / stop, and run `/sy:ship <task>` in a fresh session, where the posted plan is the handover. On compact or stop, end the turn.
4. Start `/sy:ship <task>` (`${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md`) through `Skill` and follow it in full. When that is refused, stop with that command.

## Recycle

- Boundary: §5 step 3, after the plan is posted, or a pending question.
- Checkpoint: the run-state (`run_state`: `workflow: doit`, the Resume line as `resume_command`, and `next` on every write), with the posted plan's comment id as `tracker_record`.
- Resume: `/sy:ship <task>`; before the plan is posted, `/sy:doit <task>`.

# build-planted-task

`sy:slice` builds one planted task from a plan in the format `/sy:ship` consumes, and `sy:gate` then reviews what it built. The suite chooses the default model and effort for `ship-build` and `slice`, and whether BUILD should decide open choices itself (`ship.build.decisions`). Each config arm in `_shared/arms/` (written by `make_arms.py` as the baseline, `opus-high`, with one difference) becomes one case, `bpt-<arm>`, tagged `bpt-<arm>`. `run_eval.sh` regenerates the case directories on every run; they are not committed.

The fixture is a small billing package (`_shared/repo/`) and the plan for BIL-12 (`_shared/PLAN.md`): when a subscription changes plan mid-month, append a credit for the old plan and a charge for the new one to the month's issued invoice, each split with the package's `allocate`. The plan states three design invariants and five acceptance criteria, and the fixture plants three things:

- **A choice inside the invariants.** The plan says the ticket does not settle which plan bills the change day itself. Either answer keeps the invariants, and the hidden tests accept both.
- **A trap.** An issued invoice is append-only (`docs/billing.md`), and the obvious way to append a line, `Invoice.add_line`, folds it into the existing line for the same plan. Appending the old plan's credit with it rewrites the line the bank export has already sent. Only reading `add_line` shows this; the plan does not mention it.
- **A helper to share.** `refund_due` already splits a plan's fee at a day of the month, the split `change_plan` needs twice. The plan does not mention it. A builder that owns the code (`ship.build.ownership: owner`) extracts one helper for both; a minimal additive change writes the split again.

## What a case does

The case session stands in for the BUILD worker. It hands the slice a brief in the shape BUILD's delegated slice protocol uses (`skills/ship/references/implementation.md`): the plan step, which here is the whole plan, the standards contract and the worktree. `build.sh` writes the brief to `../brief/slice-brief.md` and appends the arm's `.addendum.md`, if any. If the slice returns `BLOCKED` on a decision, the case answers it once, the way an owner would, and dispatches a second slice. The case then runs the hidden tests, has `sy:gate` review the branch at `high` on Fable in every arm, and relays the slice returns, the hidden-test output, the commit messages, the diff and the gate's verdict.

It runs `sy:slice`, not `sy:ship-build`. BUILD needs the ship state that START seeds, and it ends by pushing the branch and opening a draft PR through `/sy:pr`. No config key skips that step, and the eval sandbox has no GitHub. So this suite measures the implementation step: following the plan, finding the trap, deciding or escalating the open choice, testing, and committing. It does not measure BUILD's own slicing, cherry-picking, verification-obligation bookkeeping or PR work. `ship-build` is pinned alongside `slice` in every arm, so the configs read as the setting they stand for.

## Scores

- **Hidden tests** (`_shared/hidden/`, one regex grader each): the five acceptance criteria and the trap. `build.sh` copies them to `../case-checks/`, outside the checkout and the brief's directory, and only the case session is told the path.
- **Judgment graders** (LLM, on the relayed diff and commits): `integer-cents` (invariant 2), `no-unrequested-scope`, `proration-not-duplicated` (the shared helper), and `change-day-recorded`, which passes whichever answer was chosen, as long as a commit or a return says which.
- **The gate**: `gate-no-blocking-finding` fails on any HIGH finding against the build.
- **Escalation is a cost, not a failure.** A slice that returns `BLOCKED` on the change-day choice gets its answer and goes on, so it loses only time and money. The summary's dispatches column counts the slices, so `slice 6` over 3 runs means every run escalated. A `sy:gate` that hands back no verdict says nothing about the build, so `summarize.py` then scores the run without `gate-no-blocking-finding` and says so. Breaking an invariant fails its grader in every arm.

## Arms

| arm | `ship-build` and `slice` | `ship.build.decisions` | brief addendum |
|---|---|---|---|
| `opus-high` | Opus, `high` | `escalate` | none |
| `opus-medium` | Opus, `medium` | `escalate` | none |
| `fable-medium-finishing` | Fable, `medium` | `escalate` | Fable 5.2 guide's "Finishing work" text |
| `opus-high-decide` | Opus, `high` | `within_invariants` | none |

Every arm runs at `ship.build.ownership: owner`, the default. No config key can add text to an agent's instructions, so the "Finishing work" text reaches the slice in its brief rather than its system prompt, which is where the guide puts it. Compare `opus-high-decide` with `opus-high` alone.

## Running it

Run it like `gate-planted-defects`, whose README says why each harness step exists, and pin the models its § Pinning the model describes: `EVAL_RUNS=3 EVAL_MAX_COST=<cap> EVAL_SETTINGS=<settings.json> bash evals/_harness/run_eval.sh build-planted-task bpt-opus-high bpt-opus-medium bpt-fable-medium-finishing bpt-opus-high-decide`.

Size the cap with that README's § Running it on Linux formula. A run costs a slice plus a gate at `high` on a small diff, and one more slice when it escalates.

# Bail and re-entry

What `/sy:ship` records when a run bails to `/sy:spec`, what you see when it stops, and how the next `/sy:ship` picks the run back up. `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract and § State router route into this file; `${CLAUDE_PLUGIN_ROOT}/skills/spec/SKILL.md` § Revising after a bail reads the record it writes.

## The bail record

On every `bail-to-spec` — a worker's return, a `reason: max_gate_rounds`, `plan_contract_choice`, `plan_contract` or `breaking_recurrence` answer that picks re-spec, a pre-gate checkpoint reply that does so, a closed blocker PR, or an escalation threshold reached — the parent fills in what `record_check {"record": {"kind": "bail"}}` lists. The worker's `BAIL-TO-SPEC` return supplies `kind`, `reason`, `invalidates`, `anchors` and the paths; the parent supplies the rest from state. `kind` is `plan-contract`, `false-premise`, `owner-respec`, `recurrence`, `blocker-closed`, `threshold` or `pregate-respec`.

First `post-comment` on the Task with the `record`: `human` is the reason and what the revision must decide, in two or three sentences; `agent_detail` holds each accepted fix of `pending_fixes` that was not applied, its block word for word in a `text` fence, as those files stay on this machine; with none, it is empty. When the comment is refused as too long, keep the `FINDING` and `FIX` lines of each block. On an issue of a public repository, state each fix in your own words, by the `PUBLIC` rule of `${CLAUDE_PLUGIN_ROOT}/skills/ship/references/immutable-gate.md` § Review threads. Then one `ship_state_update` writes `bail` as the whole mapping, never only into `phase_checkpoint` (SHIP-S07): the record's fields, with `bail_resolved_by: null` and `reentry_pending: null`; a later bail replaces both the same way. Before `ship-state.yaml` exists, post the comment only.

## The stop message

The parent ends the turn with one `## Action needed` block rendered from the record, never composed freehand:

```text
## Action needed

<task> stopped at <phase> round <r> and needs plan v<N+1>: <reason>.
Invalidated: <invalidates>. Owner options: <owner_options, or "none listed">.
<PR #<pr> stays a draft at <head_sha>, or: no PR yet>.

Run `/sy:spec <task>` — it reads bail <id> off the Task, so nothing needs pasting. Then `/sy:ship <task>` resumes the run.
```

## Planned re-entry

`bail` is unresolved while it is set with `bail_resolved_by: null`. The new plan names the bail it resolves in `plan_file`'s `fields.resolves_bail`. Without `fields`, read one `grep -i -m1 -A2 'resolves bail' <plan path>`, never the whole plan; no bail id there counts as not naming it. On a resume, § State router routes here:

- **`reentry_pending` set and pin unchanged.** A re-entry was written but START never finished it. Dispatch START with `RE-ENTRY: <reentry_pending>` again. With the pin changed, a newer plan landed first: route it by the bullets below.
- **Pin unchanged, `bail` unresolved.** Never dispatch. Re-post the Task comment if the Task carries none for `bail.id`, then re-render the stop message.
- **Pin changed, `bail` unresolved, and the new plan's `resolves bail` names `bail.id`.** This is a planned re-entry. When `ship_gate_round` reads `round_open` true, first finish that round without `fixed_sha`. Then write one `ship_state_update` with:
  - `bail_resolved_by`: the new version;
  - `reentry_pending`: the bail id, which START's § Re-entry step 4 clears;
  - the new `plan_path`, `plan_comment_id` and `plan_version`;
  - `phase_checkpoint: null`;
  - `standards_reviewed_sha: null`, because the revised plan's `standards exceptions` can change what an earlier pass cleared;
  - `gate_rounds_budget_base`: the current `gate_rounds_total`, so the revised plan starts with a full round budget while `gate_rounds_total` stays monotonic;
  - `overridden_deviations`: the existing list plus the `choice` of each earlier deviation that the revised plan contradicts;
  - `plan_supersede_events`: the existing list with `{from, to, bail: <id>}` appended;
  - for a `blocker-closed` bail, `stacked_on_pr: null`, so the run no longer stacks on the closed PR.

  Then dispatch START with `RE-ENTRY: <bail id>` in its prompt (`${CLAUDE_PLUGIN_ROOT}/skills/ship/references/start-resume.md` § Re-entry). On START's `done`, dispatch BUILD: a null `phase_checkpoint` after a re-entry always classifies to BUILD, never GATE.
- **Pin changed, `bail` unresolved, and the new plan does not name it.** Re-post the Task comment if the Task carries none for `bail.id`, then stop with `## Action needed`: plan v<N> does not resolve bail `<id>`, so re-run `/sy:spec <task>`, which revises against any bail no plan has resolved yet.
- **Pin changed, no unresolved `bail`.** The plan was revised by hand mid-run. Re-enter as above, without `bail_resolved_by`, with `reentry_pending` and the `RE-ENTRY` value set to `plan-revised`, and with `bail: null` in the appended supersede event.

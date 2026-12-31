# Bail and re-entry

What `/sy:ship` records when a run bails to `/sy:spec`, what you see when it stops, and how the next `/sy:ship` picks the run back up. `${CLAUDE_PLUGIN_ROOT}/skills/ship/SKILL.md` § Worker contract and § State router route into this file; `${CLAUDE_PLUGIN_ROOT}/skills/spec/SKILL.md` § Revising after a bail reads the record it writes.

## The bail record

On every `bail-to-spec` — a worker's return, a `reason: max_gate_rounds`, `plan_contract_choice`, `plan_contract` or `breaking_recurrence` answer that picks re-spec, a pre-gate checkpoint reply that asks for a fresh `/sy:spec` revision, a closed blocker PR, or an escalation threshold reached — the parent builds one record with every field that `record_check {"record": {"kind": "bail"}}` lists. The worker's `BAIL-TO-SPEC` return supplies `kind`, `reason`, `invalidates`, `anchors` and the paths; the parent supplies the rest from state. Two need judgment: `reason` says what is wrong with the plan, not what the run did, and `invalidates` names plan steps, invariants or acceptance criteria by the plan's own labels. Take `head_sha` in the recorded build worktree, pushed first when unpushed.

The parent posts the record first, then writes it. It posts one `post-comment` on the Task with the record: `human` is the reason and what the revision must decide, in two or three sentences, and `agent_detail` is empty. Then one `ship_state_update` writes `bail` as the whole mapping, never only into `phase_checkpoint` (SHIP-S07): the record's fields, with `bail_resolved_by: null` and `reentry_pending: null`; `phase_active` is already clear, since `ship_phase` `return` ran first. A later bail in the same run replaces both fields the same way. A bail from a fresh START, before `ship-state.yaml` exists, posts the comment only.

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

`bail` is unresolved when it is set and `bail_resolved_by` is `null`. The new plan names the bail it resolves in `fields.resolves_bail` of the `plan_file` answer. An answer without `fields`, for a plan in an earlier form or a comment changed since, still has it in the file: read it with one `grep -i -m1 -A2 'resolves bail' <plan path>`, never the whole plan. No bail id on those lines counts as not naming it. On a resume, § State router routes here:

- **`reentry_pending` set and pin unchanged.** A re-entry was written but START never finished it. Dispatch START with `RE-ENTRY: <reentry_pending>` again. With the pin changed, a newer plan landed first: route it by the bullets below.
- **Pin unchanged, `bail` unresolved.** Never dispatch. Re-post the Task comment if the Task carries none for `bail.id`, then re-render the stop message.
- **Pin changed, `bail` unresolved, and the new plan's `resolves bail` names `bail.id`.** This is a planned re-entry. Write one `ship_state_update` with:
  - `bail_resolved_by`: the new version;
  - `reentry_pending`: the bail id, which START's § Re-entry step 4 clears;
  - the new `plan_path`, `plan_comment_id` and `plan_version`;
  - `phase_checkpoint: null`;
  - `standards_reviewed_sha: null`, because the revised plan's `standards exceptions` can change what an earlier pass cleared;
  - `gate_rounds_budget_base`: the current `gate_rounds_total`, so the revised plan starts with a full round budget while `gate_rounds_total` stays monotonic;
  - `plan_supersede_events`: the existing list with `{from, to, bail: <id>}` appended;
  - for a `blocker-closed` bail, `stacked_on_pr: null`, so the run no longer stacks on the closed PR.

  Then dispatch START with `RE-ENTRY: <bail id>` in its prompt (`${CLAUDE_PLUGIN_ROOT}/skills/ship/references/start-resume.md` § Re-entry). On its `done`, dispatch BUILD: a null `phase_checkpoint` after a re-entry always classifies to BUILD, never GATE.
- **Pin changed, `bail` unresolved, and the new plan does not name it.** Re-post the Task comment if the Task carries none for `bail.id`, then stop with `## Action needed`: plan v<N> does not resolve bail `<id>`, so re-run `/sy:spec <task>`, which revises against any bail no plan has resolved yet.
- **Pin changed, no unresolved `bail`.** The plan was revised by hand mid-run. Re-enter as above, without `bail_resolved_by`, with `reentry_pending` and the `RE-ENTRY` value set to `plan-revised`, and with `bail: null` in the appended supersede event.

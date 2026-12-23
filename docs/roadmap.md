# Roadmap

This is the source of truth for where Shipyard is going. Update it when a harvest, plan checkpoint or decision changes it.

One foundation, many paths, one shape for outputs.

## Vision and goals

The vision and the goals (P1 to P6, T1 to T3) live in [`docs/vision.md`](vision.md). This page does not repeat them. Each phase below names the goals it serves.

## Why

- Shipyard encodes one workflow (`plan → spec → ship`). Its foundation knows about its callers, so a new workflow means editing the foundation.
- People work in at least three valid ways: spec first, an evolving stack of production PRs, and prototype first. People adopt a tool that fits how they already work.
- PRs are larger than before agents, and many merge without a second reviewer. Review that still happens costs a lot.
- Shipyard is heavy on prose, and the prose grows with almost every fix. Much of it is a state machine written in English.
- Hypothesis: if alignment moves before the code, at the system, epic and spec levels, PR review gets cheaper and post-merge fixes do not rise.

## Principles

1. **Standardise the outputs, not the path.** Each handover has a fixed shape. How a person gets there is their choice. Shipyard's workflows are one paved path, never a requirement.
2. **Generic defaults, repo control.** Everything Shipyard standardises has a generic default. A repo extends or replaces it through one of three patterns: a named repo skill, an overlay file at a fixed path, or extra values merged into a built-in default.
3. **Strong defaults, visible changes.** Every model and effort floor ships at a strong default, and a repo or person may change it in config. A setting below the shipped default is reported where it is set and in the retro, beside PR outcomes. No setting can remove verification obligations or what Shipyard needs to work.
4. **Code only for state the harness owns.** See SY-001. Retro estimates from old transcripts and tool output may parse text, but each parser is marked heuristic, versioned, and reports how often it could not decide.
5. **Evidence first.** Session history and PR outcomes decide what changes first. Rank failures by how often they occur across all classes. A rule that has not failed in real sessions stays as it is.
6. **New text has a budget.** See SY-002.
7. **Advisory before required.** See SY-003.
8. **Plan near, not far.** An epic names its goal and only the next few tasks. A plan can change between PRs, not inside one. Exploration (spike, MVP, prototype) never merges. Every production PR carries an intent record.
9. **Report by approach beyond the group that shared.** Results where Shipyard does worse are published. In discovery collation, the people who shared their files see each other's results by name, with their consent. Anything published beyond that group reports by approach, and only when at least three people use it. Each person sees their own results first.
10. **Cost is a regression metric.** Each phase reports tokens per merged PR and reviewer time next to its gain. Fixed tests give one leaf agent the same input on a schedule, so a change in cost or pass rate comes from Shipyard or the model, not from the mix of work.
11. **Every claim traces to evidence.** Each handover links to the one before it, by ID or path. A claim with no source is an open question, not a decision.
12. **Every path leaves a record.** The record goes to the record store. A path that saves none states why.

## Decisions taken

- Spec and ship are the core at the bottom layer: every task ends in a spec that ship can build. Above them, work is planned in layers: colab shapes epics, `/sy:plan` creates tasks, and spike or MVP harvests create more tasks. doit, prototype first and an evolving stack are other paths to a shippable spec.
- The core/workflow split stays inside one `sy` plugin, with internal layers. The validator enforces the direction of dependency.
- `/sy:colab` replaces `/sy:whiteboard`. Joining a colleague's spec is a colab mode, not a separate skill.
- Every `/sy:doit` run has a tracker ticket. doit creates one when none exists.
- Shared specs are drafted in a spec store. Claude Docs is the first backend. At sign-off, a frozen export goes to the record store.
- Handover records live in a record store, not in the code repo. The store is a thin seam with the tracker seam's pattern, so each team keeps the store it already uses. The default adapter is the tracker: a versioned attachment on the issue, plus a comment with the human summary and a pointer. A git-folder adapter keeps records as files at fixed paths. Agents fetch a record by ID when they need it. Living knowledge of the system stays in the codebase.
- Discovery, the team synthesis and the regular retro are three modes of one skill, `/sy:retro`, on one collector.
- The core split is designed with `/sy:doit` as its second workflow. Ship's build, gate and handoff become reusable phases.
- The spec check and the PR review are modes of `/sy:standards` and `/sy:pr`, not new commands.
- Every escalation has one shape: options, a recommendation and the evidence, posted where the work is. Only the owner decides.
- Shipyard shares its handover formats with other teams' tools, not its workflow. The formats fix what each handover holds; each repo sets its exact shape. An acceptance check is never limited to a Given/When/Then scenario.
- `plan_file` keeps its heading parser until Phase 6 makes it a record-store read by ID.
- The transition table runs first as an observer. Run state moves to an append-only event log only when the observer data supports it.
- Evaluation has two parts. Fixed tests run weekly on the costliest leaf agents. Retros measure real work. Replays of whole past tasks are out of scope. `claude plugin eval` runs the fixed tests.
- Ship's BUILD and GATE workers can each run as a separate process on another claude.ai seat (`accounts.workers`), with their usage rolled up across accounts. Delivered.

## Handover formats

Each step hands the next one a record. Records live in the record store (the tracker by default). Phase 6 makes each one a named format in core, with a shape each repo can set. Every path, Shipyard's or a person's own, should end in these formats.

| Handover | What it holds | Why it exists |
|---|---|---|
| Context pack | The problem, who it affects, the result it should change, and pinned links to the evidence. | It starts every flow, and the outcome check measures against it. |
| Evidence record | A research or spike result: the question, the success bar set before the work, the method, the results in both directions, the verdict and the limits. A research answer is its light form: the question, the direct answer, citations, confidence, and what could not be verified. It has no success bar. | Decisions rest on evidence, not opinion. It states the sample and the uncertainty. |
| Analysis record | A fixed core: the question, scope and audience; what is not in this version; the result, each headline number with a one-line method; each target, marked met or not met; the assumptions and who decided each; the checks run; the caveats; how to reproduce it. It adds the sections its output type needs, agreed when the run starts. One source fills a human view and an agent view. | An analysis is trusted for its checks and assumptions, not its look. The next person or agent needs both without asking. |
| Decision record | The options, the choice, why the others lost, and the evidence it cites. | A later reader sees why. A decision reopens only with new evidence. |
| Plan brief | The goal of an objective or epic, and its next few tasks. Each re-plan posts the whole current plan as a new version and never overwrites the last. | Every task traces back to the reason for it. |
| Spec | What we build and why, the main choice and the best rejected option, scope, interfaces and rules, what is left to the implementer, the acceptance checks, and what could not be verified. It has a length limit. | It is the one sign-off before the build. Ship builds from it. |
| Acceptance check | One check with an ID and a kind: a scenario, a metric against a baseline and threshold, an output against a reference with a tolerance, or a pipeline run. | Every check maps to the proof that it passed. |
| Escalation | Options, a recommendation and the evidence. Only the owner decides. | An agent asks when nothing written answers the question. It never guesses. |
| PR record | The intent record (what and why, written from the code when there is no spec), the proof for each acceptance check, and what the reviewer should look at. | A reviewer reads the why first, then the proof. |
| Run and retro records | Per run: time, tokens, cost, review rounds, bails and interventions. Per retro: each change as a hypothesis, with its metric and status. PR outcomes are read from the forge, not from transcripts. | Approaches are compared by outcome. We keep only changes that moved their metric. |
| Outcome check | After release, whether the result named in the context pack changed. | It shows whether the work made a difference. |

## Planned paths

These are the paths Shipyard is building toward. Work that fits one of them is not a gap; it is a path not built yet.

- **`/sy:colab`** replaces `/sy:whiteboard`. Two or more people and their agents work a problem, a brief or a spec in a shared space. Any person can lead, and the lead can switch. It writes no production code, and writes its final record only where the person names it. It has three modes:
  - *Problem mode* (today's whiteboard): work one fuzzy problem out to a decision record.
  - *Shaping mode*: shape a broad objective into a plan brief, usually one or more epics, for `/sy:plan`. Claude grounds its view in cited evidence, gives an honest opinion, maps other people's views to the draft, revises when pushed back, and asks only real forks. It converges on a short ordered summary, then the full brief, and explains how it split the work.
  - *Join mode*: a colleague and their agent review one spec. A catch-up brief comes first, then questions, then gaps backed by code or a rule. Agents settle what evidence can settle; people make the value judgements.
  - Hand-offs: `/sy:spec`, `/sy:doit`, `/sy:plan`, `/sy:spike`, `/sy:mvp`, or a record with no hand-off.
- **`/sy:spike`** answers a question, a new idea's or a roadmap's, with throwaway work and ends in an evidence record. Research that ends in an evidence record, with or without a spike, fits this path.
- **Research question** (planned; no skill name yet) answers one question in one session. It is read-only, and every claim is checked against the source. It ends in a research answer saved to the record store: a comment on the ticket the question belongs to, or a new ticket. It is not a spike (no success bar, no experiment) and not an explain (no layered doc).
- **`/sy:mvp`** builds a working reference that never merges, then harvests it into tasks with a coverage manifest. Prototype-first work fits this path.
- **`/sy:report`** runs an analysis from question to hand-over: a plan as cards, a draft built up in layers, adversarial readers and comment rounds on each layer, and an analysis record at the end. Work that ends in a report, a dashboard or a dataset, not a PR, fits this path.
- **Evolving stack** keeps a chain of production PRs open with `gh stack`, each reviewed and merged in order. Ship can open a stacked PR on a parent branch.
- **`/sy:doit`** takes a small task from ticket to a mergeable PR in one session: a short spec, a build, the full gate and a handoff. Merge stays user-authorised. Larger or riskier work goes to `/sy:spec`, with the draft attached.

## Phases

`/sy:plan` details each phase when it starts. Phase 0 goes first. Phases 1 and 2 run in parallel after it. Phase 3 needs at least three approved discovery files. Phases 4 to 8 do not wait for Phase 3; its team review can change them later. Phase 6a comes before Phase 4. Phases 5 to 8 run in order, beside Phase 4. Phase 9 needs the Phase 6 formats and the context pack piloted in Phase 8.

### Phase 0: Fix the basics

Status: shipped, and passed on the error rate of Shipyard's own tools, which fell. Still open: errors from other tools rose, and the seam count and some word budgets are above their first baseline, although total words fell.

- Goal: remove the blockers that slow every later phase, and start the data later phases need. Serves P2, P6, T3.
- Fix the most frequent tool-boundary failures: accept prefixed and bare agent names, one type per tool argument, parent folders for downloads. Delete the prose that worked around them.
- Add a layer-seam check in count mode: the count of workflow names in core can go down, not up.
- Mark every agent-written PR comment, and add a session-ID trailer to the PR description and the squash message. It is on by default; a repo can turn it off, and links then come from branch, SHA and PR-creation evidence.
- Add the per-phase word budget to the validator.
- Add one weekly fixed test for the costliest leaf agent, with synthetic fixtures. A repo adds its own cases at a fixed path.
- Done when: tool errors per 1,000 calls go down, seam count and budgets do not rise, agent comments are marked, and the fixed test has a baseline. A phase with no baseline entry fails the check.

### Phase 1: Make Shipyard leaner

Status: mostly shipped. Refusing illegal transitions and moving run state to an event log wait for observer data.

- Goal: make the most frequent failures impossible, and delete the prose that describes them. Serves P4, P5, T3.
- Rank failure classes from session history.
- Write the transition table as data. Run it as an observer first: log violations, refuse nothing.
- Replace the generic state update with event verbs (for example `phase_dispatched`, `gate_round_recorded`, `bail_recorded`). They log illegal transitions now and refuse them only once the observer data supports it. The generic update may not write the fields the verbs own. Delete the prose each verb replaces.
- Keep a change to the gate's stopping rule out of the observer change. Compare old and new decisions on the same runs first.
- Move run state to a tool-written event log when the observer data supports it.
- Give each invariant a stable rule ID that agents cite.
- Lower word budgets as prose goes. Per-agent deny-lists are replaced by one guard hook that fails closed, derives its write set from the tools' own read/write tags, and is tested against the old grants. The guard also enforces each dispatch's model and effort, so the prose describing it goes.
- `/sy:afk` makes a session safe to clear before an idle gap, so the first turn back does not rewrite the whole cache.
- Done when: loaded words, agent-listing tokens, tool errors and illegal transitions go down, while bail rate and gate rounds do not rise.

### Phase 2: Learn how each of us works

Status: done.

- Goal: get evidence of how each person works, linked to PR outcomes, so the standard outputs come from the team. Serves P2, T2.
- `/sy:retro` discovery mode runs on each person's machine. Code builds the session table, links sessions to PRs, and pulls PR outcomes from git and GitHub. A cheap model classifies every session from its digest.
- An interview after the analysis fills a fixed schema. Unknown fields stay unknown. Nothing leaves the machine before the person approves it.
- Approaches are recorded in the person's own words first, beside a label, and a session may have more than one stage. The team names them in Phase 3.
- Links from a session to a PR need the repo, and the session must overlap the PR's lifetime. A PR URL that is only mentioned is not a link. Unpriced or unlinked work is reported as unknown, not as zero.
- The retro also reads what each person's own skills do, and tags review comments by the standards rule they enforce.
- Done when: at least three people have an approved discovery file.

### Phase 3: Agree as a team

Status: `/sy:retro collate` pools every window per person in code, with forked chats deduped, outcomes and a team estimate per measure, signature head counts, drift and leak reports; grouping approaches and agreeing the practice list are planned.

- Goal: pool the discovery files into one view of how the team works, and confirm or change with the team what Phases 5 to 8 build. Serves P2, P3, T2.
- `/sy:retro` team mode pools in code, groups approaches, names the outputs each approach produces, ranks pain points by how many people they affect, and agrees a short practice list backed by outcome data.
- Done when: the team has named its approaches and practice list, and each item of Phases 5 to 8 is confirmed, changed or dropped here. "Insufficient evidence to compare" is a valid result for an approach; the team can still agree handover requirements without claiming one approach performs better.

### Phase 4: Regular retros

Status: planned.

- Goal: a cheap, repeatable retro that shows whether a change worked. Serves P4, T2.
- `/sy:retro` retro mode runs at a cadence each team sets. Code flags outliers, bail causes, token sinks and fixed-test changes. Each proposal is a hypothesis with a metric. The next retro checks it.
- Each workflow's end writes a run record from the event log, plus at most three friction items. Records stay local until approved.
- Bails record one cause from a fixed list. A hypothesis ledger tracks changes.
- Done when: two consecutive retros run, and the second checks the first one's hypotheses.

### Phase 5: Same outputs, any path

Status: started. `/sy:report` has shipped. The rest is planned: the intent record, the escalation protocol and `/sy:pr review` start as advisory checks.

- Goal: every spec meets the repo's standards, and every PR and escalation arrives in the same shape, whatever path produced it. Serves P3, P6, T1.
- `/sy:standards review` checks any spec against the spec contract. `/sy:pr review` runs the gate and the repo reviewer on any PR from a clean context, and posts one advisory comment.
- Write the spec contract, the intent record, one collaboration rule on size and risk, the escalation protocol and a standard PR shape. On a PR that arrived with no Shipyard spec, the gate runs with no upstream obligations supplied and says so. An obligation that exists but lacks proof is always reported. Shipyard runs keep the full floor.
- `/sy:report` ends in an analysis record, for work that ends in neither a spec nor a PR. Pilot runs, checked targets and adversarial readers stand in for the gate.
- Repo control: a spec-contract overlay adds sections; `skills.pr` or a template sets the PR shape.
- Done when: both checks run advisory for a month, with noise rate and cost per PR reported.

### Phase 6a: The record store

Status: planned. Comes before Phase 4, whose run records need it.

- Goal: one place to save and fetch handover records, before more ad hoc stores appear (retro zips, local run records). Serves P3, T3.
- Add the record-store seam with the tracker adapter. Introduce the first record format together with its first writer and its first reader. Add a second adapter only when it has a consumer.
- Done when: one format is written by one workflow and read by another through the seam.

### Phase 6: Break out the core

Status: planned.

- Goal: core knows about no workflow, and every handover has a named format. Serves P3, T3.
- Write each handover format in real use as data, with a check tool and a lineage tool. Formats nobody produces yet stay as names. Each format ships with its word cost, so it replaces prose instead of adding to it.
- Extend the record store: store-qualified IDs (for example `jira:PROJ-123/decision-3`) and a status and version on each record.
- Extract one build, gate and handoff interface with `ship` and `doit` as its acceptance cases. Give each workflow a manifest that declares its resume command, checkpoint and approach ID. Move build, gate and handoff into reusable phases. Arrange the repo as `core/`, `phases/` and `workflows/`, and drive the seam count to zero.
- Repo control: a per-format overlay at `.shipyard/formats/<format>.yaml`; a `record_store` key.
- Done when: the seam count is zero, plan/spec/ship runs from its manifest with no behaviour change, and every handover passes its format check.

### Phase 7: A quick path for small tasks

Status: `/sy:doit` built early as an experiment, before the core split.

- Goal: a small task gets from ticket to a mergeable PR in one session, on the split core. Serves P5.
- Give doit its manifest and the Phase 6 formats. Change a shared phase only where doit shows a real gap.
- Repo control: doit size limits are config keys.
- Done when: doit has shipped real tasks on the split core, the gate's shipped default is unchanged, and core needed no new doit-specific edits after Phase 6.

### Phase 8: Work together

Status: planned.

- Goal: two or more people and their agents can work a problem, a brief or a spec together. Serves P1, T1.
- Build `/sy:colab` (see § Planned paths). Start from the smallest protocol that already worked between two people.
- Add a spec-store seam; Claude Docs is the first adapter. Pin a doc version at each sign-off; ship builds from a frozen export.
- Show on each comment whether a person or an agent wrote it. Only a person approves.
- Pilot the context pack: one writer, used on real work.
- Repo control: a `spec_store` key.
- Done when: shaping mode produced a brief `/sy:plan` accepted, and one spec reviewed in join mode shipped from its pinned version.

### Phase 9: Agree formats with other teams

Status: planned.

- Goal: Shipyard and other teams' tools can read each other's handovers, and an outcome check shows whether the work made a difference. Serves P3.
- Agree what each format holds from real use, with another team's templates as input. Add the context pack and outcome check formats. Version every change.
- Each team keeps its record store; store-qualified IDs let tools cite each other's records.
- Done when: one format is written by one tool and read by another, and one outcome check has run against its context pack.

## Out of scope for now

- Fully autonomous ship.
- Automatic or pre-authorised merge.
- Several ships in parallel.
- Splitting Shipyard into several plugins.
- One required team process.
- Replays of whole past tasks. Fixed tests and retros replace them.

## Open questions

- Is the research question its own skill or an answer mode of `/sy:explain`? Both read only and check every claim against the source; they differ in the ending (a saved answer or a layered doc). A separate skill needs evidence that people use the two for different jobs, not only a different ending.
- Which failure classes dominate once the observer counts semantic state errors? Phase 1 answers this.
- How many approaches does the team's data support, at three or more people each? Phase 3 answers this.
- Does a `tools:` grant reach a repo's MCP servers on the current Claude Code? Phase 1 answers this.
- At what evidence threshold do the spec check and the PR review become required?
- How much does a fixed test's cost vary between runs of the same input? Phase 0 answers this.
- Does a fall in a fixed test's cost show up in the cost of real work? Phase 4 compares the two.
- Can a git-markdown spec store serve a team without Claude Artifacts?
- Does a git-folder record store belong in the code repo or a separate repo?
- What exact shape does each handover take, and which acceptance check kinds do data pipelines need? Phase 9 answers this.
- What does a multi-week research thread need? The research question is now a planned path (see § Planned paths). A research thread runs for weeks and ends in documents and decisions, and it may need an evidence record and a ledger like `/sy:mvp`'s. Retro collation answers whether two or more people work this way.
- The session-ID trailer stays on by default and a repo can turn it off. Do links without it cluster by person? Retro collation answers this.

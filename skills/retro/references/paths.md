# Planned paths and handover formats

## Planned paths

These are the paths Shipyard is building toward. Work that fits one of them is not a gap: the path is built, or still to be built.

- **`/sy:colab`**: two or more people and their agents work a problem, a brief or a spec in a shared space. One person drives, and the driver can switch. It writes no production code. It has three modes:
  - *Problem mode* (undecided; `/sy:whiteboard` does this today): work one fuzzy problem out to a decision record.
  - *Shaping mode* (built, on one shared page): shape a broad objective into one or more epics for `/sy:plan`.
  - *Spec review* (built): a colleague and their agent review one posted spec. Gaps need code or a rule; people make the value judgements.
  - Hand-offs: `/sy:plan` from shaping mode, `/sy:spec` from spec review. Problem mode adds `/sy:doit`, `/sy:spike`, `/sy:mvp`, or a record with no hand-off.
- **`/sy:spike`** answers a question, a new idea's or a roadmap's, with throwaway work and ends in an evidence record. Research that ends in an evidence record, with or without a spike, fits this path.
- **Research question** (planned; no skill name yet) answers one question in one session. It is read-only, and every claim is checked against the source. It ends in a research answer saved to the record store: a comment on the ticket the question belongs to, or a new ticket. It is not a spike (no success bar, no experiment) and not an explain (no layered doc).
- **`/sy:mvp`** builds a working reference that never merges, then harvests it into tasks with a coverage manifest. Prototype-first work fits this path.
- **`/sy:report`** runs an analysis from question to hand-over: a plan as cards, a draft built up in layers, adversarial readers and comment rounds on each layer, and an analysis record at the end. Work that ends in a report, a dashboard or a dataset, not a PR, fits this path.
- **Evolving stack** keeps a chain of production PRs open with `gh stack`, each reviewed and merged in order. Ship can open a stacked PR on a parent branch.
- **`/sy:doit`** takes a small task from ticket to a mergeable PR in one session: a short spec, a build, the full gate and a handoff. Merge stays user-authorised. Larger or riskier work goes to `/sy:spec`, with the draft attached.

## Handover formats

Every path, Shipyard's or a person's own, should end in these formats. The second column says how each is written today:

- **data**: code writes and checks it, and its comment or file holds the data;
- **text**: something writes it and a later step reads it, as text under a fixed heading or in a file;
- **planned**: nothing writes it yet.

| Handover | Today | What it holds | Why it exists |
|---|---|---|---|
| Context pack | planned | The problem, who it affects, the result it should change, and pinned links to the evidence. | It starts every flow, and the outcome check measures against it. |
| Working context | data, once shared | The state of work in progress: the aim, the decisions in force, each with its reason and whether a person or an agent settled it, what was ruled out, each finding as a one-line conclusion with its link, the open questions with their owners, and the next step. Until a person types `/sy:afk share`, it stays on the machine that did the work. | A colleague's Claude, on another machine, continues the work without reading a transcript or asking again. |
| Evidence record | text, partly data | A research or spike result: the question, the success bar set before the work, the method, the results in both directions, the verdict and the limits. A research answer is its light form: the question, the direct answer, citations, confidence, and what could not be verified. It has no success bar. | Decisions rest on evidence, not opinion. It states the sample and the uncertainty. |
| Analysis record | text, partly data | A fixed core: the question, scope and audience; what is not in this version; the result, each headline number with a one-line method; each target, marked met or not met; the assumptions and who decided each; the checks run; the caveats; how to reproduce it. It adds the sections its output type needs, agreed when the run starts. One source fills a human view and an agent view. | An analysis is trusted for its checks and assumptions, not its look. The next person or agent needs both without asking. |
| MVP records | text, partly data | The brief, the running ledger, the reference each task ports from, and the manifest that maps every change to a task. | Nothing a throwaway build taught is lost when it is rebuilt. |
| Decision record | planned | The options, the choice, why the others lost, and the evidence it cites. | A later reader sees why. A decision reopens only with new evidence. |
| Plan brief | data | The goal of an objective or epic, and its next few tasks. Each re-plan posts the whole current plan as a new version and never overwrites the last. | Every task traces back to the reason for it. |
| Colab's answers | data | The answers people settled in a planning room, with who settled each. | The plan starts from what people agreed. |
| Spec | data | What we build and why, the main choice and the best rejected option, scope, interfaces and rules, what is left to the implementer, the acceptance checks, and what could not be verified. It has a length limit. | It is the one sign-off before the build. Ship builds from it. |
| Spec review | data | What a colleague found in one spec version. | The next version answers each finding. |
| Acceptance check | data, in the spec | One check with an ID and a kind: a scenario, a metric against a baseline and threshold, an output against a reference with a tolerance, or a pipeline run. | Every check maps to the proof that it passed. |
| Bail | data | Why a build stopped, what it makes wrong in the plan, the fixes that wait, and the branch and PR it leaves. | The next plan version starts from it and does not find the reason again. |
| Findings and rulings | data | Each review finding, and what was decided about it and why. | A finding is settled once, and the next round knows it. |
| Escalation | planned | Options, a recommendation and the evidence. Only the owner decides. | An agent asks when nothing written answers the question. It never guesses. |
| PR record | text, partly data | In the PR's description, what changed and why. In a comment, the reviewed commit, and the result and proof of each acceptance check. Planned: the intent record (what and why, written from the code when there is no spec). | A reviewer reads the why first, then the proof. |
| Run and retro records | text, partly data | Per run: time, tokens, cost, review rounds, bails and interventions. Per retro: each accepted change as a hypothesis, with its measure and verdict. PR outcomes are read from the forge, not from transcripts. | Approaches are compared by outcome. We keep only changes that moved their metric. |
| Outcome check | planned | After release, whether the result named in the context pack changed. | It shows whether the work made a difference. |

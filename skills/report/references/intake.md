# INTAKE: settle the question, the reader and the definitions before anything is planned

An analysis goes wrong first at intake: it answers a question nobody asked, for a reader at the wrong depth, using a definition the consumer does not use. Settle all three here, where a correction costs one answer.

## 1. Premise and prior work

Before the first question, check the analysis is still needed. On fresh `origin/main` of the host repo, search for prior work that already answers it: `find-issues` over the summary and labels, the newest `# Report ledger` on sibling Tasks, the host repo's docs, and earlier artifacts the Task links. When it is answered already, stop with a status naming the evidence, then one `AskUserQuestion`: close the Task with the evidence, continue anyway, or change the goal. Write nothing to the tracker before the answer. On a resume with a `# Report ledger` present, skip this step.

Read durable memory too (`memory_list`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`): a lesson about a data source or a definition enters the brief as a known anchor.

## 2. What the brief must carry

Draft every answer from the Task, its links and the prior work first. Ask only for what is still missing. The brief has:

- **rigour**: quick investigation or production report (`SKILL.md` § Rigour). Ask this first: it sets how much of the rest the run needs;
- **question**: the one question the analysis answers, in the consumer's words;
- **audience and depth**: who reads it, what they already know, what they will do with it, and how deep each part goes. When there is more than one audience, name each one and its depth. An internal version is full depth; it is never a copy of an external one;
- **consumer definitions**: every metric, threshold and term that mirrors how the consumer measures something, confirmed by the person and never inferred. A guessed definition is an `Assumption:` line and an open question until it is confirmed;
- **targets and floors**: each number the result must reach or hold, such as a sample size, a coverage or an accuracy. Each one is checked and marked met or not met at HANDOVER;
- **data anchors**: where each source lives, as a path, a dataset name, a task id or a data dictionary. When more than one source could serve, such as two tasks that both hold parcels, the person picks it. The agent never picks one on its own;
- **comparisons**: for each comparison the result makes, its numerator, its denominator and its population, such as a per-survey rate or a national count. The person confirms each one. It is a consumer definition, so a guess is an open question;
- **output type and its record extras**: what the analysis produces, and the sections the hand-over record adds for that type beyond the core in `handover.md`. Shipyard holds no list of output types: the person names the type, and the two of you agree its extra sections here;
- **glossary source**: the skill `skills.glossary` names, when it resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md`). Otherwise the host repo's glossary or term index (a docs corpus, a `glossary.md`, a terminology tool), found by searching the host repo. When none exists, the plan's format lane starts one;
- **done when**: the deliverable and who signs it off;
- **hand-over reader**: who uses the result next. When it is anyone but the person, the release includes an outputs bundle (`handover.md` § Release).
- **full runs**: whether full runs start on their own after their pilot (the default), or wait for the person's go on the method (`plan.md` § Start without sign-off).

Test each definition and target for a second reading (a count or a mean, per item or overall, which population) and ask the person to pick when one exists. Ask for the missing items in batched `AskUserQuestion` calls of up to four (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/user-interaction.md`). After rigour, put a definition or an audience question first: those are the answers that most often reset a plan later.

## 3. Post the brief

**Task given.** Show the drafted brief, then one `AskUserQuestion` to approve it, naming the mutations below. On approval, post it as the first `# Report ledger` entry via `post-comment`. `human` is the brief above, tightened with `/sy:tighten`. `agent_detail` is the ledger snapshot (`review.md` § Ledger). Never rewrite a body the user wrote: the brief completes it.

**Free-text goal.** Choose the parent Epic with `find-issues` and `AskUserQuestion`, show the drafted brief, and create the Task only on explicit approval: `create-issue` with `parent`, the brief as its body.

Name the mutations at the approval point, so the go-ahead covers them by name: the brief comment, `set-status` the Task `in-progress`, `assign` it to yourself, the branch `<task>/<slug>` and its worktree under the resolved `worktree.root`, and the first run-state write. Then route to PLAN.

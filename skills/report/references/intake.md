# INTAKE: settle the question and the data before anything is planned

## 1. Premise and prior work

With a `# Report ledger` present, skip this section.

Before the first question, check that the analysis is still needed. On fresh `origin/<default_branch>` (`get_config {"key": "default_branch"}`) of the host repo, search for work that already answers it: `find-issues` over the summary and labels, the newest `# Report ledger` on sibling Tasks, the host repo's docs, and earlier artifacts the Task links. When it is answered, stop with a status naming the evidence, then one `AskUserQuestion`: close the Task with the evidence, continue anyway, or change the goal. Write nothing to the tracker before the answer.

Look too for an earlier analysis's outputs, code and caches. Reuse numbers that cover part of the question when their inputs' hashes match; otherwise compute again and compare. Before you score the same items again, read how the earlier work scored them, and record any difference as an `Assumption:` line. Say that data must be fetched or computed only after looking there.

Read durable memory (`memory_list`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/memory.md`): a lesson about a data source or a definition enters the brief as a known anchor.

## 2. What the brief must carry

Draft every answer from the Task, its links and the prior work first. Three fields are settled before the brief is approved: the **rigour**, the **question**, and the **data** (the anchors, and each comparison and consumer definition the first numbers rest on). Show any other as your draft or `not set yet`, offered as "set now, or later?", and settle it just before the step that needs it: the reader and depth before the content layer goes to its readers, the hand-over reader before a release.

- **rigour**: `quick` or `production` (`SKILL.md` § Rigour), never left blank;
- **question**: the one question the analysis answers, in the consumer's words;
- **audience and depth**: who reads it, what they already know, what they will do with it, and how deep each part goes. Name each audience and its depth when there are several. An internal version is full depth, never a copy of an external one;
- **consumer definitions**: every metric, threshold and term that mirrors how the consumer measures something, confirmed by the person. A guess is an `Assumption:` line and an open question until then;
- **comparisons**: the numerator, denominator and population of each comparison the result makes, such as a per-survey rate or a national count. Each is a consumer definition;
- **targets and floors**: each number the result must reach or hold, such as a sample size, a coverage or an accuracy;
- **data anchors**: where each source lives, as a path, a dataset name, a task id or a data dictionary. When more than one source could serve, the person picks;
- **output type and its record extras**: what the analysis produces, and the sections its record adds to the core in `handover.md`. There is no fixed list of types: the person names the type, and you agree its extra sections here;
- **glossary source**: the skill `skills.glossary` names, when it resolves non-null (`${CLAUDE_PLUGIN_ROOT}/skills/shared/references/glossary.md`); otherwise a glossary or term index you find in the host repo (a docs corpus, a `glossary.md`, a terminology tool); with none, the plan's format card starts one;
- **done when**: the deliverable and who signs it off;
- **hand-over reader**: who uses the result next;
- **full runs**: whether they start on their own after their pilot (the default) or wait for the person's go on the method.

Test each definition and target for a second reading (a count or a mean, per item or overall, which population), and ask the person to pick when one exists. Ask for missing items in batched `AskUserQuestion` calls, definitions first: that answer most often resets a plan later.

## 3. Post the brief

**Task given.** Show the drafted brief, then one `AskUserQuestion` to approve it. On approval, post it as the first `# Report ledger` entry (`review.md` § Ledger), with the brief as `human` too. Never rewrite a body the user wrote: the brief completes it.

**Free-text goal.** Choose the parent Epic with `find-issues` and `AskUserQuestion`, show the drafted brief, and only on explicit approval `create-issue` with `parent` and the brief as its body. Then post the first `# Report ledger` entry the same way.

The approval question names each mutation it covers: the brief comment or the new Task, `set-status` the Task `in-progress`, `assign` it to yourself, the branch `<task>/<slug>` and its worktree under the resolved `worktree.root`, and the first run-state write. When the analysis code belongs in another repository than the session's, make the branch and worktree there. Then route to PLAN.

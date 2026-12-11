# REVIEW: adversarial readers first, then the person, once per layer

Each layer is read by agents who are told to find fault before the person sees it, so that the person's comments go on judgment rather than on defects an agent could have caught.

## Readers

Dispatch each reader as a fresh `general-purpose` agent at this session's model, with the paths of what it reads (`cards.md` at PLAN; `report.md`, `report.filled.md` and `out/*.json` at a layer), the brief, the style contract, and the ledger's decisions and answered questions, so it does not re-open what is settled. A re-read resumes the same reader with only the changed sections and the findings they answer. At quick rigour only the claims reader runs (`SKILL.md` § Rigour). Readers cannot see pixels: give them each figure's source and its `sy:img-inspector` verdict. When a parallel dispatch is refused, dispatch each reader in its own message. Brief it: do not praise; for each section, state its claim in one sentence; name each word or step you could not follow; return PASS or FIX per section, with the fix. Dispatch them in parallel.

- **Readability and explainability** runs on every layer and every plan. It reads as the brief's audience at the brief's depth. It flags any term not in the glossary or not standard in the field (with a glossary skill, from its `check` mode over the draft), any method a reader could not reproduce from the text, any number without its denominator, and any step in an argument that is assumed.
- **Claims** runs on every layer. It checks four things:
  - each number equals its source key in `out/*.json`;
  - the same key gives the same value in every section;
  - each comparison, ranking or quantifier ("best in every class") holds over its rows, with any rows that fail it named;
  - no claim is stronger than its evidence;
  - each cause given for a result, such as why one site is high, was checked against the data. An unchecked cause is written as a hypothesis, with the check that would test it.

  On a model-judge result, it also audits the prompt for leaks.
- **Bias and baseline** runs on the content layer, and again on any layer that adds a population, a denominator or a variant. It looks for a reading direction that treats an older method as ground truth, examples that do not show the point they are said to prove, and a population filter the text does not state.

Fold the fixes in before the person sees the layer. A finding is fixed, or the content it concerns is left out. A caveat never stands in for a fix. Re-read the changed sections once. When a reader still returns FIX after that second pass, fold what you can and list the rest in a "Review findings still open" section of the layer. A question a reader raises that only the person can answer goes into Open questions. When a fix changes a headline or the answer, say so in the next status turn. When a fix would undo an earlier pass's fix, the brief's audience decides. When the audience does not settle it, it goes into Open questions.

When the result rests on judging a sample of images, such as roofs, parcels or model outputs, `sy:img-inspector` is the wrong check: it reads layout and labels, not the domain. Offer the person a review page as the default. It shows the sample with filters for each stratum the analysis compares, such as site or arm, and one way to label each item. The person's labels go into `out/` as data, and the report cites them like any other source. A model judge on images is offered only next to the review page, never in its place. Run it first on items the person has labelled, and use it only when it agrees with the person's labels better than chance. A judge that cannot tell the flagged items from the others has no signal. Drop it, and say why.

The page itself is inspected by `sy:img-inspector` from headless screenshots of the published page at desktop and phone width, in light and dark, with every disclosure open.

## Comment rounds

Publish the layer privately and tell the person it is ready for comments, in the current comment mode (§ Comment modes). Then, for each round:

1. Read every comment on the artifact, replies included (the artifact comment tools). Read the Open questions answers the same way.
2. List each comment as a delta: the comment, the change it asks for, done or not done. A relabel is not a done removal or rewrite. Check each done item against the republished artifact itself, not against the label.
3. Make the changes, republish, and reply to every comment thread with what changed. Check any number in a reply as the claims reader would check it. Resolve a thread only when its delta is done and it has your reply; never resolve a thread without one. When the thread already holds your earlier reply, the reply tool refuses a new reply unless it carries that reply's id as `continues_reply_id`. A refused reply is sent again with that id, never dropped.
4. Answer an Open question in the artifact, not in chat. Move it to Decisions when the person answers, and record the answer in the ledger.

A comment that asks for new scope is not a defect in the layer: it becomes a board change (`plan.md` § Changing the board), and the round does not wait for it. A round closes when every thread is done and replied to, and the person says the layer is right or says go on. Then BUILD starts the next layer for those sections. The person can release a version at any layer (`handover.md` § Versions).

## One session answers the comments

Only the session that drives the task reads and answers its artifact comments. A second session open on the same task, such as a resumed or forked copy, posts duplicate replies. At the start of each round, read the task's session record (`ticket_session {"ticket": "<task>"}`). When it names another session, answer no comments, and tell the person which session owns them. Just before each reply, read the thread again, and do not reply when it already holds a reply after the person's last comment.

## Comment modes

The person works with the artifact in one of two modes, and switches with a word in chat or in a comment:

- **Live** (the default): each comment is a round of its own. Act on it when it arrives: make the change, republish, reply, and resolve the thread. Use it for a quick fix or a single question.
- **Collect**: the person comments across the whole document first. Act on nothing, and do not reply to the comments: the status line counts them. A placeholder reply adds noise, and the tool then refuses the real reply. When they say go, collate first: group the comments by section, merge the ones that ask for the same change, and pair the ones that conflict or answer each other. Put a conflict the person must settle into Open questions. Then work the rest as one round, reply to each thread, and go back to live mode. One go covers every comment collected so far. Mode stays collect after the round only when the person said so.

A full pass over a layer is cheaper in collect mode: most of a round's cost is a fixed re-read of the whole context. Say so once, when the first layer is published. Record the mode in the run-state, and show it in the status line.

## Ledger

Each `# Report ledger` entry is a `post-comment` whose `human` half says what changed. Its `agent_detail` is a full snapshot in one fenced block:

```text
version: <n>
phase: <INTAKE | PLAN | BUILD | REVIEW | HANDOVER>
layers: <section>: <1 | 2 | 3 | dropped>, one per section
brief: <comment id | none yet>
style_contract: <path in board/ | none yet>
record_extras: <the sections this output type adds>
decisions:
- <decision>: <reason>
assumptions:
- <assumption>: <decided by agent | open question id | answered: ...>
artifacts:
- <name>: <url>; version <v>
data:
- <path>; rows <n>; sha256 <h>
head: <sha>
```

Post an entry at a phase change, a board change, a decision, a comment-mode change, a dataset landing, or an artifact's first publish. A posted entry is never edited: a correction is the next entry.

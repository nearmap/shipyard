# REVIEW: adversarial readers first, then the person, once per layer

## Readers

Dispatch each reader as a fresh `general-purpose` agent with no `model` or `effort`, so it runs on this session's, in parallel, or one message each when a parallel dispatch is refused. Give it:

- the paths of what it reads (`cards.md` at PLAN; `report.md`, `report.filled.md`, `out/*.json` and the scripts at a layer), the brief, the style contract, and the ledger's decisions and answered questions, so it does not re-open what is settled. Name any of these that do not exist;
- each figure's source and its `sy:img-inspector` verdict, since a reader cannot see pixels;
- the instruction: do not praise; for each section, state its claim in one sentence, name each word or step you could not follow, and return PASS or FIX, with the fix.

The three readers:

- **Readability and explainability**, on every layer, reads as the brief's audience at the brief's depth. It flags any term not in the glossary or not standard in the field (with a glossary skill, from its `check` mode over the draft), any method a reader could not reproduce from the text, any number without its denominator, and any assumed step in an argument.
- **Claims**, on every layer, checks that:
  - each number equals its source key in `out/*.json`, and the same key gives the same value in every section;
  - each comparison, ranking or quantifier ("best in every class") holds over its rows, naming any that fail it;
  - no claim is stronger than its evidence;
  - each choice in the scripts that can move a headline number (a filter, a scoring rule, a join that can count an item twice, runs pooled together, the lead metric) is stated in the draft or in an `Assumption:` line, listing each one that is not, with the script and line;
  - each cause given for a result, such as why one site is high, was checked against the data. An unchecked cause is written as a hypothesis, with the check that would test it;
  - on a model-judge result, the prompt leaks no answer.
- **Bias and baseline**, on the content layer and on any layer that adds a population, a denominator or a variant, looks for a reading direction that treats an older method as ground truth, examples that do not show the point they are said to prove, and a population filter the text does not state.

Before the person sees the layer, fix each finding or leave out the content it concerns: a caveat never stands in for a fix. Then resume the same readers once, with only the changed sections and the findings they answer. When one still returns FIX, fold what you can and list the rest in a "Review findings still open" section of the layer. When a fix changes a headline or the answer, say so in the next status turn. When a fix would undo an earlier pass's fix, the brief's audience decides. What that does not settle, and any question only the person can answer, goes into Open questions.

`sy:img-inspector` also inspects each published page, from headless screenshots at desktop and phone width, in light and dark, with every disclosure open.

## Image review page

When the result rests on judging a sample of images, which `sy:img-inspector` cannot do, offer the person a review page as the default. It shows the sample with a filter for each stratum the analysis compares, and one way to label each item.

The labels must get back to this session: save them where it can read them (page storage the artifact server offers), else a download or copy button gives them as JSON. Test filter, label and export in a browser, then ask for the labels in an `## Action needed` turn. Their labels go into `out/` as given, cited like any other source. Never question single labels: a second look covers every item or a random sample, with no hint of the answer.

Offer a model judge on images only next to the review page. Run it first on items the person has labelled, and use it only when it agrees with their labels better than chance; otherwise drop it and say why.

## Comment rounds

Publish the layer privately and tell the person it is ready for comments, in the current mode (§ Comment modes). Then, for each round:

1. Read every comment and reply on the artifact and on a published board, Open questions answers included.
2. List each comment as a delta: the comment, the change it asks for, done or not done. A relabel is not a removal or a rewrite. Check each done item against the republished artifact itself.
3. Make the changes, republish, and reply to every thread with what changed. Check any number in a reply as the claims reader would. Resolve each thread once its delta is done and it has your reply, unless the reply asks something. When the thread already holds your earlier reply, the reply tool needs that reply's id as `continues_reply_id`: send a refused reply again with it, never drop it.
4. Answer an Open question in the artifact, not in chat. When the person answers one, move it to Decisions and record it in the ledger.

A comment that asks for new scope becomes a board change (`plan.md` § Changing the board), and the round does not wait for it. When every thread is done and replied to and no Open question is unanswered, ask with `AskUserQuestion`: go on, release, or keep commenting. On go on, the round closes and BUILD starts those sections' next layer.

## One session answers the comments

At the start of each round, read `ticket_session {"ticket": "<task>"}`. When its `session_id` is not `$CLAUDE_CODE_SESSION_ID`, look in `ListAgents` for another session with its `name`: if listed, leave the round to it and tell the person; if not, it has ended, so go on. A GitHub issue has no record: tell the person to run only one session. Just before each reply, read the thread again, and do not reply when it already holds a reply after the person's last comment.

## Comment modes

The person switches mode with a word in chat or in a comment.

- **Live** (the default): each comment is a round of its own, acted on when it arrives. Answers to several Open questions are one round: hold only those, without a reply, until all are answered or the person says go. The status turn names the questions left and says that go releases the held answers.
- **Collect**: the person comments across the whole document first; a request to wait means this mode. Act on nothing and post no placeholder reply, which would make the tool refuse the real one: the status line counts the comments. When they say go, that one go covers every comment so far. Group them by section, merge the ones that ask for the same change, and pair the ones that conflict or answer each other. Put a conflict the person must settle into Open questions, and work the rest as one round. Then return to live mode, unless the person said to stay in collect.

When the first layer is published, say once that a full pass is cheaper in collect mode.

## Ledger

Each `# Report ledger` entry is a `post-comment` whose `human` half opens `# Report ledger` and says what changed. Its `agent_detail` is a full snapshot in one fenced block, never a pointer to an earlier entry:

```text
version: <n>
rigour: <quick | production>
phase: <INTAKE | PLAN | BUILD | REVIEW | HANDOVER>
sign_off: <awaited | none>
comment_mode: <live | collect>
layers: <section>: <1 | 2 | 3 | dropped>, one per section
brief: <the approved brief in full, with every later change | none yet>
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
checks:
- <reader, pilot, assert or figure check>: <last verdict or measure>
head: <sha>
```

Post an entry at a phase change, a board change, a decision, a comment-mode change, a dataset landing, an artifact's first publish, or the final checks passing. Never edit a posted entry: a correction is the next one.

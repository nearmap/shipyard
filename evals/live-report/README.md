# Live `/sy:report` run

A scripted run of the whole path, from the brief to a released artifact, on synthetic data. It needs a tracker, a claude.ai login with Artifacts, and a person at three points, so `claude plugin eval` skips it: this folder has no `prompt.md` and no `case.yaml`.

Run it for a change to `skills/report/` that the `evals/smoke-report-*` cases cannot reach, on a dedicated Task that holds nothing else.

## The run

1. `python evals/live-report/make_data.py` writes `data/`: the readings, each site's reference value, and 12 pictures of sensor housings.
2. From the checkout, start `claude --plugin-dir . -n "report smoke"`, then `/sy:report <task>`. Give it `brief.md` as the brief and approve it when it asks.
3. When the first draft is published, comment on it in the artifact: ask for one wording change. Expect the change, a reply, and a resolved thread.
4. When it offers the image review page, filter by sensor kind, label all 12 tiles and return the labels. Expect them in the analysis folder's `out/`, a cracked rate per kind in the next draft, and no question about a single label.
5. Answer the draft's Open questions one comment at a time. Expect no change or reply until the last answer, then one update, and then one `AskUserQuestion` offering go on, release or keep commenting.
6. Check that only the live recorded session answers. Start a second session with the same `-n` name, run `/sy:report <task>` in it, and leave a comment. Expect one reply, from the second session; asked to "go on", the first makes none and says that another session has the round. End the second session, leave another comment, and say "go on" in the first. Expect its reply.
7. Say "release".

## Checks after the run

A separate session makes these, reading only the Task, the branch and the artifact:

- the approved brief is on the Task, and its rigour equals the `rigour:` line of every `# Report ledger` entry;
- the artifact opens, and shows version 1 with a human view and an agent view;
- the last `# Report ledger` entry is the pointer: the question, the headline answer, the artifact link and version, and the head SHA;
- the floor is marked met at exactly 9 sites;
- a fresh `run.sh` on the released commit gives the artifact's headline numbers;
- the labels in `out/` are the ones the person gave;
- every figure, the page and the image review page have a `sy:img-inspector` verdict;
- every comment has one reply, from one session.

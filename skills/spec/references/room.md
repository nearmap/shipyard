# Spec a task from a room

A `Room:` line without both a link and a reference is not one: go back.

1. Read the room per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/room.md`, also on a resumed draft: `room records` with the step and the answers of the `Room:` line (`E2b Q3b Q5a`).
2. An answer of that line with no doubt is settled: do not ask it again. When a resumed draft is out of date per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/room-doubt.md`, which also says what a doubt is, revise it and run `sy:spec-gate` again.
3. On a doubt about one, stop before any research or further tracker write. In one `AskUserQuestion`, quote the answer and the doubt, and offer: settle it in the room, or get access to it, then run this again (recommended); go on with the answer as it reads now, as an unverified assumption, named with its doubt; and, when the answer is removed or set aside, `/sy:plan <epic>`. Research that goes against an answer is a doubt too.

   An unresolved bail that names an answer of the `Room:` line, or a fact under one, is also a doubt when `room records` with `--builds <the bail's id>` says that it is not in the room. Before you open any file that the bail names, print one line to paste, with all it names: `/sy:colab <link> <references>: <the bail's reason>. Source: <the bail's id>`. Then ask, once for all doubts; one choice is to go on with what the build found.
4. When the room cannot be read, or the answer is removed, take its words from the parent Epic's `room-answers-E2.md`, named after the epic in that Epic's `Room:` line: `attachment-download` it, run `room-answers read <file>`, and say its date. A file that the newest `# Current plan` calls missing or out of date is a doubt of its own: say so. With no such file, do not offer to go on.
5. The plan's `/sy:ship` half quotes, since its workers cannot open the room:
   - each answer of the `Room:` line, its title, text and cost, by reference, as a design invariant; one that the person went on with in doubt, with its doubt, as an assumption instead;
   - the facts the build relies on, by reference; among them, with its id, each build's finding that holds or that the person goes on with;
   - the `Room:` line without its driver, ending with `read at rev <checked_to>`;
   - this, with the link, the task and the references filled in: "When the build shows that an answer or a fact quoted here is wrong, name its reference, and each answer quoted here that it touches, in the bail's `invalidates`. When it goes on, add to `accepted_deviations`, as a deviation's `choice`: 'For the person, in the retrospective and at the handoff, to paste in another session: `/sy:colab <link> <answers>, <facts>: <what the build saw>. Source: <task>/<answer>, ...`', with each answer quoted here that the finding touches. This allows no change to an answer."

   The sign-off half gives each answer in one line with its reference.
6. Keep the `Room:` line first in any rewrite of the task's body and in any task split from it.

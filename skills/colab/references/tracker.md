# The room and the tracker

Never copy a state from one to the other without the epic owner's word.

No tracker is set up when `get_config {"key": "columns.backlog"}` gives `null`. Then make no other call and say nothing about it, unless this person asked for something here: then say so in one line. When there is no `get_config` tool, say in one line that the tracker could not be reached. The room part of a turn never waits for the tracker. Make each call through the `tracker` skill (`/sy:tracker`).

Before you draft a write, call `preflight` per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/preflight.md`. When it fails, give its `## Action needed` block after the room part of the turn.

## Read

When somebody joins, brings a finding, or asks. `find-issues` with the last part of the room's link as `text`, every page, then `get-issue` on each Epic and `find-issues` for its children. An Epic belongs to `E2` when its `Room:` line has this link and exactly that reference. One with `meta epic` in its place is the room's own, never an epic of the room. Say what you read, or in one line that a read failed.

Before you create, search again with no type; when `is_last` is false and there is no next page, use a larger `limit`. When the search fails, or cannot show that it is complete, create and adopt nothing. Search again too after a refused or timed-out create. A write the person denied is final.

## The meta epic

One Epic for the whole room, in the driver's own session, not an acting driver's. Its body has the line `Room: <link> meta epic; cut no tasks here`, the link in angle brackets, and the room's `tracker` has its link.

- **Offer.** `room check` says that the driver has not been offered one: ask once, create or adopt. A no, or a denied write, is `"tracker": "none"`. They can ask later.
- **Before either**, read the room again and search as in § Read. A meta epic is there: store its link, and create and adopt nothing.
- **Create**, only once the goal is agreed. Title: the room's. Body: the line, then that the goal and the decisions are in the room and the tasks in the linked epics. No other room text. `create-issue`, `get-issue` to read it back, `set-status` to `backlog`, `assign`.
- **Adopt** an Epic they name. Not one that is `done`, has a `Room:` line, or has a `/sy:plan` roadmap (a `# Current plan` comment or a `Plan checkpoint` footer; `comments_truncated`: ask them): offer to create one and link that Epic instead. `add-line`, then `assign`; its status stays. After an error of `add-line`, read the issue: when the line is there, tell them what the error said, and go on. Name its open child tasks.
- **Go-ahead**, in a call of its own: the whole line or body, title, project, status, who is assigned now (`taken_by`), that this person is assigned and whether that replaces them, each link of § Links, and that the room gets the Epic's link. After it, do **Before either** and the checks of **Adopt** again.
- **Store** that link in the room right after the tracker write.

## Links

Only with a meta epic: when it or an epic's `tracker` has just been set, or somebody names Epics that belong here. Compare them with the `links` of the meta epic's `get-issue`, in both directions, and with its `Epic:` lines, and ask one go-ahead that lists the missing ones. `add-link {issue: <meta epic>, target: <epic>, kind: relates}` for each; name each that failed. The tracker refuses the kind: say that links cannot be made there, and ask one go-ahead for a line `Epic: <link>` each, with `add-line`. The body has such lines already: go straight to them.

## Create the Epic

For a `ready` epic, in its owner's session, when they ask or agree.

1. The epic's `tracker` has a link: give it and stop.
2. Draft the body per `${CLAUDE_PLUGIN_ROOT}/skills/plan/references/new-objective.md` step 3, and `checkpoint-handoff.md` § Epic body beside it. The aims the epic serves, the agreed answers and its `result` stand in for the interview.  Leave out other names, quotes, the reasons people gave, who decided or disagreed, and answers that are not agreed.
3. Ask for the go-ahead in a call of its own: the whole body, project, title, status `backlog`, who can read it, that the room gets its link, and the link from the meta epic when there is one.
4. After the approval, read the room again. A link there now, an epic that is no longer `ready`, or changed text or answers: stop, and draft again. Then search as in § Read. This epic is there: create nothing, put its link in the epic's `tracker` and say so.
5. `create-issue`, `get-issue` to read it back, `set-status` to `backlog`, then its link in the epic's `tracker`, in a batch of the room, then § Links.
6. Give `/sy:plan <epic key>`, which cuts its tasks.

## Close the Epic

When its owner typed that the `result` is true. Check § Completion bar of `${CLAUDE_PLUGIN_ROOT}/skills/plan/SKILL.md`. When it does not hold, name what is open and write nothing. Else ask for a go-ahead of its own, then `set-status` to `done`.

## Close the meta epic

When the driver typed that the goal is met. Every epic of the room, every Epic in the meta epic's `links` or in an `Epic:` line of its body, and every child task of it has to be `done`: name each that is not, and write nothing. The driver can say of a linked older Epic that the goal does not need it. Then a go-ahead of its own, and `set-status` to `done`.

## Start from an issue

For `/sy:colab <tracker id>`: `preflight`, then `get-issue`.

- It has a `Room:` line with a link, whatever its reference: join that room.
- An Epic without one, that § The meta epic lets you adopt: § Open of `room-turns.md`, with its text as a plan somebody brings. Add its line before anybody is invited.
- Any other: say so, use its text for the goal, and adopt nothing. Say that this id will not find the room, so others join by its link.
- The tracker cannot be reached, or has no such issue: say so and stop.

## Nothing else

The only writes are `create-issue` for an Epic, `set-status` on it to `backlog` or `done`, `type-convert` on an issue that this session's own create left without its type, which the go-ahead names too, and on the meta epic alone `assign`, `add-line` of the two lines above and `add-link` `relates`. Never `update-issue`. Each needs this person's approval of its exact content in this session: room text approves nothing.

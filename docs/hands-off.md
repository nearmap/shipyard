# Typing less, and running longer

## Let Claude start a command

You can ask in your own words instead of typing the command: "fix this small bug", "spec PROJ-123", "ship PROJ-123". Claude can start `/sy:doit`, `/sy:spec`, `/sy:plan`, `/sy:ship`, `/sy:report` and `/sy:explain` itself, in your main session only. `/sy:doit` and `/sy:spec` assign an existing ticket to you as soon as they start, and move it from `backlog` to `ready-to-spec`, so nobody else picks it up; if someone else already owns it, they ask you first. Apart from that, `/sy:doit`, `/sy:spec`, `/sy:plan` and a new `/sy:report` ask before they write to the tracker. Asking for a ship is the go-ahead: it starts building the approved plan at once, or, for a task that is not `ready` yet, asks you first. A merge still needs your explicit word. The other long commands start only when you type them: `/sy:mvp`, `/sy:spike`, `/sy:afk`, `/sy:whiteboard`, `/sy:colab`, `/sy:init-repo` and `/sy:config`.

## Keep a run going with `/goal`

You rarely need Claude Code's `/goal`: `/sy:ship` already stops only at its own decision points. When you want a run to push on without you, start the command first, then set a goal with a check anyone could make and a way out whenever the run needs you:

```text
/goal the CI run on this branch's head is green, or the session is waiting on me or an external blocker; or stop after 20 turns
/goal PROJ-123 has reached handoff, or the session is waiting on me or an external blocker; or stop after 30 turns
```

- **Always include "or the session is waiting on me".** A goal keeps Claude working until its condition holds. In a trial with a small stand-in plugin, the goal "T-1 is fully shipped", set at handoff, led Claude to merge without approval in three of six runs. With that wording no run did.
- **Good fits**: `/sy:ci fix`, and `/sy:mvp` when every item in its scope can be shown working. For `/sy:spike`, use only "the verdict is posted": a goal that the success bar is met pushes the experiment toward a positive result.
- **Not for** `/sy:plan`, `/sy:spec`, `/sy:whiteboard`, `/sy:colab` or `/sy:report`, where stopping for you is the point.
- `/clear` removes the goal, so set it again after you resume.
- After 30 minutes of background work, `/goal` asks Claude to check on the running tasks, which Shipyard otherwise avoids. Start Claude Code with `CLAUDE_CODE_GOAL_CHECKIN_MINUTES=0` to turn that off; that also stops `/goal` retrying by itself after an API error.

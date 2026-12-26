# Shipyard's goals

Each goal has an ID. `/sy:retro` scores a person's sessions against them, one section per goal, and the interview asks what stands in the way of each goal.

Patterns are judged against today's skills and the planned paths in `paths.md` beside this file.

## Product lens: what the team gets

- **P1.** Help each engineer get good at fractal planning: split large work into epics, then tasks, then PR-sized pieces.
- **P2.** Make Shipyard useful to every person on the team, not only to its author.
- **P3.** Let each person keep their own way of working. Give every path the same handover formats (`paths.md` § Handover formats).
- **P4.** Ask people only for the decisions that need them: value judgements and real escalations. Agents answer factual questions.
- **P5.** Get from an agreed spec to a mergeable PR with as few human steps as possible.
- **P6.** Make review cheap: terse comments for agents, a short summary for people.

## Implementation lens: how Shipyard gets there

- **T1.** Agree decisions in the spec, before code exists, where review costs least.
- **T2.** Base each change to Shipyard on evidence from the whole team, not on the habits of one person.
- **T3.** Keep the foundation small: fewer words for agents to read, state kept in code, and defaults that each repo can change.

## How retro measures each goal

| Goal | Measured from |
| --- | --- |
| P1 | planning layer of each session; planning skill runs; merged PRs that had a plan |
| P2 | Shipyard use level; how often sessions reach their goal, with and without Shipyard |
| P3 | approaches and work types; which handover formats each path produced, counting research or spike work that ends in an evidence record or a research answer |
| P4 | each human turn classed as value judgement, factual, approval, steering or rescue; questions and interrupts by skill |
| P5 | sessions, human turns, hours and failed CI commits per merged PR |
| P6 | review comments and rounds per merged PR; which standards rule each comment enforces |
| T1 | PRs reworked after review; sessions whose friction was a wrong approach or review rework |
| T2 | the retro itself: every discovery file adds one person's evidence |
| T3 | cost by token class, cache rewrites after idle gaps, subagent share, cost by skill and agent, peak context |

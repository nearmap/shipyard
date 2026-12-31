# Items and the changes file

You write one file, `changes.json`, and `room batch` makes the documents from it. Code sets each reference, date, state, mark and count: leave them out.

## Kinds

| Kind | Reference | Its own fields |
|---|---|---|
| `aim` | `G2` | `by`: who brought it |
| `question` | `Q3` | `serves`: aims. `owner`: one person. `affects`: people. `branch`: its group on the map, one or two words |
| `answer` | `Q3b` | `cost`: what it costs, one sentence. `for`, `against`: facts and axioms |
| `fact` | `F12` | `status`: checked, to find. `source`: where it was checked; needed once checked |
| `axiom` | `A4` | `status`: held, contested |
| `epic` | `E2` | `serves`: aims. `owner`: one person; none while it is pencilled. `result`: the one thing a person can check. `rests_on`: answers. `next`: a step. `status`: none, building, done. `tracker`: its link there |
| `step` | `E2b` | `order`: a number. `goal`. `done_when`. `needs`: steps, of another epic too, and facts `to find` that hold it: this orders the road. `rests_on`: answers |
| `word` | `W5` | none; `text` is its meaning |
| `later` | `L1` | `serves`: aims. `rests_on`: answers |

- Every item also takes `title`, `text`, `agent` (a list of lines for an agent), `notes` (`who` and `words`: what a person said that is not a yes or a no; your own reason goes in `agent`) and `removed: true`. A note is added to those there. Any other list that you give replaces the one there: write what stays too.
- People are keys in fields (`P2`), and names in everything a person reads.
- People say yes to the title, the text, and an answer's `cost`. Everything they must know before they agree stands there; the rest goes in `agent`. A changed word there ends every yes, on a question also each yes to its answers. The owner's yes to an epic ends when its result, its owner, or the set or titles of its steps change. So change an item that has one only when what it says changes, and put news about it in a fact.
- `affects` names the people whose yes a question needs. Somebody who has no opinion, or says that it is not theirs, is taken out, with their words as a note.
- A fact that narrows or contradicts an answer, or a fact under it, goes in the answer's `against`.

## The goal

`goal` in `room` is one short sentence, about 20 words, for a person who hears of this for the first time: what is different when it is done. It covers the aims that are not left out and does not list them. Rewrite it in each batch that adds, changes or leaves out one; nobody says yes to it. The room's `title` must still fit it.

- An aim's title says who can do what when this is done. Its text says how we will see that it is true, and names who looks after the result later when somebody knows.
- An aim is for a person or a team who gets something. A piece of work, a way to build, and agreeing with each other are not aims: a way to build is an answer to a question. When an aim says how, take the how out and ask it as a question.
- Two to five aims, not counting those left out. When there are more, the driver says which to join, leave out or move to another room. Until then they stay.

## Epics and steps

An epic is an outcome that takes several PRs; when one PR delivers it, it is a step of another epic. A step is about one PR; when its title joins two results with "and", it is two steps.

## The changes file

One good item of each kind that people judge by, in one file; when each comes is in `room-turns.md`. `as` gives a new item a name for use in this file; code replaces it with a reference.

```json
{
  "did": "First questions and a road for the opening hours",
  "room": {"goal": "Anyone can see in one place when each library branch is open."},
  "add": [
    {"as": "see", "kind": "aim", "by": "P1", "title": "A visitor can see today's hours of every branch in one place",
     "text": "We see it when a closing time that a branch changes shows on the site within five minutes. The web team looks after it."},
    {"as": "home", "kind": "question", "title": "Where do the hours live?", "text": "Six branches keep six lists today.",
     "serves": ["see"], "owner": "P1", "affects": ["P2"], "branch": "Data"},
    {"as": "home-a", "kind": "answer", "question": "home", "title": "One shared calendar",
     "text": "Every branch edits the same calendar, and the site reads it.", "cost": "Each branch gives up its own list.", "for": ["F1", "A1"], "against": ["F2"]},
    {"as": "home-b", "kind": "answer", "question": "home", "title": "A form that each branch fills in",
     "text": "The site shows what the last form says.", "cost": "Hours are typed twice, and a late form shows a wrong time.", "for": ["F2"], "against": ["A1"]},
    {"as": "live", "kind": "epic", "title": "Visitors see live hours for all six branches", "text": "The site shows the calendar's hours, and says so when it cannot read them.",
     "result": "A change in any branch's calendar shows on the site within five minutes.", "serves": ["see"], "rests_on": ["home-a"], "next": "live-1"},
    {"as": "live-1", "kind": "step", "epic": "live", "order": 1, "title": "Show one branch's hours from its calendar",
     "goal": "The site reads one calendar.", "done_when": "A change to the main branch's calendar shows on a test page.", "rests_on": ["home-a"]}
  ]
}
```

The other parts, each only when needed:

| Part | For |
|---|---|
| `"from": "r3"` with `"change": {"F2": {"status": "checked", "source": "..."}}` | changing items, or a goal sentence or title that is there. `from` is the read that you wrote these changes from |
| `"say": [{"ref": "Q3b", "say": "yes", "words": "...", "shown": "r3"}]` | this person's yes or no; `none` takes one back |
| `"decide": [{"ref": "Q3b", "to": "agreed", "words": "...", "shown": "r3"}]` | the driver's decision, which is their own yes too: `agreed` on an answer or an aim, `left out` on an aim, `open` to reopen a question or an aim |
| `"keep": [{"ref": "Q3", "words": "...", "shown": "r3"}]` | the driver keeps what is settled, against somebody's no |
| `"look": [{"ref": "Q3b", "because": "G2"}]` | marking an answer that a changed aim makes wrong or incomplete |
| `"join": {"as": "P2", "name": "Ben"}` | this person's own entry; `"new"` when nobody invited them |
| `"names_driver": "P2"` | this person's vote for a new driver |
| `"room": {...}` | `goal`, `title`, `invite` (names), `left`, `driver`, `acting` (`{"who": "P2", "until": "2027-03-14"}`, or `none`) |

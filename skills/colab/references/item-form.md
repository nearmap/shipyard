# Item form

Every item in a room is a heading with a reference and a title, then its fields, then free text. The title and the `##` group headings are not items. One tab holds every item and the map. Write exactly this form: a later reader finds items by it.

## Kinds

| Kind | Reference | Fields, in this order |
|---|---|---|
| Question | `Q3` | `State`: open, agreed. `Owner`: one name. `Affects`: names, or none |
| Answer | `Q3b` | `State`: proposed, agreed, set aside. `For`: facts and axioms. `Against`: facts and axioms, or none. `Yes`: one line per person. `Without`: one line per person who had not agreed when the driver decided. `No`: one line per person who objects to a decided answer, until the driver answers. `Look again`: references, only while marked. `Waits on`: names, only with `Look again` |
| Fact | `F12` | `State`: checked, to find. `Source`: where it was checked; needed once checked |
| Axiom | `A4` | `State`: held, contested |
| Epic | `E2` | `State`: not ready, ready, building, done. `Owner`: one name. `Result`: the one thing a person can check. `Rests on`: answers. `Next step`: a step, or none |
| Step | `E2b` | none |
| Word | `W5` | none; the text is its meaning |
| Later | `L1` | `Rests on`: answers; optional |

- An answer's letter follows its question, and a step's follows its epic.
- Write a person's name the same way everywhere. Two people with one name each get a surname in every field that names them.
- A reference is never used twice. A new item takes the next number after the highest in the room, removed items included. An item that goes keeps its heading as `### F6 Removed`, with nothing under it and no row in the map.

## Writing an item

- The heading is `### <reference> <title>`. Change its words in place: replacing the whole heading gives it a new block id and breaks every link to it.
- One plain sentence comes next, optional for facts, axioms and words. In an answer, its cost follows. What people say yes to stands above the fields: text below them is not saved, and nobody is asked again when it changes. Leave an answer that has a `Yes` as it is until its words change.
- The fields are one unbroken list of `- <Label>: <value>` lines. Anything after the list is free: longer reasons, tables, and a toggle headed "For agents".
- A list of references is separated by commas. Link each one to its item's heading where the item exists. The doc server does not check that a link lands, so take the id from a read. A reference to an item added in the same batch stays bare; link it in the next batch.
- A `Yes` line is `- Yes: <name>, <date>, rev <n>: "<their words>"`. Straight and curly quotes are both right: the doc server turns them curly.
- A `Without` line is `- Without: <name>, decided by <driver>, <date>, rev <n>: "<the driver's words>"`. On one answer a person it needs has a `Yes` or a `Without`, never both. Why they had not agreed goes below the fields.
- A `No` line is `- No: <name>, <date>: "<their words>"`.
- An epic that is in the tracker has `In the tracker as <link>` below its fields.
- State changes are direct edits.
- The last two lines of the tab are `Checked to: rev <n>` and `End of room.` New items go above them.

## People

`## People` stands above the map, with the text and list of the example below. A room without it gets it with the first `Here` line, and no `Driver` until one is named.

- `Driver: <name>`. `Acting: <name>, until <date>`, only while the driver is away. Both change only on the present driver's typed words, quoted below the list, or per `room-turns.md` § Who drives. The first session that sees that an acting period has ended moves its line below the list, as a sentence.
- `Here: <name> (<mention>), <date>, rev <n>: <references>`, one line for each person: their name as in `Owner`, `Affects` and `Yes`; a mention of them, which a read marks as the session's own person; the rev that this turn's read returned; and the items they last changed, or none; a batch that changes no item leaves these as they are. Each session writes its own person's line only, and puts back any line that its own write broke. Somebody who can only view the room has none.

## Example

```markdown
# One place to see when each branch is open

Goal: anyone can see today's opening hours for all six library branches in one place.

Join with `/sy:colab <this doc's link>`.

## People

A question is settled when everyone it affects has said yes in their own typed words. When you cannot agree, or somebody is away, the driver decides, and the answer says who had not agreed. Ask your Claude to change your own line. Only the driver changes who drives.

- Driver: Ana
- Here: Ana (@Ana), 13 March, rev 43: Q3, Q3a
- Here: Ben (@Ben), 13 March, rev 44: Q1a

## Questions

### Q1 Where the hours live

Six branches keep six lists today.

- State: agreed
- Owner: Ana
- Affects: Ben

### Q1a One shared calendar

Every branch edits the same calendar, and the site reads it. The cost: each branch gives up its own list.

- State: agreed
- For: [F1](#k7.12), [A1](#k7.30)
- Against: [F2](#k7.18)
- Yes: Ana, 12 March, rev 41: "one calendar is fine, we stop keeping our own"
- Yes: Ben, 13 March, rev 44: "yes, one calendar works for us"

### Q1b A form each branch fills in

- State: set aside
- For: [F2](#k7.18)
- Against: [A1](#k7.30)

### Q2 Who fixes a wrong hour

- State: open
- Owner: Ben
- Affects: Ana

### Q3 Who keeps the list of holidays

- State: agreed
- Owner: Ana
- Affects: Cal

### Q3a The main branch keeps it

One person at the main branch changes it for all six. The cost: an hour a month.

- State: agreed
- For: [F1](#k7.12)
- Against: none
- Yes: Ana, 13 March, rev 43: "I'll decide this one: the main branch keeps it"
- Without: Cal, decided by Ana, 13 March, rev 43: "I'll decide this one: the main branch keeps it"

Cal was away until 20 March and had not answered.

## What we know

### F1 All six branches already use the calendar tool

- State: checked
- Source: the tool's account list, 10 March

### F2 Two branches change their hours every week

- State: to find

### F3 Removed

### A1 Hours are typed once

- State: held

## Words

### W1 Branch

A building the public can walk into. The van is not a branch.

## Epics

### E1 The site shows live hours

- State: ready
- Owner: Ana
- Result: a change in the calendar shows on the site within five minutes
- Rests on: [Q1a](#k7.22)
- Next step: [E1a](#k7.41)

Ana, 13 March: "yes, I will own E1"

### E1a Read one branch's calendar

### E1b Show all six

## Later

### L1 Holiday notices by email

- Rests on: [Q3a](#k7.52)

Checked to: rev 44

End of room.
```

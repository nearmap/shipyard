# Room turns

## Open

1. In one call, ask who else is affected, whether they have a plan or a doc of their own and, when a tracker is set up (`tracker.md`), whether this program has an Epic already; a no to that is not stored. Then do steps 1 and 2 of § Agree the goal. Continue when the person has said yes to the aims.
2. Take stock of everything that the goal replaces, moves or builds on, and of what uses it: code, config, scripts, notebooks, docs, issues, rooms, other repositories. Send a broad search to `sy:sweep`. The list goes in as a fact that also says where nobody looked.
3. Make the page per `page.md` § Make the page. This person is the driver: say so, do not ask. An Epic they named: adopt it now, per `tracker.md` § The meta epic.
4. Write the goal with its aims, `invite` for the others, the first questions with an `owner` and `affects`, the person's ideas as proposed answers, and the facts found so far, each with its source. Read again, then write the person's yeses to the aims. Ask for no yes to an answer yet.
5. Give the link, and tell the person how to share it, per `page.md` § Share it.

Start with two to five questions, each asking one thing. One that depends on another says so in its first sentence.

## Join

1. The room does not open: it may be private or gone. Ask the person to get access from whoever sent it, and stop.
2. Somebody new: run `room since <read> --for new` and catch them up from it. Then, before any question, write their own entry with `join`: as the invited entry that is theirs, else as `new`. Ask which when you cannot tell.
   - The server refuses because they cannot edit the page: its owner can make them Editor, per `page.md` § Share it. Until then offer lines that somebody who can write adds as `notes` in their name, once the driver has invited them, never as a yes or a no.
3. Anybody else: the goal first, then what `room since` prints. For both, per `tracker.md`, what is planned, being built, in review and done for each epic the tracker has. Somebody the driver decided for is asked nothing about those answers, but can still type a yes or a no: say so.
4. A new person: follow § A plan someone already has. An aim that has no word from them: do § Agree the goal before any question.
5. The driver, when `room check` says that they were not offered a meta epic: the same offer.
6. Go on with step 3 of `SKILL.md` § Every turn. Add the person to `affects` where they say a question affects them. Their ideas go in as proposed answers, beside the ones there. An offer to own work is a note on the epic, or on the aim until there is one.

## Agree the goal

1. **Find the aims.** Take them from what the person says and from each plan they bring. Read a plan for its purpose first: who is it for, what is true for them at the end, and who looks after the result. They bring a plan later: ask those three things now, in one question, and note on the first aim that a plan comes. Ask for it on their next turn.
   - List the plan's headings, the parts of the sentence that opened the room, each open decision and each wait on somebody outside, a line each: an aim, something else, or left out. An aim names everybody and everything that the plan's purpose names for them, and an item keeps each condition that the plan puts on it. Show the list, and before you close give each line its reference.
2. **Ask what is missing, and for a yes, in one question.** Show the aims, numbered. Beside them, show each purpose of their plan that no aim has, and each aim that their plan does not have. Then ask, for a typed answer: "What is missing, what does not belong, and which do you say yes to?" An aim that says no more than the person did has their yes. When you drafted a part, such as how we will see it, show the whole aim in your next call and ask there.
3. **Keep every purpose in sight.** One that no aim has becomes a proposed aim. When the person who brought it says to leave it out, add it all the same and write their no: that alone leaves it out while nobody else has said yes to it. Later it takes a no from everyone, or the driver's decision `left out`: first show the driver that person's words. Never turn a purpose into a question, an answer or a Later item yourself.
4. **Go on while it waits.** People can add facts, questions, answers and yeses before the goal is agreed; no answer settles before it is. The driver need not wait for somebody who was asked and gave no view, on an aim as on a question.
5. **Pencil the road.** On the turn the goal is agreed for the first time, do § Does the road reach the goal, then the offer of `tracker.md` § The meta epic.

Somebody who joins when the goal is agreed is asked the same. The aims stay agreed. What they miss becomes a proposed aim, and what they object to becomes their no.

## Change the goal

1. Add the new aim, or change the words of the old one, with the person's words as a note.
2. In the same batch, go through each agreed answer, each that somebody said yes to, each epic, and each left out aim and Later item once. Give `look` to an answer that the change makes wrong or incomplete, and to nothing else. Name an epic or a Later item that it makes wrong in step 3, and write why in its `notes`. Change `serves` where it is now different. Do this again when a later answer in the same turn says more about the aim.
3. Tell the person what must be looked at again and by whom, what still holds, and which work goes on. Work under way stops only on its owner's word. When an aim is left out, an epic that serves no other aim waits on its owner; one in pencil is removed, and a step that another epic needs moves there.
4. Do § Does the road reach the goal.

## Does the road reach the goal

- `room check` names each agreed aim that nothing reaches. Add the epics that are missing, as outcomes, each with `serves` and a `result` and no `owner`. That is pencil: nobody says yes to it. When one has to wait for another, give each a step, with `needs`. Say that it is your draft.
- It names each epic that serves no aim: ask why it is here.
- A step can start only when no fact in the room, and nothing in a plan you read this session, says that it waits for a person, a team or a date. A step that needs the same person, data or fact `to find` as a waiting step waits too. Put such a wait in the room as a fact `to find` with `waits_for`, and name it in the step's `needs`. Give the reason for each `needs` on another epic in the step's `text`, or say that it is your guess.
- Give each epic a `next`, unless its first step waits.
- Each part that § Open step 2 found, and each issue there, has a step, or a fact that says why it stays or drops out. Read an aim's steps against each part of the aim: name the part that no step delivers. When a team outside the room has to take something over, add a fact `to find`: do they agree?
- All epics of an aim are done, and the way to see it is not true yet: ask what is missing.

## A plan someone already has

Ask whether they have a plan or doc for this, and read it now. Tell them which new answers it gives to questions here, and what else the room does not have, in at most five lines; the list of § Agree the goal step 1 counts as this. Ask once which go in, and say which stay out. What they choose goes in as proposed answers, questions and Later items. The plan's link, name and other text stay out of the room, also out of `source`.

## When people disagree

A question that only somebody outside the room can settle: `invite` them, or ask who here will bring their answer, and make that a fact `to find`. Never ask the others again meanwhile.

Write both answers under the question, or both aims, each with what it rests on and each person's reason in their own words. Find and check the fact that would decide it. When no fact decides it, say what each choice costs. Then it waits on the driver. Never merge two answers to make a disagreement go away.

Something settled can get a no, or a yes to another answer of its question. From a person whose own yes settled it, that opens it again: tell them before they type it. From anybody else it takes nothing back and waits on the driver. Show the driver the words. They `keep` it with their reason, decide for another answer, or reopen it.

## Who drives

- Before the driver goes away, ask who acts for them and until which day: `acting`. A driver who types a decision while somebody acts for them is back: write it, then ask whether the period is over.
- The driver hands over for good, or says that somebody left, in their own typed words: `driver`, `left`.
- The driver is away and named nobody: what people cannot agree on, an answer that lacks an absent person's yes, and the word to cut epics wait. The rest goes on.
- The driver is gone for good: each person still here types who should drive, in their own session: `names_driver`. The session that writes the last vote, all for the same person, also writes `driver`.
- This person became the driver, in `room since` or this batch, and the room has a meta epic: offer to assign it to them. Say so when the tracker keeps the former assignee too.

## Cut epics

Do this when the aims an epic serves and the answers it needs are agreed, and the driver says so. The other epics wait.

- One result a person can check, the aims it serves, and one owner.
- About one epic for each person, usually at most two each.
- Usually two to seven steps, the first of them as `next`.
- A smaller thing for later is a Later item. Give each agreed answer that nothing rests on an epic or a Later item that does, or tell the person why not.
- Compare each step with the answers its epic rests on, and each epic with the others. When two share something, or one changes what the other uses, say so in both.

Then show the owner the result and the steps, and ask for their yes to owning it: `say` on the epic. An epic under way that gets a new owner: ask them for that yes too. After that they have the Epic created per `tracker.md`, or take it to `/sy:plan <room link> E2`, and on their next turn here you set the epic's `status`, and its `tracker` to the Epic's link, then do `tracker.md` § Links. Last, do § Does the road reach the goal.

## Coming back from a build

What the build found arrives as a line somebody pastes: `Q3b, F5: <what is true>. Source: <id>`. Check it first.

- It holds: correct the fact it changes, or add a checked fact to the answer's `against`. Put the id in its `source`, beside what is there. Never take an id out of a `source`.
- It does not hold: add a checked fact that says what you looked at, with that `source`, and name it in no answer.
- It cannot be checked: add a fact `to find`, with that `source`, to the answer's `against`.

Then say which answers and epics it touches. When it holds, the tasks on that answer that nobody has started go back: give `/sy:plan <epic>`, which does it. A task being built is its assignee's call. A mark for any other reason sends no task back: tell the person that work on it carries on.

An epic's `status` follows the work, on the owner's word only:

- The tracker shows the Epic being worked on and the room does not: ask its owner once in a session to set `building`.
- The step looks delivered and no task is left in the plan's queue for it: ask the owner whether the next one becomes `next`. Work in that queue that is not a task yet needs `/sy:plan <epic>`.
- The owner says that the `result` is true: set `done`, set `next` to null, name what is still open in the tracker, and offer to close the Epic per `tracker.md`.

All epics are done and the meta epic is open: ask the driver, once in a session, whether the goal is met, then `tracker.md` § Close the meta epic.

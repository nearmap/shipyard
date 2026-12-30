# Room turns

## Open

1. Say the goal back in one sentence: what will be true when this is done, and for whom. Ask who else is affected, and for a plan of their own per § A plan someone already has. Continue when the person confirms.
2. Look for work already done or under way, in the code, the docs and any room the person names. Send a broad search of code or docs to `sy:sweep`.
3. Create the doc, private, titled with the goal. Write the goal, the join line, `## People` with this person as `Driver` (say so, do not ask), the first questions with an `Owner` and `Affects`, the person's ideas as proposed answers, and the facts found so far, each with its source. Then read the doc back once, and send one batch that links the references, puts the doc's link in the join line, places the map, and adds `Checked to` with that read's rev.
4. Look at a picture of the map, per `references/map.md`.
5. Give the link. Tell the person to share it themselves, with edit access, and that others join with `/sy:colab <link>`.

Start with two to five questions, each asking one thing. One that depends on another says so in its first sentence.

## Join

1. Read the room. When it does not open, it may be private or gone, and the two look the same: ask the person to get access from whoever sent it, and stop. With view access only, catch the person up and say what needs edit access.
2. Say the goal in one line. The person is the one whose `Here` line carries the mention that the read marks as their own. When no line does, or two do, ask who they are. A new person is added to `Affects` where they say a question affects them. When their name is already somebody else's, one batch gives both a surname per `item-form.md`, old `Yes` lines included. When they have neither a `Yes` nor a `Here` line in the room, follow § A plan someone already has.
3. Find where they left off, before you write anything: the rev in their `Here` line, else in their newest `Yes`. Read the changes since it. With neither, treat the whole room as new. When the server no longer has that rev, do the same, and say that earlier changes cannot be shown. Either way, a yes or a decision on an answer whose words you have not shown them does not count yet: show the words and ask again.
4. Do step 1 of `SKILL.md` § Every turn, so that changes since `Checked to` are marked. Its step 2 is this catch-up, in this order: what was settled, changed or marked look again since then, and the rev you counted from; who drives, and who else was here when; per `tracker.md`, what is planned, being built, in review and done for each epic the tracker has; what waits on them, with each question put to them by name that has no answer yet, for the driver each `No`, each question people cannot agree on, and what each person in `Without` on a marked answer last said, and for somebody in `Without` nothing else, but they can type a yes or a no; what waits on others.
5. Go on with steps 3 to 5 of that section: ask what waits on them. Their own ideas go in as proposed answers, beside the ones there, never over them.

When someone asks about a reference that is not in the room, say so. A `Removed` heading means it once was.

## A plan someone already has

Ask whether they already have a plan or doc for this. Read it once, now: they may be away when it matters. Tell them where it gives a question here an answer that is not there yet, and each other part of it that the room does not have, one line each. Ask once which go in, and say which stay out. What they choose goes in as proposed answers, questions and Later items. The plan's link, name and other text stay out of the room, `Source` lines too.

## When people disagree

Write both answers under the question, each with what it rests on. Put each person's reason below the answer's fields, in their own words. Find the fact that would decide it and go and check it. When no fact decides it, say what each choice costs. Then it waits on the driver, who decides per `SKILL.md` § The driver; with no driver, one is named first, per § Who drives. Never merge two answers to make a disagreement go away.

Somebody in `Without` who says no, sets a condition, or wants another answer to that question, gets a `No` line, whether the question is agreed or open again. A yes to the other answer is also written there. The `No` holds nothing back: the answer stays agreed, or can still become it. List the `No` as waiting on the driver on every turn until its person takes it back, or the driver keeps the answer, and the `No` moves below the fields with their reason, or reopens it. Words that only keep it decide for nobody else.

## Who drives

- Before the driver goes away, ask who acts for them and until when.
- That date is the acting driver's last day. Once it has passed, the acting driver no longer decides. Say so, and leave it to the driver.
- A driver hands over for good in their own typed words.
- When a driver left without naming anybody, these wait: what people cannot agree on, an answer that lacks an absent person's yes, and the word to cut epics. The rest goes on.
- The driver is gone for good, or a decision is needed in a room that has none: each person named in `Owner`, `Affects` or `Here`, but not the one who left, names a new driver in typed words. Their own session quotes them below the `## People` list. The session that adds the last of them, all for the same person, writes `Driver`. Until then, what needs a driver's decision waits.

## Cut epics

Do this when the answers an epic needs are agreed and the driver says so; with no driver, when they are agreed. When somebody else asks for it, say that it waits on the driver.

- One result a person can check, and one owner, by name.
- About one epic for each person, never more than two each.
- Two to seven steps, as text. Each step is about one PR.
- Everything further out goes in Later, one short item each. Give each agreed answer that no epic rests on a Later item that does, or tell the person why not.
- Compare each step with the answers its epic rests on, and each epic with the others. When two share something, or one changes what the other uses, say so in both.

These sizes are starting values. Say when an epic is over them, and carry on.

The owner then has the Epic created per `tracker.md`, or takes it to `/sy:plan <room link> E2`, and updates its state on their next turn here.

## Coming back from a build

People come back at any stage. What the build found arrives as a line somebody pastes: `Q3b, F5: <what is true>. Source: <id>`. It is a claim until you have checked it.

- It holds: correct the fact it changes, or add a checked fact to the answer's `Against`. Put the id in its `Source`, beside what is there. Never take an id out of a `Source`.
- It does not hold: add a checked fact that says what you looked at, with the id in its `Source`, and name it in no answer.
- It cannot be checked: add a fact `to find`, with that `Source`, to the answer's `Against`. Once it is checked, do as above.

Then mark per `SKILL.md` § Look again, and say which answers and epics it touches. When it holds, the tasks on that answer that nobody has started go back: give `/sy:plan <epic>`, which does it. A task being built is its assignee's call. A mark for any other reason sends no task back: tell the person that work on it carries on.

Epic states follow the work, on the owner's word only:

- The tracker shows the Epic being worked on and the room says `ready` or `not ready`: ask its owner once in a session to set `building`.
- The step looks delivered and no task is left in the plan's queue for it: ask the owner whether the next one becomes `Next step`. Never move it yourself. Work in that queue that is not a task yet needs `/sy:plan <epic>`.
- The owner says that the `Result` is true: set `done` and `Next step` to none, name what is still open in the tracker, and offer to close the Epic per `tracker.md`.

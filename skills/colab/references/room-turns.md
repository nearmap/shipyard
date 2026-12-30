# Room turns

## Open

1. Say the goal back in one sentence: what will be true when this is done, and for whom. Ask who else is affected, and for a plan of their own per § A plan someone already has. Continue when the person confirms.
2. Look for work already done or under way, in the code, the docs and any room the person names. Send a broad search of code or docs to `sy:sweep`.
3. Create the doc, private, titled with the goal. Write the goal, the join line, the first questions with an `Owner` and `Affects`, the person's ideas as proposed answers, and the facts found so far, each with its source. Then read the doc back once, and send one batch that links the references, puts the doc's link in the join line, places the map, and adds `Checked to` with that read's rev.
4. Look at a picture of the map, per `references/map.md`.
5. Give the link. Tell the person to share it themselves, with edit access, and that others join with `/sy:colab <link>`.

Start with two to five questions. One that depends on another says so in its first sentence.

## Join

1. Read the room. When it does not open, it may be private or gone, and the two look the same: ask the person to get access from whoever sent it, and stop. With view access only, catch the person up and say what needs edit access.
2. Ask who the person is when no `Owner`, `Affects` or `Yes` name is clearly theirs. A new person is added to `Affects` where they say a question affects them. When they have no `Yes` in the room, follow § A plan someone already has.
3. Find where they left off: the rev in their newest `Yes`, and read the changes since it. With none, treat the whole room as new.
4. Do step 1 of `SKILL.md` § Every turn, so that changes since `Checked to` are marked. Its step 2 is this catch-up, in this order: the goal in one line; what was settled, changed or marked look again since then, and the rev you counted from; what waits on them; what waits on others.
5. Go on with steps 3 to 5 of that section: ask what waits on them. Their own ideas go in as proposed answers, beside the ones there, never over them.

When someone asks about a reference that is not in the room, say so. A `Removed` heading means it once was.

## A plan someone already has

Ask whether they already have a plan or doc for this. Read it once, now: they may be away when it matters. Tell them where it answers a question here in another way, and at most five points that no question covers. What they choose goes in as proposed answers and questions. The plan's link, name and other text stay out of the room, `Source` lines too.

## When people disagree

Write both answers under the question, each with what it rests on. Find the fact that would decide it and go and check it. When no fact decides it, say what each choice costs, and leave it with the question's `Owner`. Record why it is still open in the question's text. Never merge two answers to make a disagreement go away.

## Cut epics

Do this when the answers an epic needs are agreed.

- One result a person can check, and one owner, by name.
- About one epic for each person, never more than two each.
- Two to seven steps, as text. Each step is about one PR.
- Everything further out goes in Later, one short item each. Give each agreed answer that no epic rests on a Later item that does, or tell the person why not.
- Compare each step with the answers its epic rests on, and each epic with the others. When two share something, or one changes what the other uses, say so in both.

These sizes are starting values. Say when an epic is over them, and carry on.

The owner takes a `ready` epic, or one held back only by a mark, to `/sy:plan <room link> E2`, and updates its state on their next turn here.

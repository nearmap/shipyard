# The map

One drawing inside the doc, above the first question. It shows what depends on what, so a person can see the room before reading it. The text is the record: where the two differ, change the map.

## What it shows

- It opens on every question, its answers, and the epics that rest on them.
- Selecting an answer, or a question that has answers, swaps the epics for the facts and axioms behind it. A dashed red line counts against.
- Each box shows its reference, title and state. A marked answer shows `look again` in place of its state, unless it is set aside; its hover text keeps the state.
- Words, steps, later items and removed items are not drawn.

## Rows

Two inline lists feed it. Keep every value a plain string: with a list as a value, the doc server rewrites the code.

- `items`: one for each question, answer, fact, axiom and epic. `id`, `kind`, `state`, `again` (`yes` or empty), `label` (the title, shortened to about 28 characters, 20 in capitals, 14 in wide scripts such as Japanese).
- `links`: one for each reference in a For, Against or Rests on field. `from` is the item relied on, `to` the item relying on it, `how` is `for`, `against` or `rests on`.

Edit only the rows that differ; send the whole drawing again only when its code changes. After drawing it, or changing its code, take a screenshot with the doc server's read tool: an accepted write does not prove that it draws. Fix each of the `errors` in the reply. Then send the saved file to `sy:img-inspector`, per `${CLAUDE_PLUGIN_ROOT}/skills/shared/references/image-inspection.md`: name the references that should show, and ask whether each has a box and whether any words are cut off. Fix what it finds and look again.

## Check

Export the room tab as markdown and read the drawing's code from the doc, then run:

`pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml room-check <absolute path of the export> --map <the map's node id>`

The node id is the one the room read gives for the drawing. When opening a room, run it after the second batch.

Exit code 2 means it could not read something, and it says what. When it is the map, read the drawing's code in full, with no later call on the map, and run it again. When that fails too, save the code to a file and pass `--rows <file>`. This is yours to fix, not the person's.

Repair each error by starting again at step 1 of the turn.

- Repair the form only. Never make up a state, a yes, its rev or its words.
- When the text does not show which repair is right, change nothing: ask this person, or list it as waiting on whoever it belongs to. A turn may end with such an error.
- A yes you cannot read: when it is this person's, ask for it again and replace the line. When it is someone else's, leave it and list it as waiting on them.

Tell the person each warning on an item this turn changed or that waits on them.

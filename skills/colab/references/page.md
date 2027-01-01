# The page

The page draws the map, the road and every item from the database: never draw one by hand, in the room or beside it. What is wrong there is wrong in an item: change the item.

## Make the page

Only for a new room. Tools are named as in `SKILL.md` § Bounds; here also `publish_files`, `read_declaration` and `declare_capabilities`.

1. Run `room new <work>/new`.
2. Read the server's guide on pages, once. Publish the page's files in one `publish_files` call, titled with the goal. Change nothing in them for one room.
3. Send the saved declaration as it is with `declare_capabilities`.
4. Save the reply of `db_whoami`, and make the first store with the second command that `room new` printed.
5. Read the room per `SKILL.md` § Every turn 1. `room check` finds no problem: go on with § Open.

## Share it

The person does this, on the page, under Share: they make each person **Editor**; giving that to a named person takes a Team or Enterprise plan. With less, their Claude cannot write, not even their own yes. Others join with `/sy:colab <link>`. A link to one item is the room's link with `#Q3b` at the end.

Before the link first goes to somebody, test whether the room explains itself. Save `room since <read> --for new` to a file and ask `sy:sweep`, from that file alone: why is this done, what waits on whom, what can start now? It returns one answer each, with the line it rests on or "not there". No agents: do it yourself. Mend what is wrong or missing. Words that somebody said yes to stay: add a fact, or ask.

## Update the page's files

Do this when the page cannot draw this room, or the person asks. Only the owner of the page can: for anybody else, say who owns it.

Run `room new <work>/page`, get the live version, and publish the three page files over it, nothing else.

When `room` or the page says that the room's `form` is newer than it knows, write nothing: ask the person to update the plugin.

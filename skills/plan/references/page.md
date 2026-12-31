# Write the plan down, and draw its page

`plan-page` is `pixi run --manifest-path ${CLAUDE_PLUGIN_ROOT}/pyproject.toml plan-page`. From one plan file it makes the checkpoint, and a page for people to look at; `--help` says what the file holds. The plan is in the tracker: never read it from the page. A page that is not made or not updated is one line in chat, and the plan goes on. When the command does not run, write the lists by hand per `checkpoint-handoff.md` § Checkpoint and skip step 7.

`<n>` is this checkpoint's number. The plan file is `plan-<n>.json`, and the command writes into `plan-<n>/`, both in the directory that `scratch_dir {"identifier": "<epic key>"}` reports. After each step save as `next` in the Epic's run-state: this file, `<n>`, the step that is left and, once given, the go-ahead. A resume does steps 1 and 2 and § Newest checkpoint, then goes on at `next`.

1. **Tools.** Find the artifact server's tools with `ToolSearch` by what they do: today `guide`, `list_artifacts`, `get_artifact` and `publish_files`. When one is missing, publish nothing.
2. **Link.** Look in the first line of the Epic's body, then in the newest checkpoint, then in the run-state's `done`, item `plan page`, and nowhere else.
   - A link: its entry in `list_artifacts`, with the Epic's key as `query` and every page, says whether the page is this person's. If so, `get_artifact` gives the version and `read` for step 7. If not, or if you cannot tell, the plan file says that this run cannot update it, and who made it per the link's line. Never make a second page.
   - No link, and no tool missing: read the server's guide on pages, run `plan-page empty`, and publish as it says; the page is private. At once add `{"item": "plan page", "evidence": "<link>"}` to the list in `done`.
3. **Go-ahead.** Write the plan file, each text after a `/sy:tighten` pass, and run `plan-page make` with `--draft`. The go-ahead shows `draft.md`, the Epic's body as it will stand, and that the page follows.
4. **Tasks.** Do § Newest checkpoint, then create and change the tasks. Right after each create, put its key and link in the plan file, also where another text names it. After a crash, look for each draft id that is left among the Epic's children, by title, before you create it.
5. **Checkpoint.** Run `make` without `--draft`. Correct what it refuses; when the plan itself is wrong, settle it with the person. Do § Newest checkpoint again, post per `checkpoint-handoff.md` § Checkpoint, and read it back.
6. **Body.** Rewrite it only for a reason in `checkpoint-handoff.md` § Epic body.
7. **Page.** Publish as `make` said. When the server refuses the files for their folder, here or in step 2, make them in a git-ignored folder of the working directory.
8. **End.** Set `next` to `re-plan`. Give the page's link, or say who made it and that it shows an earlier plan. Only the person shares it. Then § Handoff of `checkpoint-handoff.md`.

## Newest checkpoint

The number of the Epic's newest `# Current plan` comment is:

- none, or below `<n>`: go on.
- `<n>`, with this run's words, apart from links and escapes: posted before a crash. Go to step 6.
- any other: somebody re-planned. Read it, reconcile, and go back to step 3 with a new `<n>`.

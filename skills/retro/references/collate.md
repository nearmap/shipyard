# Collate

`collate <folder>` pools the team's retros, marking one sent unapproved with its status: each `retro-<name>-<date>.zip`, or a folder holding `[<name>-]discovery.json`, anywhere under the folder except in folders named `_*`. Retros the team moved to an `_archive` folder are read only to check hypotheses. Call `retro_collate {"src": "<folder>", "out": "<folder>/collation"}`. In your reply, name each person's windows, every `drift` entry and every `leaks` entry. Then write `themes.md` per `${CLAUDE_PLUGIN_ROOT}/skills/retro/references/themes.md`.

# The repository's glossary

A repository may keep a glossary: one canonical term per concept, with the synonyms it does not use. Text that uses those terms is easier to search and harder to misread, and code named in them matches its docs. `skills.glossary` names the repository's glossary skill, as a bare name or in the `plugin:skill` form. Resolve it with `get_config {"key": "skills.glossary"}`. When it resolves null, no glossary pass runs, and text uses the repository's words as you find them in its docs and code.

## The skill's contract

The skill is the repository's own: Shipyard holds no glossary and copies no glossary text. It takes two modes, through `Skill` with the mode as its arguments:

- `terms <scope>`: the terms for a topic or a set of paths. Each term comes with its meaning, the synonyms not used, the terms it is not to be confused with, and its names in code.
- `check <text | path>`: each synonym the text uses in place of a term, with its location and the term to use; and each near-confusion, with the term it is confused with. It is read-only.

When the skill is configured but cannot run (it is not installed, or the source behind it does not answer), say so in your return or hand-off as `glossary not checked: <reason>`. Never present text as checked when it was not.

## Text

Applies to durable text a person or an agent reads later: a roadmap, a spec's plan, an issue body, a PR description, a tracker comment, a report and its agent view. It does not apply to console turns.

- When you draft, take the vocabulary from `terms <scope>` for the scope the text covers.
- Before you post, run `check` on the draft. Replace each synonym with its term. Where a near-confusion is real, use the term the glossary gives for that meaning.
- Never change quoted text, a person's own words, an identifier, a path, or a code span. A code name that differs from the term stays as it is in code; write the term in prose and give the code name once in backticks when the reader needs it.
- A new concept that the glossary does not have gets one plain name, used the same way every time. Do not coin a second name for a concept the glossary already names.

## Code

Applies only to what a diff adds, as an advisory.

- A name, docstring or comment that the diff adds uses the glossary term.
- Where the module the diff touches already uses one synonym consistently, the local synonym wins: consistency inside a module beats the glossary. List the module's synonym as a rename candidate instead.
- Never ask for a rename of code that the diff does not add. A rename candidate is a note for the owner, not work for this change.
- A glossary finding is LOW at most. It never blocks a merge on its own.

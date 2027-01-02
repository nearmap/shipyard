# Glossary: code

Applies only to what a diff adds, as an advisory.

- A name, docstring or comment that the diff adds uses the glossary term.
- Where the module the diff touches already uses one synonym consistently, the local synonym wins. List the module's synonym as a rename candidate instead.
- Never ask for a rename of code that the diff does not add. A rename candidate is a note for the owner, not work for this change.
- A glossary finding is LOW at most. It never blocks a merge on its own.

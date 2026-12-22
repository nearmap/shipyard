# Context economy

Every agent-facing artifact Shipyard writes is loaded into a finite budget and read by a model that gets worse at using it the fuller it gets: recall is weakest in the middle of a long context, and instructions dilute each other. A sentence added to a brief competes with every other sentence there. This file is the single copy of that rule for Shipyard's own artifacts: skills, agent briefs, plans, roadmaps, PR descriptions, state briefs, handoff records. Cite it from wherever an artifact gets authored; never restate it there.

## The two cut tests

Apply both to every paragraph before it ships:

1. **Does removing this sentence change what its reader does?** If nothing downstream changes, it is commentary, and it goes.
2. **Would a pointer do the work this text is doing?** If the content already lives somewhere the reader can reach, cite that instead of copying it.

## Write to the actor

A settled decision is stated, not re-argued. A standing rule keeps a one-clause trigger and reason, so its reader can apply it to a case the author did not list; the history of how the choice was reached belongs to the human-facing half of the record, or nowhere. That history in machine-facing text is the most common form of dilution here.

## No restatement, across the parts or within one

An artifact with two labeled parts — a human half and an agent half, a sign-off summary and a mechanical plan — carries each fact in exactly one of them. Repetition across that boundary is not redundancy for safety; it is two copies that drift, and a reader of either half cannot tell which one is current. Cross-reference across the boundary instead of copying over it.

The rule does not stop at that boundary; it holds *within* a half as well. A fact stated in one section of an agent half and again in another is the same pair of drifting copies, minus the labeled seam that made the duplication easy to see. State it once, in the section whose reader acts on it, and point at that section from anywhere else that needs it.

## Evidence is not instruction

Forensic detail — the trace that established a fact, the counts, the hypotheses ruled out — is evidence for a claim, not an instruction to anybody. It earns a place inline only where a reader acts on it; otherwise it belongs in a companion record that nothing depends on.

In Shipyard that has a hard edge. Exactly one tracker comment is carried forward, and only half of it: the `/sy:ship` parent materialises the highest plan version's own `## For /sy:ship` half to a file once per session and hands later phases that file's path, and no `/sy:ship` phase reads the ticket itself or through a delegate. Every *other* comment still resolves to nothing for every phase — so a fact a later phase needs is in the plan's ship half, or in that phase's own dispatch brief, or it is not available at all, and "it's in the investigation comment" is not a way to keep detail without paying for it.

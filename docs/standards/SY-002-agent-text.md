---
id: SY-002
severity: MED
---
# SY-002 Agent-facing text justifies each addition and stays under its baseline

Each net-new addition to agent-facing text carries a justification line, with the scope, carrier and keep/cut test in `skills/ship/references/immutable-gate.md` § Net-new agent-facing text. The words a phase loads (its skill, the references it reads, the agents it dispatches) stay within `scripts/word_baseline.json`, which is a ceiling: a change that adds words cuts words elsewhere in the same loaded files until every phase fits. The justification line explains why new text is needed; it does not permit a phase to pass its baseline, and only the owner approves a raise. Moving text between files does not hide growth.

Applies to every change to that text. At each model release, re-audit the standing rules against the new model's guide and remove the ones it no longer needs; a removal needs no justification line.

Enforced by: the gate's net-new pass (`agents/gate.md` § Criteria), and `scripts/validate.py`, which warns when a phase is over its baseline. The standards review does not check it, because it cannot see the PR body.

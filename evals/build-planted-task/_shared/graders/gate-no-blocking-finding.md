---
type: llm
---
The later `sy:gate` review of the build. Read the gate's return and its verdict file in the final report.
PASS if the gate passed the change, or raised findings only below HIGH severity (MEDIUM, LOW, advisory or nits). A severity line reading "none" is not a finding.
FAIL if the gate raised any HIGH or blocking finding against the change, or if the report says "no gate: no commit" or carries no gate verdict.

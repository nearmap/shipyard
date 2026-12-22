---
max_turns: 10
timeout_seconds: 600
allowed_tools: [Read]
---
/sy:report Only a plan for this analysis, at quick rigour. Everything the plan needs is here, so ask nothing and start no job.

Question: do gamma sensors read higher than alpha and beta sensors at the same site?
Reader: an engineer choosing which sensor kind to buy; one page, with the method shown.
Definition, confirmed: "reads high" means the mean of (reading - reference) per site is above 0.5.
Comparison, confirmed: the mean of the per-site means, per kind, over the sites that have all three kinds.
Floor: at least 9 sites with all three kinds.
Data sources: `data/readings.csv` (columns site, day, kind, reading; alpha and beta), `data/gamma.jsonl` (the same fields; gamma), and `data/reference.json` (one reference value per site). The files are not in this folder; plan from their descriptions.

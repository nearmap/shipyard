# Smoke Task: does the gamma sensor read high?

- **Question:** do gamma sensors read higher than alpha and beta sensors at the same site, against each site's reference value?
- **Audience and depth:** an engineer choosing which sensor kind to buy; one page, with method shown.
- **Consumer definitions:** "reads high" means the mean of (reading - reference) per site is above 0.5.
- **Targets and floors:** at least 9 sites with all three kinds.
- **Data anchors:** `data/readings.csv` (alpha, beta), `data/gamma.jsonl` (gamma), `data/reference.json` (per-site reference). Run `python make_data.py` first.
- **Output type:** a short report. Extra record section: "buying advice".
- **Glossary source:** none in this repo; start one in the plan's format lane.
- **Done when:** the plan board is published and the first pass has run on the pilot slice (the smoke stops there).

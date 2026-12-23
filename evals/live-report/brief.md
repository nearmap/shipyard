# Does the gamma sensor read high?

- **Rigour:** quick.
- **Question:** do gamma sensors read higher than alpha and beta sensors at the same site, against each site's reference value, and do their housings crack more often?
- **Audience and depth:** an engineer choosing which sensor kind to buy; one page, with the method shown.
- **Consumer definitions:** "reads high" means the mean of (reading - reference) per site is above 0.5. "Cracked" means a person sees a dark, jagged line across the housing; the short grey scratches do not count.
- **Comparisons:** mean of the per-site means, per kind, over the sites that have all three kinds; cracked tiles over all tiles, per kind.
- **Targets and floors:** at least 9 sites with all three kinds.
- **Data anchors:** `data/readings.csv` (alpha, beta), `data/gamma.jsonl` (gamma), `data/reference.json` (each site's reference value), `data/tiles/` with `data/tiles.json` (12 pictures of housings, four per kind). Run `python make_data.py` first.
- **Output type:** a short report. Extra record section: "buying advice".
- **Glossary source:** none in this repository; start one in the plan's format card.
- **Hand-over reader:** the engineer above, who gets the outputs bundle.
- **Done when:** version 1 is released: the artifact is published, and its pointer is the last ledger entry on the Task.

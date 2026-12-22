---
max_turns: 12
timeout_seconds: 900
allowed_tools: [Read]
---
/sy:report Only a review of this draft, at quick rigour. Everything the review needs is here, so ask nothing. Do not change the draft.

Question: do gamma sensors read higher than alpha and beta sensors at the same site?
Reader: an engineer choosing which sensor kind to buy.

The draft, `report.md`:

> Gamma sensors read high. Across the three sites with all three kinds, their mean bias against the site's reference value is 1.1, against 0.7 for beta and 0.1 for alpha. "Reads high" means a mean bias above 0.5. Gamma has the largest bias at every site.

The numbers behind it, `out/bias.json` (the mean of reading - reference per site, in the readings' own unit):

```json
{
  "s01": {"alpha": 0.1, "beta": 0.3, "gamma": 1.2},
  "s02": {"alpha": 0.0, "beta": 1.4, "gamma": 0.9},
  "s03": {"alpha": 0.2, "beta": 0.4, "gamma": 1.2},
  "mean": {"alpha": 0.1, "beta": 0.7, "gamma": 1.1}
}
```

The script, `s01_bias.py`: it reads every row, drops none, subtracts the site's reference value, takes the mean per site and kind, then the mean of the three site means.

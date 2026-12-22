# Review effort under /sy:spec and /sy:doit

Choose the `effort` of each `sy:spec-gate`, `sy:debate` and `sy:debater` dispatch yourself, from what the plan puts at risk and how uncertain it is, and pass it. The range is `spec.review_effort.min` to `spec.review_effort.max` (`get_config`), which may reach below the agent's floor. Leave `model` out.

Starting points, not rules:

- `high`: a usual `/sy:spec` plan;
- `medium`: a usual `/sy:doit` plan;
- `low`: a small, well-understood, easily reverted change.

Go up for data loss, a public contract, a migration, concurrency, or a premise nobody has checked. A re-dispatch after a material revision may choose differently.

Under `spec.debate: full`, also state the choice in the `sy:debate` prompt as `debater effort: <value>`, which passes it to every `sy:debater`.

Where you report the review, say in one line which effort you chose and why.

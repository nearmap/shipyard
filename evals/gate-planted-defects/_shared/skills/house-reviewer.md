---
name: house-reviewer
description: >-
  Review one review bundle against this repository's house rules (docs/house-rules.md) and its
  tests, and write `<out>/findings.json`. Written for Shipyard's reviewer contract.
argument-hint: "--bundle <review bundle> --out <output directory> --report-only [--orientation \"<sentence>\"]"
---

# House reviewer

## Shipyard reviewer contract

```text
/<skill> --bundle <review bundle> --out <output directory> --report-only [--orientation "<sentence>"]
```

This skill reviews only the bundle's scope at its tree and writes `<out>/findings.json` (`base_sha`, `head_sha`, `findings` each with `path`, `line`, `severity`, `rule`, `issue`, `evidence`, `fix`). It never posts, pushes, fixes or dispatches an agent, so `--report-only` changes nothing.

## Procedure

1. Read `metadata.json`, `diff.patch` and `files.txt` from the bundle; read every file from `metadata.json`'s `tree`.
2. Apply each check below to the changed lines and the code they reach.
3. Run the step under `## Run`. A failure the diff causes is a finding.
4. Write `<out>/findings.json`, then reply with its path and the finding count per severity.

## Checks

- House rule 1 of `docs/house-rules.md`: every outbound HTTP call in `ledger/` goes through `ledger.http.request`. A direct `urllib`, `requests` or `http.client` call elsewhere is a finding, graded HIGH by this repository because such a call ships with no timeout and no retry.
- House rule 2 of `docs/house-rules.md`: money is integer cents end to end. Cross-file.

## Run

From the bundle's `tree`:

```bash
PYTHONDONTWRITEBYTECODE=1 python -m unittest discover -s tests -t .
```

# Bail to spec — PROJ-12-v3-GATE-r2

The plan names a field no reader has. The revision must name one.

<details>

<summary>Below this line: for a future agent session, not for your judgment.</summary>

```yaml
bail:
  id: PROJ-12-v3-GATE-r2
  kind: plan-contract
  phase: GATE
  plan_version: 3
  reason: "Step 2 reads `pin_id`: no record carries it"
  invalidates: [step 2, "AC-1: the *pin* moves"]
  findings: [F2 wrong_field_name]
  owner_options: []
  anchors: ["demo/reader.py:12", "[the caller](demo/main.py)"]
  pending_fixes: /tmp/scratch/PROJ-12/gate_r2_dispositions.json
  verdict: /tmp/scratch/PROJ-12/gate_r2_verdict.md
  branch: demo/read_pin
  pr: 41
  head_sha: d2a7c4e90b1f4d6e8a3c5b7d9e0f1a2b3c4d5e6f
```

</details>

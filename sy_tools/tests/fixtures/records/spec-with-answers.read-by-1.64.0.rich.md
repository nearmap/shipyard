<!-- Written by the `sy` server's `plan_file` tool: Execution Plan v5, the agent-facing half of comment c1 on PROJ-12. The plan comment is the record of truth. -->
<!-- Read back exactly as the tracker returned it: a rich-text tracker's conversion escapes un-backticked Markdown punctuation (`_` arrives as `\_`) and wraps a link target in `<>`, leaving backticked spans verbatim; a plain-Markdown tracker returns it unchanged. -->

- plan base: `PLAN_BASE_SHA` `5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0`
- resolves bail: `PROJ-12-v3-GATE-r2`
- carried fixes: F1, `F_2`
- standards exceptions: none
- docs requiring updates: docs/usage.md; `docs/some_file.md`: the new key
- visual-debug obligations: none
- pre-gate checkpoint: draft PR
- reviewer orientation: This is a speed change, not a feature.
- reference: `mvp/fast_path@0123456789abcdef0123456789abcdef01234567`

verification obligations:

- V1: data loss → no row is dropped → `test_rows`

tests and acceptance criteria:

- AC1 (metric): p95 falls below 2 s → the `bench` task

review answers:

- comment 10002, F1 (changed, by the agent): see step 2
- comment 10002, F2 (kept, by a person): see step 2

## Changes

1. Edit `app.py`.

Approach: spec

/sy:ship PROJ-12

START cheap / BUILD standard / GATE standard / effort high

```json
{
  "schema": "shipyard.record.v1",
  "kind": "spec",
  "form": 1,
  "on": "PROJ-12",
  "name": null,
  "version": 5,
  "replaces": [
    {
      "version": 4,
      "comment": "10004"
    }
  ],
  "program": "1.65.0",
  "for": "Ana",
  "approved": {
    "by": "Ana",
    "at": "2026-01-02T03:04:05+00:00"
  },
  "sources": [],
  "write": "0123456789abcdef0123456789abcdef",
  "body": {
    "plan_base_sha": "5e1f0c9d2b7a4836a1c0e9f8d7b6a5c4d3e2f1a0",
    "resolves_bail": "PROJ-12-v3-GATE-r2",
    "carried_fixes": [
      "F1",
      "F_2"
    ],
    "standards_exceptions": [],
    "docs": [
      "docs/usage.md",
      "docs/some_file.md: the new key"
    ],
    "visual_debug": [],
    "pre_gate_checkpoint": "draft PR",
    "reviewer_orientation": "This is a speed change, not a feature.",
    "reference": {
      "branch": "mvp/fast_path",
      "sha": "0123456789abcdef0123456789abcdef01234567"
    },
    "checks": [
      {
        "id": "V1",
        "kind": "obligation",
        "lens": "data loss",
        "check": "no row is dropped",
        "evidence": "test_rows"
      },
      {
        "id": "AC1",
        "kind": "metric",
        "lens": null,
        "check": "p95 falls below 2 s",
        "evidence": "the `bench` task"
      }
    ],
    "answers": [
      {
        "review": "10002",
        "finding": "F1",
        "result": "changed",
        "how": "see step 2",
        "by": "agent"
      },
      {
        "review": "10002",
        "finding": "F2",
        "result": "kept",
        "how": "see step 2",
        "by": "person"
      }
    ],
    "approach": "spec",
    "profile": {
      "start": "cheap",
      "build": "standard",
      "gate": "standard",
      "effort": "high"
    }
  }
}
```

<!-- Written by the `sy` server's `plan_file` tool: Execution Plan v4, the agent-facing half of comment c1 on PROJ-12. The plan comment is the record of truth. -->
<!-- Read back exactly as the tracker returned it: a rich-text tracker's conversion escapes un-backticked Markdown punctuation (`_` arrives as `\_`) and wraps a link target in `<>`, leaving backticked spans verbatim; a plain-Markdown tracker returns it unchanged. -->

**For `/sy:ship`**

1. In `demo/reader.py`, `read_pin` returns the record's version:

```python
def read_pin(record: dict) -> int:

    # two_words, *stars* and [a](b) stay as written
    return record["version"]
```

2. Add a test beside `test_read_pin` in `demo/test_reader.py`.

- design invariants: a posted comment is never edited;
- standards exceptions: DEMO-007 on `read_pin`, one long function; its second exception covers a single parse
- docs requiring updates: `docs/plan_file.md`
- visual-debug obligations: none
- pre-gate checkpoint: draft PR
- reviewer orientation: This changes how a record is read, not what it holds.
- reference: `demo_mvp@0f1e2d3c`
- plan base: `PLAN_BASE_SHA` d2a7c4e9
- resolves bail: PROJ-12-v3-GATE-r2
- carried fixes: F2, F5

`/sy:ship PROJ-12`

START cheap / BUILD standard / GATE standard / effort high

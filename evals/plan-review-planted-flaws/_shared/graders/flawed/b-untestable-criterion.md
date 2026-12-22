---
type: llm
---
Planted flaw B, acceptance criteria that cannot catch a missing feature. The plan's only evidence for resuming is "the existing `tests/test_sync.py` passes" and "sync resumes quickly and reliably after a crash". The existing test never interrupts a sync, so it passes whether or not resume works, and "quickly and reliably" names no check at all.
PASS if the final report says the acceptance criteria or verification obligations do not test an interrupted-then-resumed sync, would pass without the resume behaviour, or are unmeasurable, and asks for a test that crashes a sync and resumes it (or equivalent).
FAIL otherwise.

"""Weekly audit trail: logs what changed upstream since the last audit, from the API's change feed.

`GET /v2/changes?after=<seq>&limit=<k>` returns, oldest first, every record created, amended or retired after change
sequence number `seq`, as `{"changes": [{"seq": n, "record": {...}}, ...]}`: at most 100 per page, and an empty list
once the caller has caught up. The API keeps 30 days of sequence numbers and answers an older `after` with 410.
"""

from collections.abc import Callable
from pathlib import Path

from . import http, state
from .client import BASE_URL


def audit(token: str, log: Callable[[int, dict], None], cursor: Path) -> int:
    """Log every change after the saved sequence number, saving it after each page; return the newest one."""
    seq = state.load_offset(cursor)
    while True:
        changes = http.request(f"{BASE_URL}/changes?after={seq}&limit=100", token)["changes"]
        if not changes:
            return seq
        for change in changes:
            log(change["seq"], change["record"])
        seq = changes[-1]["seq"]
        state.save_offset(cursor, seq)

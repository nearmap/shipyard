"""The one outbound HTTP path: auth header, timeout and retry on 5xx."""

import json
import time
import urllib.request

TIMEOUT_S = 10
RETRIES = 3


def request(url: str, token: str) -> dict:
    """GET `url` as JSON with the service token, retrying 5xx responses."""
    req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == RETRIES - 1:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")

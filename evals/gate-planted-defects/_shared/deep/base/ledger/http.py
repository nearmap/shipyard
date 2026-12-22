"""The one outbound HTTP path: auth header, timeout and retry on 5xx."""

import json
import time
import urllib.request

TIMEOUT_S = 10
RETRIES = 3


def request(url: str, token: str, body: dict | None = None) -> dict:
    """GET `url` as JSON with the service token, or POST `body` to it as JSON, retrying 5xx responses."""
    data = None if body is None else json.dumps(body).encode()
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, headers=headers)
    for attempt in range(RETRIES):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_S) as resp:
                return json.load(resp)
        except urllib.error.HTTPError as exc:
            if exc.code < 500 or attempt == RETRIES - 1:
                raise
            time.sleep(2**attempt)
    raise AssertionError("unreachable")

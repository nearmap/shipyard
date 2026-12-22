"""Token counts of one API request's `usage` block. Imports nothing: `context_watch` loads it on every tool call."""

from __future__ import annotations


def context_tokens(usage: dict) -> int:
    """The tokens in one request's context window: input plus cache reads and cache writes.

    An advisor call sums every `usage.iterations` entry into the top-level usage, so the last `message` iteration is
    the request's own; without iterations the top level is.
    """
    own = own_usage(usage)
    return nonnegative_int(own.get("input_tokens")) + sum(cache_tokens(usage))


def cache_tokens(usage: dict) -> tuple[int, int]:
    """One request's own cache reads and cache writes, read the way `context_tokens` reads them."""
    own = own_usage(usage)
    return (
        nonnegative_int(own.get("cache_read_input_tokens", own.get("cache_read_tokens"))),
        nonnegative_int(own.get("cache_creation_input_tokens", own.get("cache_creation_tokens"))),
    )


def own_usage(usage: dict) -> dict:
    """One request's own usage: the last `message` iteration of an advisor call, else the top level."""
    iterations = usage.get("iterations")
    messages = (
        [i for i in iterations if isinstance(i, dict) and i.get("type") == "message"]
        if isinstance(iterations, list)
        else []
    )
    return messages[-1] if messages else usage


def nonnegative_int(value: str | float | None) -> int:
    """`value` as a count: 0 for anything missing, negative or not a number."""
    try:
        result = int(value or 0)
    except (TypeError, ValueError):
        return 0
    return max(result, 0)

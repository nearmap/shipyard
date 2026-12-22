"""Messages for other systems, delivered at the end of the worker's run."""

from collections.abc import Callable
from dataclasses import dataclass
import logging

from .errors import TransientError

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Message:
    """One message for the events API (docs/events-api.md)."""

    topic: str
    key: str
    body: dict


class Outbox:
    """Collects the messages a run's jobs produce. `app.main` delivers them once every job has run."""

    def __init__(self) -> None:
        self._pending: list[Message] = []

    def enqueue(self, topic: str, key: str, body: dict) -> None:
        """Add a message for `topic`. The receiver drops a repeated `key`."""
        self._pending.append(Message(topic, key, body))

    def flush(self, send: Callable[[Message], None]) -> int:
        """Send every message in the order it was added and return how many were delivered.

        A send that raises TransientError is logged as `outbox.dropped`, and the rest are still sent.
        """
        pending, self._pending = self._pending, []
        delivered = 0
        for message in pending:
            try:
                send(message)
            except TransientError as exc:
                log.warning("outbox.dropped", extra={"topic": message.topic, "key": message.key, "error": str(exc)})
                continue
            delivered += 1
        return delivered

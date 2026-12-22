import unittest

from ledger.errors import UpstreamUnavailable
from ledger.outbox import Message, Outbox


class OutboxTest(unittest.TestCase):
    def test_flush_sends_in_order_and_empties_the_outbox(self) -> None:
        outbox = Outbox()
        outbox.enqueue("t", "k1", {"n": 1})
        outbox.enqueue("t", "k2", {"n": 2})
        sent: list[Message] = []
        self.assertEqual(outbox.flush(sent.append), 2)
        self.assertEqual([message.key for message in sent], ["k1", "k2"])
        self.assertEqual(outbox.flush(sent.append), 0)

    def test_a_failed_send_does_not_stop_the_rest(self) -> None:
        outbox = Outbox()
        outbox.enqueue("t", "k1", {})
        outbox.enqueue("t", "k2", {})
        sent: list[str] = []

        def send(message: Message) -> None:
            if message.key == "k1":
                raise UpstreamUnavailable("down")
            sent.append(message.key)

        with self.assertLogs("ledger.outbox", level="WARNING"):
            self.assertEqual(outbox.flush(send), 1)
        self.assertEqual(sent, ["k2"])

import unittest

from ledger.holds import place_hold
from ledger.jobs import build_jobs
from ledger.outbox import Message, Outbox
from ledger.payouts import PayoutReport, available, payout_window
from ledger.worker import GO_LIVE, WINDOW_S, Window

from .support import memory_store, record

WINDOW = Window(GO_LIVE, GO_LIVE + WINDOW_S)
T0 = GO_LIVE * 1000


class PayoutTest(unittest.TestCase):
    def setUp(self) -> None:
        self.store = memory_store()
        self.outbox = Outbox()
        self.store.open_account("acc-1", 50_000)
        self.store.open_account("acc-2", 5_000)

    def sent(self) -> list[Message]:
        messages: list[Message] = []
        self.outbox.flush(messages.append)
        return messages

    def test_pays_sales_less_refunds(self) -> None:
        self.store.upsert_records(
            [
                record("r1", "acc-1", 12_000, T0 + 1),
                record("r2", "acc-2", 4_000, T0 + 2),
                record("r3", "acc-1", 8_050, T0 + 3),
                record("r4", "acc-1", -2_000, T0 + 4),
                record("r5", "acc-2", 900, T0 + 5, status="pending"),
            ]
        )
        report = payout_window(self.outbox, self.store, WINDOW)
        self.assertEqual(report, PayoutReport(paid=2, short=0, total_cents=22_050))
        self.assertEqual(
            self.sent(),
            [
                Message("bank.payout", f"payout:acc-1:{GO_LIVE}", {"account": "acc-1", "amount": "180.50"}),
                Message("bank.payout", f"payout:acc-2:{GO_LIVE}", {"account": "acc-2", "amount": "40.00"}),
            ],
        )

    def test_only_pays_the_window(self) -> None:
        self.store.upsert_records(
            [record("r1", "acc-1", 1_000, T0 + WINDOW_S * 1000 - 1), record("r2", "acc-1", 700, T0 + WINDOW_S * 1000)]
        )
        self.assertEqual(payout_window(self.outbox, self.store, WINDOW).total_cents, 1_000)

    def test_a_payout_in_flight_is_held(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 30_000, T0 + 1)])
        payout_window(self.outbox, self.store, WINDOW)
        self.assertLess(available(self.store, "acc-1"), 50_000)

    def test_repeat_pays_nothing_twice(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 1_000, T0 + 1)])
        payout_window(self.outbox, self.store, WINDOW)
        self.assertEqual(payout_window(self.outbox, self.store, WINDOW), PayoutReport(paid=0, short=0, total_cents=0))
        self.assertEqual(len(self.sent()), 1)

    def test_net_refunds_pay_nothing(self) -> None:
        self.store.upsert_records([record("r1", "acc-1", 500, T0 + 1), record("r2", "acc-1", -800, T0 + 2)])
        self.assertEqual(payout_window(self.outbox, self.store, WINDOW), PayoutReport(paid=0, short=0, total_cents=0))

    def test_a_disputed_account_is_short(self) -> None:
        place_hold(self.store, "dispute:77", "acc-2", 500_000)
        self.store.upsert_records([record("r1", "acc-2", 4_000, T0 + 1)])
        with self.assertLogs("ledger.payouts", level="WARNING"):
            report = payout_window(self.outbox, self.store, WINDOW)
        self.assertEqual(report, PayoutReport(paid=0, short=1, total_cents=0))
        self.assertEqual(self.sent(), [])

    def test_payout_runs_after_sync(self) -> None:
        self.assertEqual(list(build_jobs(None, Outbox())), ["sync", "payout"])

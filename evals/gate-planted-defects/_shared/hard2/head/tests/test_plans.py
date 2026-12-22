import unittest

from ledger.plans import account_plans, fee_bps

from .fakes import FakeClient


class PlansTest(unittest.TestCase):
    def test_reads_every_page_of_the_directory(self) -> None:
        client = FakeClient({f"acc-{n}": "standard" for n in range(250)}, {"standard": 30})
        plans = account_plans(client)
        self.assertEqual(len(plans), 250)
        self.assertEqual(plans["acc-249"], "standard")

    def test_an_empty_directory_has_no_plans(self) -> None:
        self.assertEqual(account_plans(FakeClient({}, {})), {})

    def test_a_plans_fee_is_fetched_once(self) -> None:
        client = FakeClient({}, {"standard": 30, "partner": 20})
        self.assertEqual([fee_bps(client, "partner"), fee_bps(client, "partner")], [20, 20])
        self.assertEqual(client.plan_fetches, 1)

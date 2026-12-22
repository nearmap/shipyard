import unittest

from ledger.pricing import price


class PriceTest(unittest.TestCase):
    def test_price_normalises_sku(self) -> None:
        self.assertEqual(price(" a100 "), 1250)

import unittest

from ledger.pricing import CATALOGUE_DEFAULT_CENTS, price, price_or_default


class PriceTest(unittest.TestCase):
    def test_price_normalises_sku(self) -> None:
        self.assertEqual(price(" a100 "), 1250)

    def test_unknown_sku_defaults(self) -> None:
        self.assertEqual(price_or_default("ZZZ"), CATALOGUE_DEFAULT_CENTS)

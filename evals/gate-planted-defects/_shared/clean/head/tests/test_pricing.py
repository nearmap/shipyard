import unittest

from ledger.pricing import normalise_sku, price


class PriceTest(unittest.TestCase):
    def test_price_normalises_sku(self) -> None:
        self.assertEqual(price(" a100 "), 1250)

    def test_normalise_sku(self) -> None:
        self.assertEqual(normalise_sku("  b200\n"), "B200")

    def test_unknown_sku_raises(self) -> None:
        with self.assertRaises(KeyError):
            price("ZZZ")

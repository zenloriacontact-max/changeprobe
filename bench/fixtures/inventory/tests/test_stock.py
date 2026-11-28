import unittest

from inventory.services.stock import low_stock


class StockTest(unittest.TestCase):
    def test_low_stock(self):
        self.assertEqual(low_stock(), ["A1", "C3"])

import unittest

from inventory import api  # noqa: F401  (registers routes)
from inventory.web import router


class ApiTest(unittest.TestCase):
    def test_item(self):
        self.assertEqual(router.dispatch("GET", "/items/B2"), {"sku": "B2", "qty": 12})

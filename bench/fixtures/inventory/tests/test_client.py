import unittest
from unittest import mock

from client import sync
from inventory import api  # noqa: F401
from inventory.web import router


class ClientTest(unittest.TestCase):
    def test_fetch_item_uses_items_route(self):
        with mock.patch("client.http.get", side_effect=lambda url: router.dispatch("GET", url.split("local", 1)[1])):
            self.assertEqual(sync.fetch_item("A1")["qty"], 3)

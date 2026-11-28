import unittest

from inventory.plugins import load_exporter


class PluginTest(unittest.TestCase):
    def test_csv(self):
        self.assertEqual(load_exporter("csv_export").export([[1, 2]]), "1,2")

import os
import subprocess
import sys
import unittest

import helpers


class DirectoryPluginTest(unittest.TestCase):
    def test_directory_edition_is_in_sync_and_text_only(self):
        r = subprocess.run([sys.executable, os.path.join(helpers.ROOT, "tools", "build_directory_plugin.py"), "--check"],
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.assertEqual(r.returncode, 0, r.stdout.decode())
        allowed = (".md", ".json", ".png", "LICENSE")
        for dirpath, _, names in os.walk(os.path.join(helpers.ROOT, "directory-plugin")):
            for n in names:
                self.assertTrue(n.endswith(allowed), "directory edition must stay text-only: %s" % n)


if __name__ == "__main__":
    unittest.main()

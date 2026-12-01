import os
import tempfile
import tomllib
import unittest
from unittest import mock

import _path  # noqa: F401
from engram.store import home


class HomeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(self.tmp.name, "eng")
        p = mock.patch.dict(os.environ, {"ENGRAM_HOME": self.root})
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def write_cfg(self, text):
        with open(os.path.join(self.root, "config.toml"), "w") as f:
            f.write(text)

    def test_env_override_and_layout(self):
        self.assertEqual(home.root(), self.root)
        created = home.init()
        self.assertEqual(len(created), 4)
        for d in ("cards", "inbox"):
            self.assertTrue(os.path.isdir(os.path.join(self.root, d)))
        self.assertEqual(home.init(), [])  # idempotent

    def test_init_keeps_existing_config(self):
        os.makedirs(self.root)
        self.write_cfg('mode = "manual"\n')
        home.init()
        self.assertEqual(home.load_config()["mode"], "manual")

    def test_template_parses_to_defaults(self):
        self.assertEqual(tomllib.loads(home.CONFIG_TEMPLATE), home.DEFAULTS)

    def test_bad_values_fall_back(self):
        os.makedirs(self.root)
        self.write_cfg('mode = "turbo"\ndaily_cap = -1\nignore = ["work-*"]\n')
        cfg = home.load_config()
        self.assertEqual((cfg["mode"], cfg["daily_cap"], cfg["ignore"]), ("auto", 5, ["work-*"]))
        self.write_cfg("not toml [")
        self.assertEqual(home.load_config(), home.DEFAULTS)

    def test_weekly_limit_percent(self):
        os.makedirs(self.root)
        self.assertEqual(home.load_config()["weekly_limit_percent"], 70)
        self.write_cfg("weekly_limit_percent = 90\n")
        self.assertEqual(home.load_config()["weekly_limit_percent"], 90)
        for bad in ("101", "-1", '"70"', "70.5", "true"):
            self.write_cfg(f"weekly_limit_percent = {bad}\n")
            self.assertEqual(home.load_config()["weekly_limit_percent"], 70, bad)

    def test_missing_config(self):
        self.assertEqual(home.load_config(), home.DEFAULTS)


if __name__ == "__main__":
    unittest.main()

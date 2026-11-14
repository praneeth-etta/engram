import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import _path  # noqa: F401
from engram import cli

CLI = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src", "engram", "cli.py")

CARD = {"kind": "gotcha", "title": "Loopback bind fails ALB health checks", "project": "api",
        "tags": ["ecs", "docker"], "in_short": "uvicorn binds 127.0.0.1 by default.",
        "pattern": "Bind 0.0.0.0 inside containers that sit behind a load balancer.",
        "instance": "Dockerfile CMD got --host 0.0.0.0. Old env had API_KEY=abcdef123456."}


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "eng")
        p = mock.patch.dict(os.environ, {"ENGRAM_HOME": self.home})
        p.start()
        self.addCleanup(p.stop)

    def run_cli(self, argv, stdin=""):
        out = io.StringIO()
        code = cli.main(argv, io.StringIO(stdin), out)
        return code, out.getvalue()

    def test_write_card_redacts_and_indexes(self):
        code, out = self.run_cli(["write-card"], json.dumps(CARD))
        self.assertEqual(code, 0, out)
        path = out.strip()
        self.assertTrue(path.startswith(os.path.join(self.home, "cards")))
        text = open(path).read()
        self.assertNotIn("abcdef123456", text)
        self.assertIn("Loopback bind", open(os.path.join(self.home, "index.md")).read())

    def test_write_card_rejects_bad_input(self):
        self.assertEqual(self.run_cli(["write-card"], "not json")[0], 2)
        code, out = self.run_cli(["write-card"], json.dumps({"kind": "flow", "title": "x"}))
        self.assertEqual(code, 2)
        self.assertIn("missing fields", out)

    def test_find(self):
        self.run_cli(["write-card"], json.dumps(CARD))
        self.run_cli(["write-card"], json.dumps(dict(CARD, title="Health check grace period", kind="technique",
                                                     tags=["ecs"], pattern="Give slow starters a grace period.")))
        code, out = self.run_cli(["find"], "health ECS")
        self.assertEqual(code, 0)
        self.assertLess(out.index("Health check grace"), out.index("Loopback bind"))  # title hit ranks first
        _, out = self.run_cli(["find", "--kind", "gotcha"], "health")
        self.assertNotIn("grace", out)
        _, out = self.run_cli(["find"], "kubernetes")
        self.assertIn("no cards match (2 searched)", out)

    def test_find_query_is_not_shell_parsed(self):
        self.run_cli(["write-card"], json.dumps(CARD))
        _, out = self.run_cli(["find"], "'; rm -rf / #")
        self.assertIn("no cards match", out)

    def test_runs_as_a_script(self):
        # The way skills call it: python3 <plugin root>/src/engram/cli.py, from any cwd.
        env = dict(os.environ, ENGRAM_HOME=self.home)
        r = subprocess.run([sys.executable, CLI, "init"], capture_output=True, text=True, env=env, cwd=self.tmp.name)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn(f"treasury: {self.home}", r.stdout)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "config.toml")))


if __name__ == "__main__":
    unittest.main()

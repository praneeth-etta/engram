import json
import os
import tempfile
import unittest
from unittest import mock

import _fake_claude
import _path  # noqa: F401
from engram import distil


class WeeklyUsageTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bin_dir = _fake_claude.install(tmp.name)
        p = mock.patch.dict(os.environ, {"PATH": bin_dir + os.pathsep + os.environ.get("PATH", "")})
        p.start()
        self.addCleanup(p.stop)

    def usage(self, text):
        with mock.patch.dict(os.environ, {"FAKE_CLAUDE_USAGE": text}):
            return distil.weekly_usage_percent()

    def test_reads_the_weekly_line(self):
        text = ("Warning: this sign-in can end at any time\nYou are using your subscription\n\n"
                "Current session: 9% used · resets Nov 26, 10am (UTC)\n"
                "Current week (all models): 25% used · resets Nov 28, 6pm (UTC)\n")
        self.assertEqual(self.usage(text), 25)
        self.assertEqual(self.usage("Current week (all models): 100% used"), 100)

    def test_unreadable_output_is_none(self):
        self.assertIsNone(self.usage("Current session: 9% used"))
        self.assertIsNone(self.usage("Current week (all models): lots used"))
        self.assertIsNone(self.usage(""))

    def test_no_claude_on_path_is_none(self):
        with mock.patch.dict(os.environ, {"PATH": "/nonexistent"}):
            self.assertIsNone(distil.weekly_usage_percent())

    def test_hooks_are_switched_off_for_the_call(self):
        with mock.patch("subprocess.run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="Current week (all models): 5% used")
            self.assertEqual(distil.weekly_usage_percent(), 5)
        kw = run.call_args.kwargs
        self.assertEqual(kw["env"]["ENGRAM_DISTILLING"], "1")
        self.assertEqual(run.call_args.args[0][1:], ["-p", "/usage"])


class RunClaudeFlagsTest(unittest.TestCase):
    def test_distil_call_is_lean_and_the_prompt_comes_last(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = os.path.join(tmp, "calls.jsonl")
            env = {"PATH": _fake_claude.install(tmp) + os.pathsep + os.environ.get("PATH", ""), "FAKE_CLAUDE_LOG": log}
            with mock.patch.dict(os.environ, env):
                r = distil.run_claude("THE TASK", "haiku")
            with open(log) as f:
                call = json.loads(f.readline())
        self.assertIsNone(r["error"])
        argv = call["argv"]
        self.assertEqual(argv[-1], "THE TASK")
        for flag in distil.LEAN_FLAGS:
            self.assertIn(flag, argv)
        self.assertFalse([a for a in argv if a.startswith("--tools")])   # restricting tools made replies chatty
        self.assertEqual(call["distilling"], "1")


if __name__ == "__main__":
    unittest.main()

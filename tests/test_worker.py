import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _fake_claude
import _path  # noqa: F401
from engram import pipeline, worker

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "transcripts")
CARD = {"kind": "gotcha", "title": "A lesson", "in_short": "s", "pattern": "p"}
TODAY = "2026-11-14"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "eng")
        self.data = os.path.join(self.tmp.name, "data")
        self.calls = os.path.join(self.tmp.name, "calls.jsonl")
        bin_dir = _fake_claude.install(self.tmp.name)
        self.env = {"ENGRAM_HOME": self.home, "CLAUDE_PLUGIN_DATA": self.data, "FAKE_CLAUDE_LOG": self.calls,
                    "PATH": bin_dir + os.pathsep + os.environ.get("PATH", ""), "FAKE_CLAUDE_REPLY": json.dumps({"cards": [CARD]})}
        p = mock.patch.dict(os.environ, self.env)
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("ENGRAM_DISTILLING", None)
        os.makedirs(os.path.join(self.data, "pending"))
        self.config('mode = "auto"\ndaily_cap = 5\nmodel = "haiku"\n')

    def config(self, text):
        os.makedirs(self.home, exist_ok=True)
        with open(os.path.join(self.home, "config.toml"), "w") as f:
            f.write(text)

    def digest(self, sid, age=0):
        p = os.path.join(self.data, "pending", f"{sid}.md")
        with open(p, "w") as f:
            f.write(f"# Session digest {sid}\nproject: demo\ncwd: /work/demo\n\nUSER: hi\n")
        t = time.time() - age
        os.utime(p, (t, t))
        return p

    def pending(self):
        return sorted(os.listdir(os.path.join(self.data, "pending")))

    def inbox(self):
        d = os.path.join(self.home, "inbox")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def fake_calls(self):
        if not os.path.exists(self.calls):
            return []
        with open(self.calls) as f:
            return [json.loads(l) for l in f]


class WorkerTest(Base):
    def test_distils_pending_with_guard_and_model(self):
        self.digest("old", age=100)
        self.digest("new")
        self.assertEqual(worker.run(self.data, TODAY), 2)
        self.assertEqual(self.pending(), [])
        self.assertEqual(len(self.inbox()), 2)
        calls = self.fake_calls()
        self.assertEqual(len(calls), 2)
        for c in calls:
            self.assertEqual(c["distilling"], "1")
            self.assertEqual(c["cwd"], self.data)
            self.assertEqual(c["argv"][:6], ["-p", "--model", "haiku", "--allowedTools", "Read", "--output-format"])
        self.assertIn("old.distilling", calls[0]["argv"][-1])  # oldest first, and claimed while running
        self.assertIn("prompts/distill.md", calls[0]["argv"][-1])
        self.assertEqual(worker.load_state(self.data, TODAY)["count"], 2)
        self.assertFalse(os.path.exists(os.path.join(self.data, worker.LOCK)))

    def test_context_lists_existing_cards(self):
        self.digest("a")
        worker.run(self.data, TODAY)  # writes a candidate, not a card; accept one by hand:
        from engram import cli
        import io
        cli.main(["--data", self.data, "accept", self.inbox()[0][:-3]], io.StringIO(), io.StringIO())
        self.digest("b")
        worker.run(self.data, TODAY)
        self.assertIn("A lesson", self.fake_calls()[-1]["argv"][-1])

    def test_daily_cap(self):
        self.config('mode = "auto"\ndaily_cap = 2\n')
        for i in range(3):
            self.digest(f"s{i}", age=10 - i)
        self.assertEqual(worker.run(self.data, TODAY), 2)
        self.assertEqual(self.pending(), ["s2.md"])
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(worker.run(self.data, "2026-11-15"), 1)

    def test_manual_mode_does_nothing(self):
        self.config('mode = "manual"\n')
        self.digest("a")
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(self.fake_calls(), [])

    def test_bad_reply_keeps_digest_then_gives_up(self):
        os.environ["FAKE_CLAUDE_REPLY"] = "Here are your cards!"
        self.digest("a")
        for _ in range(worker.MAX_FAILURES):
            self.assertEqual(worker.run(self.data, TODAY), 1)
            self.assertEqual(self.pending(), ["a.md"])
        self.assertEqual(worker.run(self.data, TODAY), 0)  # given up; left for /engram:review
        self.assertEqual([os.path.basename(p) for p in worker.given_up(self.data, TODAY)], ["a.md"])
        with open(os.path.join(self.data, "worker.log.jsonl")) as f:
            self.assertIn("bad reply", json.loads(f.readline())["error"])

    def test_missing_claude(self):
        os.environ["PATH"] = "/nonexistent"
        self.digest("a")
        worker.run(self.data, TODAY)
        self.assertEqual(self.pending(), ["a.md"])
        with open(os.path.join(self.data, "worker.log.jsonl")) as f:
            self.assertIn("not found", f.read())

    def test_live_lock_blocks_and_stale_lock_is_replaced(self):
        self.digest("a")
        lock = os.path.join(self.data, worker.LOCK)
        with open(lock, "w") as f:
            f.write(str(os.getpid()))  # alive
        self.assertEqual(worker.run(self.data, TODAY), 0)
        with open(lock, "w") as f:
            f.write("999999999")  # no such process
        self.assertEqual(worker.run(self.data, TODAY), 1)

    def test_crashed_claim_is_restored(self):
        p = self.digest("a")
        os.replace(p, p[:-3] + ".distilling")
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(self.pending(), [])

    def test_review_does_not_list_a_claimed_digest(self):
        p = self.digest("a")
        os.replace(p, p[:-3] + ".distilling")
        from engram import cli
        import io
        out = io.StringIO()
        cli.main(["--data", self.data, "pending"], io.StringIO(), out)
        self.assertEqual(out.getvalue(), "no pending sessions\n")


class AutoModeNoticeTest(Base):
    def test_notice_skips_what_the_worker_will_handle(self):
        self.digest("a")
        with mock.patch.object(pipeline, "maybe_start_worker"):
            self.assertIsNone(pipeline.on_session_start(self.data, today=TODAY))
        self.config('mode = "auto"\ndaily_cap = 0\n')  # cap used up: tell the user
        self.assertEqual(pipeline.on_session_start(self.data, today="2026-11-15"),
                         "engram: 1 session ready to distil. Run /engram:review.")

    def test_no_worker_without_work_or_cap(self):
        with mock.patch("subprocess.Popen") as popen:
            pipeline.on_session_start(self.data, today=TODAY)
            self.digest("a")
            self.config('mode = "manual"\n')
            pipeline.on_session_start(self.data, today=TODAY)
            popen.assert_not_called()


class HookStartsDetachedWorkerTest(Base):
    def test_session_start_returns_before_the_worker_finishes(self):
        import shutil
        sid = "d9243d7c-1726-4da8-acae-f62e59181d93"
        src = os.path.join(FIX, "error_recovery")
        shutil.copytree(src, os.path.join(self.tmp.name, "proj"))
        with open(os.path.join(self.data, "queue.jsonl"), "w") as f:
            f.write(json.dumps({"session_id": sid, "cwd": "/work/m0",
                                "transcript_path": os.path.join(self.tmp.name, "proj", sid + ".jsonl")}) + "\n")
        env = dict(os.environ, FAKE_CLAUDE_SLEEP="3")
        t0 = time.time()
        r = subprocess.run([sys.executable, os.path.join(ROOT, "src", "engram", "hooks", "session_start.py")],
                           input="{}", capture_output=True, text=True, env=env, timeout=30)
        elapsed = time.time() - t0
        self.assertEqual((r.returncode, r.stdout), (0, ""))  # auto mode: nothing to tell yet
        self.assertLess(elapsed, 2.5)
        for _ in range(100):
            if self.inbox():
                break
            time.sleep(0.1)
        self.assertEqual(len(self.inbox()), 1)
        self.assertEqual(self.fake_calls()[0]["distilling"], "1")


class GoldenRunnerWithFakeTest(Base):
    def test_runner_end_to_end_without_a_model(self):
        os.environ["FAKE_CLAUDE_REPLY"] = '{"cards": []}'
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "golden", "run_golden.py"),
                            "missing_file_cat", "missing_config_dir"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2/2 passed", r.stdout)


if __name__ == "__main__":
    unittest.main()

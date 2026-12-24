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
from engram import distil, pipeline, worker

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

    def digest(self, sid, age=0, sha=None):
        p = os.path.join(self.data, "pending", f"{sid}.md")
        with open(p, "w") as f:
            sha_line = f"events_sha: {sha}\n" if sha else ""
            f.write(f"# Session digest {sid}\nproject: demo\ncwd: /work/demo\n{sha_line}\nUSER: hi\n")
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
            self.assertEqual(c["argv"][:5], ["-p", "--model", "haiku", "--allowedTools", "Read"])
            self.assertIn("--output-format", c["argv"])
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
        # The usage check runs first, so without claude the worker pauses ("unreadable") before any call.
        os.environ["PATH"] = "/nonexistent"
        self.digest("a")
        worker.run(self.data, TODAY)
        self.assertEqual(self.pending(), ["a.md"])
        with open(os.path.join(self.data, "worker.log.jsonl")) as f:
            self.assertIn("unreadable", f.read())

    def test_missing_claude_with_the_usage_check_off(self):
        self.config('mode = "auto"\nweekly_limit_percent = 100\n')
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


class WeeklyLimitTest(Base):
    def usage(self, week):
        os.environ["FAKE_CLAUDE_USAGE"] = f"Current session: 1% used\nCurrent week (all models): {week}% used"

    def state(self):
        return worker.load_state(self.data, TODAY)

    def test_stops_at_the_limit_and_leaves_the_digest(self):
        self.usage(70)
        self.digest("a")
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(self.pending(), ["a.md"])
        self.assertEqual(self.fake_calls(), [])
        self.assertEqual(self.state()["count"], 0)
        paused = worker.paused(self.data, home_cfg(), TODAY)
        self.assertEqual((paused["percent"], paused["limit"]), (70, 70))
        self.assertFalse(os.path.exists(os.path.join(self.data, "errors.log")))

    def test_runs_below_the_limit_and_clears_an_old_pause(self):
        self.usage(70)
        self.digest("a")
        worker.run(self.data, TODAY)
        self.usage(69)
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(self.pending(), [])
        self.assertIsNone(worker.paused(self.data, home_cfg(), TODAY))

    def test_unreadable_usage_stops_and_logs(self):
        os.environ["FAKE_CLAUDE_USAGE"] = "something else entirely"
        self.digest("a")
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(self.pending(), ["a.md"])
        self.assertIsNone(worker.paused(self.data, home_cfg(), TODAY)["percent"])
        with open(os.path.join(self.data, "errors.log")) as f:
            self.assertIn("could not read the weekly usage", f.read())

    def test_limit_100_skips_the_check(self):
        self.config('mode = "auto"\nweekly_limit_percent = 100\n')
        os.environ["FAKE_CLAUDE_USAGE"] = "Current week (all models): 99% used"
        self.digest("a")
        self.assertEqual(worker.run(self.data, TODAY), 1)

    def test_a_pause_ends_when_the_limit_setting_changes(self):
        self.usage(80)
        self.digest("a")
        worker.run(self.data, TODAY)
        self.assertIsNotNone(worker.paused(self.data, home_cfg(), TODAY))
        self.config('mode = "auto"\nweekly_limit_percent = 90\n')
        self.assertIsNone(worker.paused(self.data, home_cfg(), TODAY))
        self.assertEqual(worker.run(self.data, TODAY), 1)


def home_cfg():
    from engram.store import home
    return home.load_config()


class SkippedSessionTest(Base):
    def test_a_skipped_digest_is_set_aside_without_a_model_call(self):
        self.digest("keep")
        self.digest("skipme", age=100)             # older, so it would be taken first
        distil.add_skipped(self.data, "skipme")
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(sorted(os.listdir(os.path.join(self.data, "pending"))), ["skipme.skipped"])   # kept, for unskip
        self.assertEqual(len(self.fake_calls()), 1)
        self.assertIn("keep.distilling", self.fake_calls()[0]["argv"][-1])   # claimed before the call
        self.assertEqual(worker.load_state(self.data, TODAY)["count"], 1)   # the skip cost no call against the cap
        with open(os.path.join(self.data, "worker.log.jsonl")) as f:
            rows = [json.loads(l) for l in f]
        self.assertEqual(rows[0]["session_id"], "skipme")
        self.assertIn("skipped", rows[0])


class CrashRecoveryTest(Base):
    """Issue #1: what happens after the machine stops while a worker is running."""

    def lock(self, **fields):
        with open(os.path.join(self.data, worker.LOCK), "w") as f:
            json.dump(fields, f)

    def claim(self, sid):
        p = self.digest(sid)
        os.replace(p, p[:-3] + ".distilling")

    def lock_exists(self):
        return os.path.exists(os.path.join(self.data, worker.LOCK))

    def test_lock_records_pid_and_deadline(self):
        before = time.time()
        deadline = worker.acquire(self.data)
        with open(os.path.join(self.data, worker.LOCK)) as f:
            lock = json.load(f)
        self.assertEqual(lock["pid"], os.getpid())
        self.assertGreaterEqual(lock["started_at"], before)
        self.assertEqual(lock["deadline"], deadline)
        self.assertAlmostEqual(deadline - lock["started_at"], worker.MAX_RUN_SECONDS)

    def test_lone_claim_with_no_lock_is_restored_and_a_worker_starts(self):
        self.claim("a")              # case 2: a claim, nothing else pending, no lock (worker died on an exception)
        with mock.patch("subprocess.Popen") as popen:
            pipeline.on_session_start(self.data, today=TODAY)
            popen.assert_called_once()
        self.assertEqual(self.pending(), ["a.md"])

    def test_claim_behind_a_dead_pid_lock_is_restored(self):
        self.claim("a")
        self.lock(pid=999999999, started_at=time.time(), deadline=time.time() + 3600)
        self.assertEqual(worker.recover_stale(self.data), 1)
        self.assertEqual(self.pending(), ["a.md"])
        self.assertFalse(self.lock_exists())

    def test_expired_lock_is_stale_even_if_its_pid_is_alive(self):
        # case 3: after a restart the saved PID can belong to an unrelated, running process
        self.claim("a")
        gone = time.time() - worker.MAX_RUN_SECONDS - worker.LOCK_GRACE - 10
        self.lock(pid=os.getpid(), started_at=gone - worker.MAX_RUN_SECONDS, deadline=gone)
        self.assertFalse(worker.is_running(self.data))
        self.assertEqual(worker.recover_stale(self.data), 1)
        self.assertFalse(self.lock_exists())

    def test_live_worker_keeps_its_lock_and_its_claim(self):
        self.claim("a")
        self.lock(pid=os.getpid(), started_at=time.time(), deadline=time.time() + 3600)
        self.assertTrue(worker.is_running(self.data))
        self.assertEqual(worker.recover_stale(self.data), 0)
        self.assertEqual(self.pending(), ["a.distilling"])
        self.assertTrue(self.lock_exists())

    def test_deadline_grace_covers_a_call_started_just_before_it(self):
        just_past = time.time() - 5
        self.lock(pid=os.getpid(), started_at=just_past - worker.MAX_RUN_SECONDS, deadline=just_past)
        self.assertTrue(worker.is_running(self.data))

    def test_expired_lock_is_taken_over_by_a_new_worker(self):
        self.digest("a")
        gone = time.time() - worker.MAX_RUN_SECONDS - worker.LOCK_GRACE - 10
        self.lock(pid=os.getpid(), started_at=gone - worker.MAX_RUN_SECONDS, deadline=gone)
        self.assertEqual(worker.run(self.data, TODAY), 1)

    def test_garbled_lock_counts_as_stale(self):
        self.claim("a")
        with open(os.path.join(self.data, worker.LOCK), "w") as f:
            f.write("{not json")
        self.assertEqual(worker.recover_stale(self.data), 1)

    def test_worker_starts_no_new_digest_past_its_deadline(self):
        self.digest("a")
        self.digest("b")
        real, calls = time.time, []

        def clock():                 # the first reading is the lock's start; after that the deadline has passed
            calls.append(1)
            return real() if len(calls) == 1 else real() + worker.MAX_RUN_SECONDS + 1
        with mock.patch.object(worker.time, "time", clock):
            self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(self.pending(), ["a.md", "b.md"])
        self.assertFalse(self.lock_exists())

    def test_unchanged_session_is_not_distilled_again(self):
        # case 4: cards were written, then the machine stopped before the digest was removed
        self.digest("a", sha="h1")
        worker.run(self.data, TODAY)
        self.assertEqual(len(self.inbox()), 1)
        self.assertEqual(len(self.fake_calls()), 1)
        self.digest("a", sha="h1")               # the digest that survived the stop: same content
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(self.pending(), [])
        self.assertEqual(len(self.inbox()), 1)   # no duplicate candidate
        self.assertEqual(len(self.fake_calls()), 1)   # and no model call
        self.assertEqual(worker.load_state(self.data, TODAY)["count"], 1)  # and nothing spent
        with open(os.path.join(self.data, "worker.log.jsonl")) as f:
            self.assertIn("content unchanged", f.read())

    def test_distil_log_records_the_hash_before_the_digest_is_removed(self):
        self.digest("a", sha="h1")
        worker.run(self.data, TODAY)
        with open(os.path.join(self.data, "distil.log.jsonl")) as f:
            row = json.loads(f.readline())
        self.assertEqual((row["session_id"], row["events_sha"], row["cards"]), ("a", "h1", 1))

    def test_resumed_session_with_new_content_is_distilled_again(self):
        # the session was distilled, its candidates are still unreviewed, and it was resumed and worked on
        self.digest("a", sha="h1")
        worker.run(self.data, TODAY)
        self.digest("a", sha="h2")               # same session id, different content
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(len(self.fake_calls()), 2)

    def test_unchanged_session_stays_skipped_after_review(self):
        # accepted or discarded candidates leave the inbox, but the log remembers what was distilled
        self.digest("a", sha="h1")
        worker.run(self.data, TODAY)
        for name in self.inbox():
            os.remove(os.path.join(self.home, "inbox", name))
        self.digest("a", sha="h1")
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(len(self.fake_calls()), 1)

    def test_session_that_gave_no_cards_is_not_paid_for_twice(self):
        os.environ["FAKE_CLAUDE_REPLY"] = '{"cards": []}'
        self.digest("a", sha="h1")
        worker.run(self.data, TODAY)
        self.digest("a", sha="h1")
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(len(self.fake_calls()), 1)

    def test_digest_without_a_hash_is_always_distilled(self):
        # digests written before the hash existed carry none, and are never skipped
        self.digest("a")
        worker.run(self.data, TODAY)
        self.digest("a")
        self.assertEqual(worker.run(self.data, TODAY), 1)

    def test_session_with_a_noted_card_is_still_distilled(self):
        # /engram:note writes straight to cards/ and never to the distil log, so it must not block distilling
        from engram.store import cards, home
        os.makedirs(home.cards_dir(), exist_ok=True)
        cards.write(home.cards_dir(), cards.new_card(dict(CARD, status="accepted", project="demo",
                                                           source={"sessions": ["a"]})))
        self.digest("a", sha="h1")
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(len(self.inbox()), 1)

    def test_other_sessions_are_still_distilled(self):
        self.digest("a")
        worker.run(self.data, TODAY)
        self.digest("b")
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(len(self.inbox()), 2)


class AutoModeNoticeTest(Base):
    def test_notice_skips_what_the_worker_will_handle(self):
        self.digest("a")
        with mock.patch.object(pipeline, "maybe_start_worker"):
            self.assertIsNone(pipeline.on_session_start(self.data, today=TODAY))
        self.config('mode = "auto"\ndaily_cap = 0\n')  # cap used up: tell the user
        self.assertEqual(pipeline.on_session_start(self.data, today="2026-11-15"),
                         "engram: 1 session ready to distil. Run /engram:review.")

    def test_notice_says_when_the_worker_paused_at_the_usage_limit(self):
        os.environ["FAKE_CLAUDE_USAGE"] = "Current week (all models): 72% used"
        self.digest("a")
        worker.run(self.data, TODAY)             # pauses and records why
        with mock.patch.object(pipeline, "maybe_start_worker"):
            line = pipeline.on_session_start(self.data, today=TODAY)
        self.assertEqual(line, "engram: 1 session ready to distil. Run /engram:review. Background distilling is "
                               "paused (weekly usage is at 72%, limit 70%); raise weekly_limit_percent in "
                               "config.toml to resume.")

    def test_notice_says_when_usage_could_not_be_read(self):
        os.environ["FAKE_CLAUDE_USAGE"] = "garbled"
        self.digest("a")
        worker.run(self.data, TODAY)
        with mock.patch.object(pipeline, "maybe_start_worker"):
            line = pipeline.on_session_start(self.data, today=TODAY)
        self.assertIn("paused (weekly usage could not be read)", line)

    def test_no_pause_text_after_the_limit_changes_or_with_nothing_pending(self):
        os.environ["FAKE_CLAUDE_USAGE"] = "Current week (all models): 72% used"
        self.digest("a")
        worker.run(self.data, TODAY)
        self.config('mode = "auto"\nweekly_limit_percent = 90\n')
        with mock.patch.object(pipeline, "maybe_start_worker"):
            self.assertIsNone(pipeline.on_session_start(self.data, today=TODAY))  # the worker will handle it now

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


class UnchangedSessionAtTheGateTest(Base):
    """A session that was distilled and comes back with nothing new said or done is dropped at the gate."""

    SID = "d9243d7c-1726-4da8-acae-f62e59181d93"

    def setUp(self):
        super().setUp()
        import shutil
        shutil.copytree(os.path.join(FIX, "error_recovery"), os.path.join(self.tmp.name, "proj"))
        self.transcript = os.path.join(self.tmp.name, "proj", self.SID + ".jsonl")

    def start(self):
        with open(os.path.join(self.data, "queue.jsonl"), "a") as f:
            f.write(json.dumps({"session_id": self.SID, "cwd": "/work/m0", "transcript_path": self.transcript}) + "\n")
        with mock.patch("subprocess.Popen"):   # the worker is run by hand below
            pipeline.on_session_start(self.data, today=TODAY)

    def append(self, *records):
        with open(self.transcript, "a", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

    def last_gate_result(self):
        with open(os.path.join(self.data, "gate.log.jsonl")) as f:
            return json.loads(f.readlines()[-1])["result"]

    def test_digest_carries_the_hash_of_the_events(self):
        from engram import distil
        from engram.transcript import parse
        self.start()
        header = distil.digest_header(os.path.join(self.data, "pending", self.SID + ".md"))
        self.assertEqual(header["events_sha"], parse.events_sha(parse.parse_session(self.transcript)))

    def test_open_and_close_without_a_word_is_dropped(self):
        self.start()
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(self.pending(), [])
        self.append({"type": "cost-state", "totalCostUSD": 0.01}, {"type": "tools-used", "tools": ["Bash"]},
                    {"type": "cost-state", "totalCostUSD": 0.01})   # what reopening and closing writes
        self.start()
        self.assertEqual(self.last_gate_result(), "unchanged")
        self.assertEqual(self.pending(), [])
        self.assertEqual(worker.run(self.data, TODAY), 0)
        self.assertEqual(len(self.fake_calls()), 1)
        self.assertEqual(len(self.inbox()), 1)

    def test_resumed_with_new_work_is_distilled_again(self):
        self.start()
        worker.run(self.data, TODAY)
        self.append({"type": "user", "message": {"role": "user", "content": "now also handle the empty case"},
                     "timestamp": "2026-11-20T08:00:00.000Z"},
                    {"type": "assistant", "message": {"content": [{"type": "text", "text": "Done."}]},
                     "timestamp": "2026-11-20T08:00:05.000Z"})
        self.start()
        self.assertEqual(self.last_gate_result(), "pending")
        self.assertEqual(worker.run(self.data, TODAY), 1)
        self.assertEqual(len(self.fake_calls()), 2)


class GoldenRunnerWithFakeTest(Base):
    def test_runner_end_to_end_without_a_model(self):
        os.environ["FAKE_CLAUDE_REPLY"] = '{"cards": []}'
        r = subprocess.run([sys.executable, os.path.join(ROOT, "tests", "golden", "run_golden.py"),
                            "missing_file_cat", "missing_config_dir"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("2/2 passed", r.stdout)


if __name__ == "__main__":
    unittest.main()

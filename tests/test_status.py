import io
import json
import os
import tempfile
import time
import unittest
from unittest import mock

import _path  # noqa: F401
from engram import cli, status, worker
from engram.store import home

TODAY = "2026-11-14"
NOW = time.mktime(time.strptime(TODAY + " 12:00", "%Y-%m-%d %H:%M"))
DAY = time.mktime(time.strptime(TODAY, "%Y-%m-%d"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = os.path.join(self.tmp.name, "eng")
        self.data = os.path.join(self.tmp.name, "data")
        os.makedirs(os.path.join(self.data, "pending"))
        p = mock.patch.dict(os.environ, {"ENGRAM_HOME": self.home})
        p.start()
        self.addCleanup(p.stop)
        os.environ.pop("CLAUDE_PLUGIN_DATA", None)

    def digest(self, sid, project="demo", ext="md", age=0, title=None):
        path = os.path.join(self.data, "pending", f"{sid}.{ext}")
        with open(path, "w") as f:
            f.write(f"# Session digest {sid}\nproject: {project}\n" + (f"title: {title}\n" if title else "")
                    + f"cwd: /work/{project}\nbranch: main\n"
                    f"time: 2026-11-13T09:00 to 2026-11-13T10:00\nsignals: error_recovery (x)\n\nUSER: hi\n")
        os.utime(path, (NOW - age, NOW - age))

    def append(self, name, row):
        with open(os.path.join(self.data, name), "a") as f:
            f.write(json.dumps(row) + "\n")

    def snap(self, session_id=None):
        return status.snapshot(self.data, home.load_config(), TODAY, now=NOW, session_id=session_id)



class StatusTest(Base):
    def rows(self, **kw):
        return [(r["id"], r["state"]) for r in self.snap(**kw)["rows"]]

    def test_empty(self):
        s = self.snap()
        self.assertEqual((s["rows"], s["this_session"], s["alert"]), ([], None, None))
        self.assertEqual(s["header"], "engram · 0 of 5 today")
        self.assertIn("Nothing waiting", status.render_text(s))

    def test_three_states_in_order_newest_first(self):
        self.digest("w-old", age=500)
        self.digest("w-new", age=10)
        self.digest("busy", ext="distilling")
        self.append("distil.log.jsonl", {"session_id": "d1", "cards": 2, "t": NOW - 100})
        self.append("gate.log.jsonl", {"session_id": "d1", "t": NOW - 200, "result": "pending",
                                       "project": "engram", "title": "Wire the queue pane"})
        s = self.snap()
        self.assertEqual([(r["id"], r["state"]) for r in s["rows"]],
                         [("busy", "distilling"), ("w-new", "waiting"), ("w-old", "waiting"), ("d1", "done")])
        d1 = s["rows"][-1]
        self.assertEqual((d1["title"], d1["cards"], d1["when"]), ("Wire the queue pane", 2, "today 11:58"))

    def test_waiting_uses_the_digest_title_and_end_time(self):
        self.digest("abc", title="Recover worker after crash")
        r = self.snap()["rows"][0]
        self.assertEqual((r["title"], r["project"], r["when"]), ("Recover worker after crash", "demo", "yesterday 10:00"))
        self.digest("old")                              # a digest written before titles existed
        self.assertEqual({x["id"]: x["title"] for x in self.snap()["rows"]}["old"], "")

    def test_a_digest_that_moves_while_listed_is_left_out(self):
        self.digest("stays")
        self.digest("moves")
        real = status.distil.digest_header

        def worker_takes_it(path):                  # the worker claims "moves" between the glob and the read
            if os.path.basename(path).startswith("moves"):
                os.remove(path)
            return real(path)

        with mock.patch.object(status.distil, "digest_header", worker_takes_it):
            self.assertEqual(self.rows(), [("stays", "waiting")])

    def test_given_up_sessions_are_still_waiting(self):
        self.digest("stuck")
        worker.save_state(self.data, {"date": TODAY, "count": 2, "failures": {"stuck": 3}})
        self.assertEqual(self.rows(), [("stuck", "waiting")])

    def test_done_is_the_last_week_only_and_redistilled_once(self):
        self.append("distil.log.jsonl", {"session_id": "old", "cards": 1, "t": NOW - 8 * 86400})
        self.append("distil.log.jsonl", {"session_id": "again", "cards": 0, "t": NOW - 3000})
        self.append("distil.log.jsonl", {"session_id": "again", "cards": 1, "t": NOW - 60})   # resumed, distilled again
        rows = self.snap()["rows"]
        self.assertEqual([(r["id"], r["cards"]) for r in rows], [("again", 1)])

    def test_a_done_session_back_in_the_queue_is_waiting_not_done(self):
        self.append("distil.log.jsonl", {"session_id": "back", "cards": 0, "t": NOW - 3000})
        self.digest("back")
        self.assertEqual(self.rows(), [("back", "waiting")])

    def test_dropped_sessions_are_not_listed(self):
        self.append("gate.log.jsonl", {"session_id": "a", "t": NOW - 100, "score": 0, "result": "dropped"})
        self.assertEqual(self.rows(), [])

    def test_skipped_rows_are_listed_and_keep_their_place(self):
        self.digest("a", age=10)
        self.digest("b", age=20)
        self.digest("c", age=30)
        before = [r["id"] for r in self.snap()["rows"]]
        os.replace(os.path.join(self.data, "pending", "b.md"), os.path.join(self.data, "pending", "b.skipped"))
        self.assertEqual(self.rows(), [("a", "waiting"), ("b", "skipped"), ("c", "waiting")])
        self.assertEqual([r["id"] for r in self.snap()["rows"]], before)

    def test_this_session_being_distilled_says_so(self):
        self.digest("cur", ext="distilling")
        self.assertEqual(self.snap(session_id="cur")["this_session"]["state"], "distilling")

    def test_this_session(self):
        self.digest("other")
        s = self.snap(session_id="cur")
        self.assertEqual(s["this_session"], {"id": "cur", "skipped": False, "state": "when it ends"})
        self.digest("cur")                              # resumed: an earlier run of it is waiting
        s = self.snap(session_id="cur")
        self.assertEqual(s["this_session"]["state"], "waiting")
        self.assertEqual([r["id"] for r in s["rows"]], ["other"])   # listed once, at the top only
        from engram import distil
        distil.add_skipped(self.data, "cur")
        self.assertEqual(self.snap(session_id="cur")["this_session"]["state"], "skipped")

    def test_header_and_alert(self):
        os.makedirs(os.path.join(self.home, "inbox"))
        for n in ("a", "b"):
            open(os.path.join(self.home, "inbox", f"{n}.md"), "w").close()
        worker.save_state(self.data, {"date": TODAY, "count": 1, "failures": {},
                                      "paused": {"percent": 72, "limit": 70, "t": NOW}})
        s = self.snap()
        self.assertEqual(s["header"], "engram · 1 of 5 today · 2 cards to review")
        self.assertEqual(s["alert"], "Paused: weekly usage is at 72%, the limit is 70% (weekly_limit_percent).")
        with open(os.path.join(self.home, "config.toml"), "w") as f:
            f.write('mode = "manual"\n')
        s = self.snap()
        self.assertEqual((s["header"], s["alert"]), ("engram · manual · 2 cards to review", None))

    def test_when_reads_like_a_person_would_say_it(self):
        at = lambda d, hm: time.mktime(time.strptime(f"{d} {hm}", "%Y-%m-%d %H:%M"))
        self.assertEqual(status.when(at(TODAY, "09:15"), NOW), "today 09:15")
        self.assertEqual(status.when(at("2026-11-13", "18:02"), NOW), "yesterday 18:02")
        self.assertEqual(status.when(at("2026-11-10", "11:40"), NOW), "Tue 11:40")
        self.assertEqual(status.when(at("2026-11-03", "11:40"), NOW), "Nov 3")

    def test_cli_text_and_json_and_no_writes(self):
        self.digest("abcdef123456", title="Recover worker after crash")
        before = sorted(os.listdir(self.data))
        out = io.StringIO()
        self.assertEqual(cli.main(["--data", self.data, "queue", "--session", "cur"], io.StringIO(), out), 0)
        text = out.getvalue()
        self.assertIn("This session", text)
        self.assertRegex(text, r"Recover worker after crash +waiting")
        out = io.StringIO()
        self.assertEqual(cli.main(["--data", self.data, "queue", "--json", "--session", "cur"], io.StringIO(), out), 0)
        snap = json.loads(out.getvalue())
        self.assertEqual((snap["rows"][0]["id"], snap["this_session"]["id"]), ("abcdef123456", "cur"))
        self.assertEqual(sorted(os.listdir(self.data)), before)   # reading the queue changes nothing


class SkipCliTest(Base):
    def run_cli(self, *argv):
        out = io.StringIO()
        code = cli.main(["--data", self.data, *argv], io.StringIO(), out)
        return code, out.getvalue()

    def run_skip(self, *argv):
        return self.run_cli("skip", *argv)

    def pending_files(self):
        return sorted(os.listdir(os.path.join(self.data, "pending")))

    def states(self):
        return {r["id"]: r["state"] for r in self.snap()["rows"]}

    def test_skip_by_prefix_sets_the_digest_aside_and_unskip_brings_it_back(self):
        self.digest("abcdef123456")
        self.digest("zzzzzz999999")
        self.assertEqual(self.run_skip("abcdef"), (0, "skipped: abcdef123456\n"))
        self.assertEqual(self.pending_files(), ["abcdef123456.skipped", "zzzzzz999999.md"])
        self.assertEqual(distil_ids(self.data), {"abcdef123456"})
        self.assertEqual(self.states(), {"abcdef123456": "skipped", "zzzzzz999999": "waiting"})
        self.assertEqual(self.run_skip("abcdef"), (0, "skipped: abcdef123456\n"))   # again: no change, no error

        self.assertEqual(self.run_cli("unskip", "abcdef"), (0, "waiting: abcdef123456\n"))
        self.assertEqual(self.pending_files(), ["abcdef123456.md", "zzzzzz999999.md"])
        self.assertEqual(distil_ids(self.data), set())
        self.assertEqual(self.states(), {"abcdef123456": "waiting", "zzzzzz999999": "waiting"})

    def test_skip_refuses_what_it_cannot_match_or_that_is_ambiguous(self):
        self.digest("abcdef111111")
        self.digest("abcdef222222")
        for argv, text in ((("abcdef",), "more than one"), (("nomatch",), "no waiting session"),
                           (("abc",), "not a session id"), (("a b; rm -rf x",), "not a session id"),
                           (("../../etc/passwd",), "not a session id")):
            code, out = self.run_skip(*argv)
            self.assertEqual(code, 2, argv)
            self.assertIn(text, out)
        code, out = self.run_cli("unskip", "abcdef")
        self.assertEqual(code, 2)
        self.assertIn("no skipped session", out)
        self.assertEqual(self.pending_files(), ["abcdef111111.md", "abcdef222222.md"])
        self.assertFalse(os.path.exists(os.path.join(self.data, "skipped.jsonl")))

    def test_skip_refuses_a_digest_being_distilled(self):
        self.digest("running1", ext="distilling")
        code, out = self.run_skip("running")
        self.assertEqual(code, 2)
        self.assertIn("being distilled right now", out)
        self.assertEqual(self.pending_files(), ["running1.distilling"])
        self.assertEqual(distil_ids(self.data), set())
        self.assertEqual(self.run_skip("--session", "running1")[0], 2)      # the same through --session

    def test_this_session_needs_no_digest_to_skip_or_unskip(self):
        sid = "e45513c0-3021-40c2-bf79-be772acd026b"
        self.assertEqual(self.run_skip("--session", sid), (0, f"skipped: {sid}\n"))
        self.assertEqual(distil_ids(self.data), {sid})
        self.assertEqual(self.snap(session_id=sid)["this_session"]["state"], "skipped")
        self.assertEqual(self.run_cli("unskip", "--session", sid), (0, f"waiting: {sid}\n"))
        self.assertEqual(distil_ids(self.data), set())
        self.assertEqual(self.snap(session_id=sid)["this_session"]["state"], "when it ends")
        with open(os.path.join(self.data, "skipped.jsonl")) as f:
            self.assertEqual([json.loads(l)["skip"] for l in f], [True, False])

    def test_skip_that_loses_the_race_to_the_worker_records_nothing(self):
        self.digest("abcdef123456")
        real = os.replace

        def worker_claims_first(src, dst):         # the worker renames .md to .distilling just before us
            real(src, src[:-3] + ".distilling")
            raise FileNotFoundError(src)

        with mock.patch.object(cli.os, "replace", worker_claims_first):
            code, out = self.run_skip("abcdef")
        self.assertEqual(code, 2)
        self.assertIn("was just taken by the worker", out)
        self.assertEqual(distil_ids(self.data), set())               # no skip recorded for a session being distilled
        self.assertEqual(self.pending_files(), ["abcdef123456.distilling"])

    def test_skip_of_a_digest_that_vanished_still_records_the_skip(self):
        self.digest("abcdef123456")
        real = os.replace

        def removed_first(src, dst):               # pruned, or distilled and removed, just before us
            os.remove(src)
            raise FileNotFoundError(src)

        with mock.patch.object(cli.os, "replace", removed_first):
            self.assertEqual(self.run_skip("abcdef"), (0, "skipped: abcdef123456\n"))
        self.assertEqual(distil_ids(self.data), {"abcdef123456"})

    def test_unskip_records_before_it_renames(self):
        self.digest("abcdef123456")
        self.run_skip("abcdef")
        seen = []
        real = os.replace

        def check(src, dst):                       # at the moment the .md appears, the id must no longer be skipped
            seen.append(distil_ids(self.data))
            real(src, dst)

        with mock.patch.object(cli.os, "replace", check):
            self.assertEqual(self.run_cli("unskip", "abcdef")[0], 0)
        self.assertEqual(seen, [set()])
        self.assertEqual(self.pending_files(), ["abcdef123456.md"])

    def test_unskip_of_a_digest_that_vanished_is_fine(self):
        self.digest("abcdef123456")
        self.run_skip("abcdef")

        def gone(src, dst):
            raise FileNotFoundError(src)

        with mock.patch.object(cli.os, "replace", gone):
            self.assertEqual(self.run_cli("unskip", "abcdef"), (0, "waiting: abcdef123456\n"))
        self.assertEqual(distil_ids(self.data), set())

    def test_session_flag_does_not_match_prefixes(self):
        self.digest("abcdef123456")
        self.assertEqual(self.run_skip("--session", "abcdef")[0], 0)   # an unseen id: recorded on its own
        self.assertEqual(self.pending_files(), ["abcdef123456.md"])

    def test_old_skip_rows_without_a_flag_still_count(self):
        self.append("skipped.jsonl", {"session_id": "legacy", "t": NOW})
        self.assertEqual(distil_ids(self.data), {"legacy"})


def distil_ids(data):
    from engram import distil
    return distil.skipped_ids(data)


if __name__ == "__main__":
    unittest.main()

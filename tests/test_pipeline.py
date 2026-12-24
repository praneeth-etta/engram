import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import _path  # noqa: F401
from engram import distil, pipeline

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "transcripts")
HOOKS = os.path.join(ROOT, "src", "engram", "hooks")
PASSING = ("d9243d7c-1726-4da8-acae-f62e59181d93", os.path.join(FIX, "error_recovery"))
FAILING = ("9a2303bc-3eae-47d2-9250-3107d302ce5c", os.path.join(FIX, "headless_subagent"))


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.data = os.path.join(self.tmp.name, "data")
        self.home = os.path.join(self.tmp.name, "eng")
        self.projects = os.path.join(self.tmp.name, "projects")
        for _, src in (PASSING, FAILING):
            shutil.copytree(src, os.path.join(self.projects, os.path.basename(src)))
        p = mock.patch.dict(os.environ, {"ENGRAM_HOME": self.home, "CLAUDE_PLUGIN_DATA": self.data})
        p.start()
        self.addCleanup(p.stop)
        # Default mode is auto, which would start a worker that calls claude. Tests use manual unless they
        # put the fake claude on PATH (see test_worker.py).
        os.makedirs(self.home)
        with open(os.path.join(self.home, "config.toml"), "w") as f:
            f.write('mode = "manual"\n')

    def transcript(self, which):
        sid, src = which
        return os.path.join(self.projects, os.path.basename(src), sid + ".jsonl")

    def enqueue(self, which, cwd="/work/m0", sid=None):
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "queue.jsonl"), "a") as f:
            f.write(json.dumps({"session_id": sid or which[0], "transcript_path": self.transcript(which),
                                "cwd": cwd, "reason": "prompt_input_exit"}) + "\n")

    def pending(self):
        d = os.path.join(self.data, "pending")
        return sorted(os.listdir(d)) if os.path.isdir(d) else []

    def log(self):
        with open(os.path.join(self.data, "gate.log.jsonl")) as f:
            return [json.loads(l) for l in f]


class PipelineTest(Base):
    def test_gates_queue_into_pending(self):
        self.enqueue(PASSING)
        self.enqueue(FAILING)
        msg = pipeline.on_session_start(self.data, today="2026-11-14")
        self.assertEqual(self.pending(), [PASSING[0] + ".md"])
        self.assertEqual([r["result"] for r in self.log()], ["pending", "dropped"])
        self.assertFalse(os.path.exists(os.path.join(self.data, "queue.jsonl")))
        self.assertEqual(msg, "engram: 1 session ready to distil. Run /engram:review.")
        self.assertTrue(os.path.isdir(os.path.join(self.home, "cards")))  # init fills in ~/.engram

    def test_notice_once_a_day(self):
        self.enqueue(PASSING)
        self.assertIsNotNone(pipeline.on_session_start(self.data, today="2026-11-14"))
        self.assertIsNone(pipeline.on_session_start(self.data, today="2026-11-14"))
        self.assertIsNotNone(pipeline.on_session_start(self.data, today="2026-11-15"))

    def test_no_notice_when_nothing_waits(self):
        self.enqueue(FAILING)
        self.assertIsNone(pipeline.on_session_start(self.data, today="2026-11-14"))

    def test_ignore_list(self):
        with open(os.path.join(self.home, "config.toml"), "w") as f:
            f.write('mode = "manual"\nignore = ["client-*", "/secret/**"]\n')
        self.enqueue(PASSING, cwd="/home/dev/client-acme")
        self.enqueue(PASSING, cwd="/secret/proj/x", sid="other")
        pipeline.on_session_start(self.data)
        self.assertEqual(self.pending(), [])
        self.assertEqual([r["result"] for r in self.log()], ["ignored", "ignored"])

    def test_a_skipped_session_is_gated_and_set_aside(self):
        os.makedirs(self.data, exist_ok=True)
        distil.add_skipped(self.data, PASSING[0])
        distil.add_skipped(self.data, PASSING[0])      # twice: one row
        self.enqueue(PASSING)
        self.enqueue(PASSING, sid="other")             # the same transcript under another id waits normally
        pipeline.on_session_start(self.data)
        self.assertEqual(self.pending(), [PASSING[0] + ".skipped", "other.md"])
        self.assertEqual({r["session_id"]: r["result"] for r in self.log()},
                         {PASSING[0]: "skipped", "other": "pending"})
        with open(os.path.join(self.data, distil.SKIPPED)) as f:
            rows = [json.loads(l) for l in f]
        self.assertEqual([sorted(r) for r in rows], [["session_id", "skip", "t"]])   # an id, a flag, a time

    def test_a_skipped_session_that_fails_the_gate_leaves_nothing(self):
        distil.add_skipped(self.data, FAILING[0])
        self.enqueue(FAILING)
        pipeline.on_session_start(self.data)
        self.assertEqual(self.pending(), [])
        self.assertEqual(self.log()[0]["result"], "dropped")

    def test_old_skipped_digests_are_pruned_too(self):
        os.makedirs(os.path.join(self.data, "pending"))
        old = os.path.join(self.data, "pending", "old.skipped")
        open(old, "w").close()
        os.utime(old, (time.time() - 91 * 86400,) * 2)
        pipeline.on_session_start(self.data)
        self.assertEqual(self.pending(), [])

    def test_missing_transcript_and_duplicates(self):
        self.enqueue(PASSING)
        self.enqueue(PASSING)  # a resumed session ends twice
        os.makedirs(self.data, exist_ok=True)
        with open(os.path.join(self.data, "queue.jsonl"), "a") as f:
            f.write(json.dumps({"session_id": "gone", "transcript_path": "/nope.jsonl"}) + "\nnot json\n")
        pipeline.on_session_start(self.data)
        self.assertEqual(sorted(r["result"] for r in self.log()), ["missing", "pending"])

    def test_cap_per_start(self):
        for i in range(pipeline.MAX_PER_START + 3):
            self.enqueue(FAILING, sid=f"s{i}")
        pipeline.on_session_start(self.data)
        self.assertEqual(len(self.log()), pipeline.MAX_PER_START)
        with open(os.path.join(self.data, "queue.jsonl")) as f:
            self.assertEqual(len(f.readlines()), 3)

    def test_stale_claim_is_recovered(self):
        self.enqueue(PASSING)
        stale = os.path.join(self.data, "queue.claimed-1-1.jsonl")
        os.rename(os.path.join(self.data, "queue.jsonl"), stale)
        old = time.time() - 2 * pipeline.STALE_CLAIM_SECONDS
        os.utime(stale, (old, old))
        pipeline.on_session_start(self.data)
        self.assertEqual(self.pending(), [PASSING[0] + ".md"])
        self.assertFalse(os.path.exists(stale))

    def test_prune_old_digests(self):
        d = os.path.join(self.data, "pending")
        os.makedirs(d)
        old = os.path.join(d, "old.md")
        open(old, "w").close()
        t = time.time() - (pipeline.PENDING_DAYS + 1) * 86400
        os.utime(old, (t, t))
        pipeline.on_session_start(self.data)
        self.assertFalse(os.path.exists(old))

    def test_digest_is_redacted(self):
        # The digest write path is covered by test_condense; this checks the pipeline uses it.
        src = self.transcript(PASSING)
        with open(src, "a") as f:
            f.write(json.dumps({"type": "user", "message": {"role": "user",
                                "content": "use AWS key AKIAABCDEFGHIJKLMNOP"}}) + "\n")
        self.enqueue(PASSING)
        pipeline.on_session_start(self.data)
        with open(os.path.join(self.data, "pending", PASSING[0] + ".md")) as f:
            text = f.read()
        self.assertNotIn("AKIAABCDEFGHIJKLMNOP", text)


class HookScriptTest(Base):
    def hook(self, name, payload, **env):
        e = dict(os.environ, **env)
        return subprocess.run([sys.executable, os.path.join(HOOKS, name)], input=payload,
                              capture_output=True, text=True, env=e, cwd=self.tmp.name, timeout=30)

    def test_end_then_start(self):
        payload = json.dumps({"session_id": PASSING[0], "transcript_path": self.transcript(PASSING),
                              "cwd": "/work/m0", "hook_event_name": "SessionEnd", "reason": "other"})
        r = self.hook("session_end.py", payload)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        r = self.hook("session_start.py", json.dumps({"session_id": "new", "source": "startup"}))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), {"systemMessage": "engram: 1 session ready to distil. Run /engram:review."})
        self.assertEqual(self.pending(), [PASSING[0] + ".md"])

    def test_guard(self):
        payload = json.dumps({"session_id": "x", "transcript_path": self.transcript(PASSING)})
        for name in ("session_end.py", "session_start.py"):
            r = self.hook(name, payload, ENGRAM_DISTILLING="1")
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.assertFalse(os.path.exists(self.data))

    def test_bad_input_is_silent(self):
        for name in ("session_end.py", "session_start.py"):
            r = self.hook(name, "not json{")
            self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""), name)

    def test_internal_error_is_logged_not_printed(self):
        os.makedirs(self.data)
        with open(os.path.join(self.data, "queue.jsonl"), "w") as f:
            f.write(json.dumps({"session_id": "s", "transcript_path": self.transcript(PASSING)}) + "\n")
        os.chmod(self.data, 0o500)  # cannot create pending/ or claim the queue
        self.addCleanup(os.chmod, self.data, 0o700)
        r = self.hook("session_start.py", "{}")
        self.assertEqual((r.returncode, r.stdout), (0, ""))


if __name__ == "__main__":
    unittest.main()


class TitleTest(Base):
    def write_titled(self, title):
        """The passing fixture, with Claude Code's title for it replaced."""
        src = self.transcript(PASSING)
        with open(src) as f:
            rows = [json.loads(l) for l in f]
        for r in rows:
            if r.get("type") == "ai-title":
                r["aiTitle"] = title
        with open(src, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def test_title_and_project_reach_the_log_and_the_digest(self):
        self.write_titled("wire the queue view")
        self.enqueue(PASSING, cwd="/work/engram/")
        self.enqueue(FAILING, cwd="/work/other")
        pipeline.on_session_start(self.data)
        rows = {r["session_id"]: r for r in self.log()}
        self.assertEqual((rows[PASSING[0]]["project"], rows[PASSING[0]]["title"]), ("engram", "wire the queue view"))
        self.assertEqual(rows[FAILING[0]]["project"], "other")
        self.assertIn("title", rows[FAILING[0]])        # a dropped session is named too
        head = distil.digest_header(os.path.join(self.data, "pending", PASSING[0] + ".md"))
        self.assertEqual(head["title"], "wire the queue view")

    def test_title_is_redacted_in_the_log_and_the_digest(self):
        secret = "ghp_" + "a1B2" * 9
        self.write_titled(f"rotate token {secret}")
        self.enqueue(PASSING)
        pipeline.on_session_start(self.data)
        with open(os.path.join(self.data, "gate.log.jsonl")) as f:
            log = f.read()
        with open(os.path.join(self.data, "pending", PASSING[0] + ".md")) as f:
            digest = f.read()
        for text in (log, digest):
            self.assertNotIn(secret, text)
        self.assertIn("[REDACTED]", self.log()[0]["title"])

    def test_a_secret_that_crosses_the_title_length_is_still_redacted(self):
        # No ai-title, so the first prompt is the title; the key starts before character 80 and ends after it.
        secret = "sk-proj-" + "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdef0123456789"
        prompt = "please wire up the deploy script so that it uses my new key " + secret
        self.assertLess(prompt.index(secret), 80)
        self.assertGreater(len(prompt), 80)
        src = self.transcript(PASSING)
        with open(src) as f:
            rows = [json.loads(l) for l in f if json.loads(l).get("type") != "ai-title"]
        rows.insert(0, {"type": "user", "message": {"role": "user", "content": prompt}})
        with open(src, "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)
        self.enqueue(PASSING)
        pipeline.on_session_start(self.data)
        title = self.log()[0]["title"]
        self.assertIn("[REDACTED]", title)
        self.assertNotIn("sk-proj-ABC", title)
        head = distil.digest_header(os.path.join(self.data, "pending", PASSING[0] + ".md"))
        self.assertNotIn("sk-proj-ABC", head["title"])

    def test_ignored_sessions_are_not_read_for_a_title(self):
        with open(os.path.join(self.home, "config.toml"), "a") as f:
            f.write('ignore = ["secret-proj"]\n')
        self.enqueue(PASSING, cwd="/work/secret-proj")
        pipeline.on_session_start(self.data)
        row = self.log()[0]
        self.assertEqual((row["result"], row["project"]), ("ignored", "secret-proj"))
        self.assertNotIn("title", row)

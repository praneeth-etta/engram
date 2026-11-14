import io
import json
import os
import tempfile
import unittest
from unittest import mock

import _path  # noqa: F401
from engram import cli
from engram.store import cards

CARD = {"kind": "gotcha", "title": "Missing config dir", "in_short": "cat fails before mkdir.",
        "pattern": "Create parent directories before writing config.", "tags": ["shell"]}


class ReviewCliTest(unittest.TestCase):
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
        self.digest("s1", "m0")

    def digest(self, sid, project):
        with open(os.path.join(self.data, "pending", f"{sid}.md"), "w") as f:
            f.write(f"# Session digest {sid}\nproject: {project}\ncwd: /work/{project}\nbranch: -\n"
                    f"time: a to b\nsignals: error_recovery (x)\n\nUSER: hi\n")

    def cli(self, *argv, stdin=""):
        out = io.StringIO()
        code = cli.main(["--data", self.data, *argv], io.StringIO(stdin), out)
        return code, out.getvalue()

    def inbox_names(self):
        d = os.path.join(self.home, "inbox")
        return sorted(n[:-3] for n in os.listdir(d)) if os.path.isdir(d) else []

    def log(self, name):
        with open(os.path.join(self.data, name)) as f:
            return [json.loads(l) for l in f]

    def test_pending_lists_digest(self):
        code, out = self.cli("pending")
        self.assertEqual(code, 0)
        self.assertIn("s1  project=m0  time=a to b", out)
        self.assertIn("signals: error_recovery (x)", out)

    def test_add_accept_flow(self):
        code, out = self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [CARD]}))
        self.assertEqual(code, 0, out)
        self.assertEqual(self.cli("pending")[1], "no pending sessions\n")  # digest consumed
        [name] = self.inbox_names()
        cand = cards.parse(open(os.path.join(self.home, "inbox", name + ".md")).read())
        self.assertEqual((cand["status"], cand["project"], cand["source"]["sessions"]), ("candidate", "m0", ["s1"]))
        self.assertIn("Missing config dir", self.cli("inbox")[1])
        code, out = self.cli("accept", name)
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("accepted: "))
        card = cards.parse(open(out.split(": ", 1)[1].strip()).read())
        self.assertEqual(card["status"], "accepted")
        self.assertEqual(self.inbox_names(), [])
        self.assertIn("Missing config dir", open(os.path.join(self.home, "index.md")).read())
        self.assertEqual(self.log("distil.log.jsonl")[0]["cards"], 1)
        self.assertEqual(self.log("review.log.jsonl")[0]["action"], "accepted")

    def test_zero_cards_consumes_digest(self):
        code, out = self.cli("add-candidates", "s1", stdin='{"cards": []}')
        self.assertEqual((code, out.strip()), (0, "no cards for this session"))
        self.assertEqual(self.cli("pending")[1], "no pending sessions\n")

    def test_bad_candidate_keeps_digest(self):
        code, out = self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [CARD, {"kind": "essay"}]}))
        self.assertEqual(code, 2)
        self.assertIn("digest is kept", out)
        self.assertEqual(self.inbox_names(), [])
        self.assertIn("s1", self.cli("pending")[1])

    def test_cap_three(self):
        many = [dict(CARD, title=f"Card {i}") for i in range(5)]
        code, out = self.cli("add-candidates", "s1", stdin=json.dumps({"cards": many}))
        self.assertIn("kept the first 3 of 5", out)
        self.assertEqual(len(self.inbox_names()), 3)

    def test_extends_updates_existing_card(self):
        self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [dict(CARD, source={"files": ["a.sh"]})]}))
        _, out = self.cli("accept", self.inbox_names()[0])
        path = out.split(": ", 1)[1].strip()
        old = cards.parse(open(path).read())
        self.digest("s2", "m0")
        _, ctx = self.cli("context", "m0")
        self.assertIn(f"- {old['id']} | gotcha | Missing config dir |", ctx)
        upd = dict(CARD, title="Missing config dir (and permissions)", extends=old["id"],
                   source={"files": ["b.sh"]}, tags=["permissions"])
        self.cli("add-candidates", "s2", stdin=json.dumps({"cards": [upd]}))
        self.assertIn(f"extends={old['id']}", self.cli("inbox")[1])
        code, out = self.cli("accept", self.inbox_names()[0])
        self.assertEqual(code, 0, out)
        self.assertEqual(out.strip(), f"updated: {path}")
        new = cards.parse(open(path).read())
        self.assertEqual(new["title"], "Missing config dir (and permissions)")
        self.assertEqual(new["created"], old["created"])
        self.assertEqual(new["source"]["sessions"], ["s1", "s2"])
        self.assertEqual(new["source"]["files"], ["a.sh", "b.sh"])
        self.assertEqual(new["tags"], ["shell", "permissions"])
        self.assertNotIn("extends", new)
        self.assertEqual(len(os.listdir(os.path.join(self.home, "cards"))), 1)

    def test_unknown_extends_is_dropped(self):
        self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [dict(CARD, extends="no-such-card")]}))
        self.assertNotIn("extends", self.cli("inbox")[1])

    def test_accept_with_edits(self):
        self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [CARD]}))
        code, out = self.cli("accept", self.inbox_names()[0], "--edited", stdin='{"title": "Better title"}')
        self.assertEqual(code, 0, out)
        self.assertEqual(cards.parse(open(out.split(": ", 1)[1].strip()).read())["title"], "Better title")
        self.assertTrue(self.log("review.log.jsonl")[0]["edited"])

    def test_discard(self):
        self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [CARD]}))
        code, _ = self.cli("discard", self.inbox_names()[0])
        self.assertEqual((code, self.inbox_names()), (0, []))
        self.assertEqual(self.log("review.log.jsonl")[0]["action"], "discarded")

    def test_candidate_and_update_writes_redact(self):
        secret = "ghp_" + "z" * 36
        self.cli("add-candidates", "s1", stdin=json.dumps({"cards": [dict(CARD, instance=f"token {secret}")]}))
        name = self.inbox_names()[0]
        self.assertNotIn(secret, open(os.path.join(self.home, "inbox", name + ".md")).read())
        _, out = self.cli("accept", name, "--edited", stdin=json.dumps({"why": f"used {secret}"}))
        self.assertNotIn(secret, open(out.split(": ", 1)[1].strip()).read())

    def test_names_cannot_escape_inbox(self):
        for bad in ("../cards/x", "/etc/passwd", ".hidden"):
            self.assertEqual(self.cli("discard", bad)[0], 2)
        self.assertEqual(self.cli("add-candidates", "../x", stdin='{"cards": []}')[0], 2)

    def test_config(self):
        code, out = self.cli("config")
        self.assertEqual((code, json.loads(out)["model"]), (0, "sonnet"))

    def test_missing_data_dir(self):
        with self.assertRaises(SystemExit):
            cli.main(["pending"], io.StringIO(), io.StringIO())
        with self.assertRaises(SystemExit):  # unsubstituted placeholder from a skill
            cli.main(["--data", "${CLAUDE_PLUGIN_DATA}", "pending"], io.StringIO(), io.StringIO())


if __name__ == "__main__":
    unittest.main()

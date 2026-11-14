import os
import tempfile
import unittest

import _path  # noqa: F401
from engram.transcript import condense, gate, parse
from engram.transcript.parse import Event

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "transcripts")
NOTE = os.path.join(FIX, "skill_note_find", "0953ac6d-0513-4e99-a6ae-da6ad16ec9e0.jsonl")
HEADLESS = os.path.join(FIX, "headless_subagent", "9a2303bc-3eae-47d2-9250-3107d302ce5c.jsonl")


def digest_of(path):
    ev = parse.parse_session(path)
    return condense.condense("sid", ev, parse.meta(path), gate.signals(ev))


class CondenseTest(unittest.TestCase):
    def test_meta(self):
        m = parse.meta(NOTE)
        self.assertEqual((m["cwd"], m["version"]), ("/work/m0", "2.1.325"))
        self.assertLess(m["started"], m["ended"])

    def test_tomllib_digest(self):
        d = digest_of(NOTE)
        self.assertIn("project: m0\n", d)
        self.assertIn("signals: error_recovery (", d)
        self.assertIn("USER: Write read_cfg.py", d)
        self.assertIn("RESULT (ERROR): Exit code 1\nTraceback", d)
        self.assertIn("TypeError: File must be opened in binary mode", d)  # errors keep more text
        self.assertIn("USER RAN: /engram:note the tomllib file mode issue", d)
        self.assertNotIn("cli.py", d)                      # engram's own calls left out
        self.assertNotIn("Base directory for this skill", d)

    def test_subagent_events_are_labelled(self):
        d = digest_of(HEADLESS)
        self.assertIn("[subagent a745f769271c76cd5] TOOL Read: /plugins/engram/spike/fixtures/synthetic_digest.md", d)

    def test_truncation_and_size_cap(self):
        ev = [Event("prompt", text="first prompt")]
        ev += [Event("text", text=f"step {i} " + "x" * 3000) for i in range(100)]
        ev += [Event("prompt", text="last prompt")]
        d = condense.condense("s", ev, {}, {})
        self.assertLess(len(d), condense.MAX_CHARS + 2000)
        self.assertIn("chars cut]", d)
        self.assertIn("USER: first prompt", d)
        self.assertIn("USER: last prompt", d)
        self.assertRegex(d, r"\[… \d+ events omitted")

    def test_write_digest_redacts(self):
        ev = [Event("prompt", text="deploy with DATABASE_URL=postgres://app:hunter2pw@db:5432/x"),
              Event("tool_call", name="Bash", id="t", input={"command": "export GITHUB_TOKEN=ghp_" + "a" * 36})]
        with tempfile.TemporaryDirectory() as d:
            p = condense.write_digest(os.path.join(d, "pending"), "s1", condense.condense("s1", ev, {}, {}))
            text = open(p).read()
        self.assertNotIn("hunter2pw", text)
        self.assertNotIn("ghp_aaaa", text)
        self.assertTrue(p.endswith("pending/s1.md"))


if __name__ == "__main__":
    unittest.main()

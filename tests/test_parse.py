"""Expected values were read by eye from the scrubbed fixtures (see fixtures/transcripts/README.md)."""
import collections
import json
import os
import tempfile
import unittest

import _path  # noqa: F401
from engram.transcript import parse

FIX = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "transcripts")
ERR = os.path.join(FIX, "error_recovery", "d9243d7c-1726-4da8-acae-f62e59181d93.jsonl")
NOTE = os.path.join(FIX, "skill_note_find", "0953ac6d-0513-4e99-a6ae-da6ad16ec9e0.jsonl")
HEADLESS = os.path.join(FIX, "headless_subagent", "9a2303bc-3eae-47d2-9250-3107d302ce5c.jsonl")


def kinds(events):
    return collections.Counter(e.kind for e in events)


class ParseTest(unittest.TestCase):
    def test_error_recovery(self):
        ev = parse.parse_file(ERR)
        self.assertEqual(kinds(ev), {"prompt": 2, "tool_call": 2, "tool_result": 2, "text": 2})
        results = [e for e in ev if e.kind == "tool_result"]
        self.assertEqual([r.is_error for r in results], [True, False])  # blob copy not double-counted
        self.assertIn("No such file or directory", results[0].text)
        call = next(e for e in ev if e.kind == "tool_call")
        self.assertEqual((call.name, call.input["command"]), ("Bash", "cat does-not-exist.txt"))
        self.assertEqual(results[0].id, call.id)

    def test_commands_and_injected_skill_text(self):
        ev = parse.parse_file(NOTE)
        self.assertEqual(kinds(ev), {"prompt": 2, "command": 3, "tool_call": 6, "tool_result": 6, "text": 6})
        self.assertEqual([(e.name, e.text) for e in ev if e.kind == "command"],
                         [("/engram:note", "the tomllib file mode issue"), ("/engram:find", "tomlib"),
                          ("/engram:find", "tomlib")])
        prompts = [e.text for e in ev if e.kind == "prompt"]
        self.assertTrue(prompts[0].startswith("Write read_cfg.py"))  # leading whitespace stripped
        self.assertEqual(prompts[1], "save the above note")
        self.assertFalse(any("Base directory for this skill" in e.text for e in ev if e.kind in ("prompt", "text")))
        self.assertEqual(sum(e.is_error for e in ev), 1)

    def test_session_with_subagent(self):
        ev = parse.parse_session(HEADLESS)
        main = [e for e in ev if e.agent is None]
        sub = [e for e in ev if e.agent is not None]
        self.assertEqual(kinds(main), {"command": 1, "tool_call": 1, "tool_result": 1, "text": 1})
        self.assertEqual(kinds(sub), {"prompt": 1, "tool_call": 1, "tool_result": 1, "text": 1})
        self.assertEqual({e.agent for e in sub}, {"a745f769271c76cd5"})
        self.assertEqual(next(e for e in sub if e.kind == "tool_call").name, "Read")

    def test_tolerates_partial_and_odd_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "s.jsonl")
            with open(p, "w") as f:
                f.write(json.dumps({"type": "user", "message": {"role": "user", "content": "hello"}}) + "\n")
                f.write("not json\n")
                f.write(json.dumps({"type": "assistant", "message": {"content": [{"type": "mystery"}]}}) + "\n")
                f.write(json.dumps({"type": "user"}) + "\n")
                f.write('{"type": "assistant", "mess')  # being written
            self.assertEqual([(e.kind, e.text) for e in parse.parse_file(p)], [("prompt", "hello")])
            self.assertEqual(parse.parse_file(os.path.join(d, "missing.jsonl")), [])


class EventsShaTest(unittest.TestCase):
    """The fingerprint must ignore what Claude Code appends when a session is opened and closed.

    Observed on 2.1.329: reopening a session and closing it without typing appends only bookkeeping records
    (cost-state, tools-used, ...); resuming with a prompt appends the new conversation records too.
    """

    BOOKKEEPING = [
        {"type": "system", "subtype": "turn_duration", "durationMs": 1000, "timestamp": "2026-11-20T07:20:00.128Z"},
        {"type": "last-prompt", "lastPrompt": "hi"},
        {"type": "ai-title", "aiTitle": "A title"},
        {"type": "mode", "mode": "normal"},
        {"type": "permission-mode", "permissionMode": "auto"},
        {"type": "session-owner", "accountUuid": "x"},
        {"type": "atis-latch", "atis": ""},
        {"type": "cost-state", "totalCostUSD": 0.01, "totalDuration": 350270},
        {"type": "tools-used", "tools": ["PowerShell"]},
        {"type": "cost-state", "totalCostUSD": 0.01, "totalDuration": 356683},
        {"type": "api-request-blob"},
    ]

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "s.jsonl")
        with open(ERR, "rb") as src, open(self.path, "wb") as dst:
            dst.write(src.read())

    def sha(self):
        return parse.events_sha(parse.parse_session(self.path))

    def append(self, *records):
        with open(self.path, "a", encoding="utf-8") as f:
            for r in records:
                f.write(json.dumps(r) + "\n")

    def test_same_session_same_value(self):
        self.assertEqual(self.sha(), self.sha())
        self.assertRegex(self.sha(), r"^[0-9a-f]{64}$")

    def test_open_and_close_without_a_word_does_not_change_it(self):
        before = self.sha()
        size = os.path.getsize(self.path)
        self.append(*self.BOOKKEEPING)
        self.assertGreater(os.path.getsize(self.path), size)   # the file did change
        self.assertEqual(self.sha(), before)                   # the fingerprint did not

    def test_new_prompt_changes_it(self):
        before = self.sha()
        self.append({"type": "user", "message": {"role": "user", "content": "one more thing"},
                     "timestamp": "2026-11-20T08:00:00.000Z"})
        self.assertNotEqual(self.sha(), before)

    def test_new_assistant_text_changes_it(self):
        before = self.sha()
        self.append({"type": "assistant", "message": {"content": [{"type": "text", "text": "done"}]},
                     "timestamp": "2026-11-20T08:00:00.000Z"})
        self.assertNotEqual(self.sha(), before)

    def test_timestamps_do_not_matter(self):
        events = parse.parse_session(self.path)
        before = parse.events_sha(events)
        for e in events:
            e.ts = "2030-01-01T00:00:00Z"
        self.assertEqual(parse.events_sha(events), before)

    def test_a_different_tool_result_changes_it(self):
        events = parse.parse_session(self.path)
        before = parse.events_sha(events)
        next(e for e in events if e.kind == "tool_result").text += " (changed)"
        self.assertNotEqual(parse.events_sha(events), before)


if __name__ == "__main__":
    unittest.main()


class TitleTest(unittest.TestCase):
    def test_title_is_the_last_ai_title(self):
        self.assertEqual(parse.title(ERR, parse.parse_file(ERR)), "scrubbed title")

    def test_no_ai_title_falls_back_to_the_first_prompt(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "s.jsonl")
            with open(p, "w") as f:
                for text in ("fix the  flaky\nlogin test", "then the docs"):
                    f.write(json.dumps({"type": "user", "message": {"role": "user", "content": text}}) + "\n")
            self.assertEqual(parse.title(p, parse.parse_file(p)), "fix the flaky login test")

    def test_title_is_one_short_line_and_the_newest_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "s.jsonl")
            with open(p, "w") as f:
                f.write(json.dumps({"type": "ai-title", "aiTitle": "old name"}) + "\n")
                f.write(json.dumps({"type": "ai-title", "aiTitle": "new\n name " + "x" * 100}) + "\n")
            t = parse.title(p)
            self.assertTrue(t.startswith("new name x"))
            self.assertEqual(len(t), parse.TITLE_MAX)
            self.assertTrue(t.endswith("…"))

    def test_nothing_to_name_it_by(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = os.path.join(tmp, "s.jsonl")
            open(p, "w").close()
            self.assertEqual(parse.title(p), "")

import datetime as dt
import os
import tempfile
import unittest

import _path  # noqa: F401
from engram.store import cards, index


def card(title, kind, project, day, **kw):
    return cards.new_card(dict(title=title, kind=kind, project=project, in_short="s", pattern="p", **kw),
                          today=dt.date.fromisoformat(day))


class IndexTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.cards = os.path.join(self.tmp.name, "cards")
        cards.write(self.cards, card("Broker SSO", "flow", "portal", "2026-09-17"))
        cards.write(self.cards, card("Loopback bind", "gotcha", "api", "2026-10-01"))
        cards.write(self.cards, card("Old idea", "technique", "api", "2026-01-01", status="archived"))
        with open(os.path.join(self.cards, "broken.md"), "w") as f:
            f.write("no frontmatter")

    def test_groups_and_order(self):
        text = index.build(self.cards)
        self.assertIn("2 cards, 1 archived.", text)
        self.assertNotIn("Old idea", text)
        proj = text.split("## By kind")[0]
        self.assertLess(proj.index("### api"), proj.index("### portal"))
        self.assertIn("- [[2026-10-01-loopback-bind|Loopback bind]] · gotcha · 2026-10-01", proj)
        kind = text.split("## By kind")[1]
        self.assertLess(kind.index("### flow"), kind.index("### gotcha"))  # kind order, not alphabetical
        self.assertIn("## Could not read\n\n- broken.md", text)

    def test_link_escapes_alias_chars(self):
        self.assertEqual(index._link({"id": "x", "title": "a|b]]"}), "[[x|a-b))]]")

    def test_write_redacts(self):
        # A hand-edited card can carry a secret in its title; the index must not copy it out.
        with open(os.path.join(self.cards, "hand.md"), "w") as f:
            f.write('---\nid: hand\nkind: gotcha\ntitle: "rotate ghp_' + "a" * 36 + '"\nproject: p\nupdated: 2026-11-01\n---\n')
        path = index.write(self.tmp.name)
        text = open(path).read()
        self.assertNotIn("ghp_aaaa", text)
        self.assertIn("[REDACTED]", text)
        self.assertFalse(os.path.exists(path + ".tmp"))

    def test_empty_treasury(self):
        self.assertIn("0 cards.", index.build(os.path.join(self.tmp.name, "nope")))


if __name__ == "__main__":
    unittest.main()

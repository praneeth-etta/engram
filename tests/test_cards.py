import datetime as dt
import os
import tempfile
import unittest

import _path  # noqa: F401
from engram.store import cards

DAY = dt.date(2026, 9, 17)


def sample(**over):
    f = {
        "kind": "flow", "title": "SSO through an identity broker (Cognito + Entra ID)",
        "project": "demo-portal", "tags": ["auth", "sso"],
        "source": {"sessions": ["s1"], "commit": "4f2a9c1", "files": ["infra/cognito.tf"]},
        "related": ["[[2026-08-02-oidc-vs-saml]]"],
        "in_short": "App speaks OIDC to Cognito; Cognito speaks SAML to Entra.",
        "pattern": "```mermaid\nsequenceDiagram\n  App->>Cognito: authorize\n```",
        "instance": "Pool created in infra/cognito.tf.\n\n- step one\n- step two",
        "why": "One protocol for the app.",
    }
    f.update(over)
    return cards.new_card(f, today=DAY)


class CardTest(unittest.TestCase):
    def test_defaults_and_id(self):
        c = sample()
        self.assertEqual(c["id"], "2026-09-17-sso-through-an-identity-broker-cognito-entra-id")
        self.assertEqual((c["status"], c["created"], c["updated"]), ("accepted", "2026-09-17", "2026-09-17"))

    def test_round_trip(self):
        c = sample(title='Quotes "and": colons')
        back = cards.parse(cards.render(c))
        for k in ("id", "kind", "title", "status", "project", "created", "tags", "source", "related",
                  "in_short", "pattern", "instance", "why"):
            self.assertEqual(back[k], c[k], k)
        self.assertNotIn("easy_to_miss", back)  # empty sections are omitted

    def test_rendered_shape(self):
        text = cards.render(sample())
        self.assertTrue(text.startswith("---\nid: 2026-09-17-sso"))
        self.assertIn('\nkind: flow\n', text)
        self.assertIn('\nsource:\n  sessions: ["s1"]\n  commit: "4f2a9c1"\n', text)
        self.assertIn("\n## How it went here\n", text)

    def test_validation(self):
        with self.assertRaises(cards.CardError):
            sample(kind="essay")
        with self.assertRaises(cards.CardError):
            sample(pattern="  ")

    def test_slugify(self):
        self.assertEqual(cards.slugify("N+1 query → one JOIN; 40x faster!"), "n-1-query-one-join-40x-faster")
        self.assertEqual(cards.slugify("???"), "card")

    def test_write_redacts_and_never_overwrites(self):
        with tempfile.TemporaryDirectory() as d:
            c = sample(instance="Set DB_PASSWORD=hunter2secret in the task def.")
            p1 = cards.write(d, c)
            p2 = cards.write(d, c)
            self.assertNotEqual(p1, p2)
            self.assertTrue(p2.endswith("-2.md"))
            text = open(p1, encoding="utf-8").read()
            self.assertNotIn("hunter2secret", text)
            self.assertIn("DB_PASSWORD=[REDACTED]", text)
            self.assertEqual(sorted(os.listdir(d)), sorted(os.path.basename(p) for p in (p1, p2)))


if __name__ == "__main__":
    unittest.main()

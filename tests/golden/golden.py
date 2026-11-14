"""Golden set for the distil prompt: case loading and checking. Pure; no model calls here."""
import json
import os

CASES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "cases")


def load_cases():
    out = []
    for name in sorted(os.listdir(CASES)):
        d = os.path.join(CASES, name)
        ctx = os.path.join(d, "context.txt")
        with open(os.path.join(d, "expect.json"), encoding="utf-8") as f:
            expect = json.load(f)
        out.append({"name": name, "digest": os.path.join(d, "digest.md"), "expect": expect,
                    "context": open(ctx, encoding="utf-8").read().strip() if os.path.isfile(ctx) else ""})
    return out


def check(expect, reply):
    """Problems with a distiller reply (the raw text) against a case's expectations. Empty means pass."""
    try:
        cards = json.loads(reply)["cards"]
        assert isinstance(cards, list)
    except (ValueError, KeyError, TypeError, AssertionError):
        return ["reply is not a JSON object with a cards list"]
    problems = []
    if not expect["min"] <= len(cards) <= expect["max"]:
        problems.append(f"{len(cards)} cards, expected {expect['min']}..{expect['max']}")
    for c in cards:
        if not isinstance(c, dict):
            problems.append("card is not an object")
            continue
        if expect.get("kinds") and c.get("kind") not in expect["kinds"]:
            problems.append(f"kind {c.get('kind')!r} not in {expect['kinds']}")
        if expect.get("terms_any"):
            text = " ".join(str(c.get(k, "")) for k in ("title", "in_short", "pattern")).lower()
            if not any(t.lower() in text for t in expect["terms_any"]):
                problems.append(f"none of {expect['terms_any']} in title/in_short/pattern")
        if expect.get("extends_required") and c.get("extends") != expect["extends_required"]:
            problems.append(f"card does not extend {expect['extends_required']} (would duplicate)")
    return problems

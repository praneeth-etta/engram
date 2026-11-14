"""engram command line, called by the plugin's skills.

Text that comes from a session or a user (card JSON, search queries) is read from
stdin, never from the shell command line.

  cli.py init
  cli.py write-card            < card.json      prints the written path
  cli.py index
  cli.py find [--kind K] [--project P] [--limit N]   < query
"""
import argparse
import json
import os
import re
import sys

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engram.store import cards, home, index  # noqa: E402


def cmd_init(args, stdin, out):
    created = home.init()
    index.write(home.root())
    print(f"treasury: {home.root()}", file=out)
    for p in created:
        print(f"created: {p}", file=out)
    return 0


def cmd_write_card(args, stdin, out):
    try:
        fields = json.loads(stdin.read())
        if not isinstance(fields, dict):
            raise ValueError("expected a JSON object")
        fields.setdefault("project", os.path.basename(os.getcwd()))
        card = cards.new_card(fields)
    except (ValueError, cards.CardError) as e:
        print(f"error: {e}", file=out)
        return 2
    home.init()
    path = cards.write(home.cards_dir(), card)
    index.write(home.root())
    print(path, file=out)
    return 0


def cmd_index(args, stdin, out):
    print(index.write(home.root()), file=out)
    return 0


def _haystacks(card):
    title = str(card.get("title", "")).lower()
    tags = " ".join(map(str, card.get("tags") or [])).lower()
    body = "\n".join(str(card.get(k, "")) for k, _ in cards.SECTIONS).lower()
    return title, tags, body


def search(loaded, terms, kind=None, project=None):
    """Cards containing every term, best first: title hits 3, tag hits 2, body hits 1."""
    hits = []
    for path, card in loaded:
        if card.get("status") == "archived":
            continue
        if kind and card.get("kind") != kind or project and card.get("project") != project:
            continue
        title, tags, body = _haystacks(card)
        everything = " ".join((title, tags, body, str(card.get("project", "")).lower()))
        if not all(t in everything for t in terms):
            continue
        score = sum(3 * title.count(t) + 2 * tags.count(t) + body.count(t) for t in terms)
        hits.append((score, str(card.get("updated", "")), path, card))
    hits.sort(key=lambda h: (h[0], h[1]), reverse=True)
    return hits


def _snippet(card, terms, width=160):
    for k, _ in cards.SECTIONS:
        for line in str(card.get(k, "")).splitlines():
            if any(t in line.lower() for t in terms):
                line = line.strip()
                return line if len(line) <= width else line[: width - 1] + "…"
    return str(card.get("in_short", "")).strip().splitlines()[0][:width] if card.get("in_short") else ""


def cmd_find(args, stdin, out):
    terms = [t for t in re.split(r"\s+", stdin.read().lower()) if t]
    loaded, _ = cards.load_all(home.cards_dir())
    hits = search(loaded, terms, args.kind, args.project)
    if not hits:
        print(f"no cards match ({len(loaded)} searched)", file=out)
        return 0
    for _, _, path, card in hits[: args.limit]:
        print(f"{card.get('title')}  [{card.get('kind')} · {card.get('project')} · {card.get('updated')}]", file=out)
        print(f"  {path}", file=out)
        snip = _snippet(card, terms)
        if snip:
            print(f"  {snip}", file=out)
    if len(hits) > args.limit:
        print(f"({len(hits) - args.limit} more)", file=out)
    return 0


def main(argv=None, stdin=None, out=None):
    stdin, out = stdin or sys.stdin, out or sys.stdout
    p = argparse.ArgumentParser(prog="engram")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("write-card")
    sub.add_parser("index")
    f = sub.add_parser("find")
    f.add_argument("--kind", choices=cards.KINDS)
    f.add_argument("--project")
    f.add_argument("--limit", type=int, default=10)
    args = p.parse_args(argv)
    return {"init": cmd_init, "write-card": cmd_write_card, "index": cmd_index, "find": cmd_find}[args.cmd](args, stdin, out)


if __name__ == "__main__":
    sys.exit(main())

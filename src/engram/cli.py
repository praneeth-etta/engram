"""engram command line, called by the plugin's skills.

Text that comes from a session or a user (card JSON, search queries) is read from
stdin, never from the shell command line.

  cli.py init
  cli.py write-card            < card.json      prints the written path
  cli.py index
  cli.py find [--kind K] [--project P] [--limit N]   < query

Review commands take the working-state directory with --data (the plugin data dir):
  cli.py --data D pending                       pending digests
  cli.py context <project>                      existing cards of a project, for the distiller
  cli.py --data D add-candidates <session_id>   < {"cards": [...]}   inbox candidates; removes the digest
  cli.py inbox                                  candidates awaiting review
  cli.py --data D accept <name> [--edited]      [< edited card JSON]  move a candidate into the treasury
  cli.py --data D discard <name>
"""
import argparse
import glob
import json
import os
import re
import sys
import time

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


MAX_CARDS = 3


def _data_dir(args):
    d = args.data or os.environ.get("CLAUDE_PLUGIN_DATA")
    if not d or "${" in d:
        raise SystemExit("error: no data directory; pass --data")
    return d


def _log(args, name, row):
    d = _data_dir(args)
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, name), "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(row, t=time.time())) + "\n")


def _digest_header(path):
    head = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                break
            k, sep, v = line.partition(": ")
            if sep:
                head[k.strip()] = v.strip()
    return head


def cmd_config(args, stdin, out):
    print(json.dumps(home.load_config()), file=out)
    return 0


def cmd_pending(args, stdin, out):
    paths = sorted(glob.glob(os.path.join(_data_dir(args), "pending", "*.md")), key=os.path.getmtime)
    if not paths:
        print("no pending sessions", file=out)
    for p in paths:
        h = _digest_header(p)
        sid = os.path.basename(p)[:-3]
        print(f"{sid}  project={h.get('project', '?')}  time={h.get('time', '?')}", file=out)
        print(f"  {p}", file=out)
        print(f"  signals: {h.get('signals', '')}", file=out)
    return 0


def cmd_context(args, stdin, out):
    loaded, _ = cards.load_all(home.cards_dir())
    mine = [c for _, c in loaded if c.get("project") == args.project and c.get("status") != "archived"]
    if not mine:
        print(f"no existing cards for project {args.project}", file=out)
    for c in mine:
        short = " ".join(str(c.get("in_short", "")).split())[:240]
        print(f"- {c.get('id')} | {c.get('kind')} | {c.get('title')} | {short}", file=out)
    return 0


def cmd_add_candidates(args, stdin, out):
    sid = args.session_id
    if not re.fullmatch(r"[\w-]+", sid):
        print("error: bad session id", file=out)
        return 2
    digest = os.path.join(_data_dir(args), "pending", f"{sid}.md")
    project = _digest_header(digest).get("project") if os.path.isfile(digest) else None
    existing = {c.get("id") for _, c in cards.load_all(home.cards_dir())[0]}
    try:
        data = json.loads(stdin.read())
        items = data.get("cards") if isinstance(data, dict) else None
        if not isinstance(items, list):
            raise ValueError('expected {"cards": [...]}')
        built = []
        for item in items[:MAX_CARDS]:
            if not isinstance(item, dict):
                raise ValueError("each card must be an object")
            f = dict(item, status="candidate")
            f.setdefault("project", project or "unknown")
            src = dict(f.get("source") or {})
            src["sessions"] = list(dict.fromkeys(list(src.get("sessions") or []) + [sid]))
            f["source"] = src
            if f.get("extends") not in existing:
                f.pop("extends", None)
            built.append(cards.new_card(f))
    except (ValueError, cards.CardError) as e:
        print(f"error: {e} (nothing written; the digest is kept)", file=out)
        return 2
    os.makedirs(home.inbox_dir(), exist_ok=True)
    for c in built:
        print(cards.write(home.inbox_dir(), c), file=out)
    if not built:
        print("no cards for this session", file=out)
    if len(items) > MAX_CARDS:
        print(f"note: kept the first {MAX_CARDS} of {len(items)} cards", file=out)
    if os.path.isfile(digest):
        os.remove(digest)
    _log(args, "distil.log.jsonl", {"session_id": sid, "cards": len(built)})
    return 0


def _inbox_path(name):
    name = name[:-3] if name.endswith(".md") else name
    if not re.fullmatch(r"[\w.-]+", name) or name.startswith("."):
        raise ValueError("bad candidate name")
    path = os.path.join(home.inbox_dir(), name + ".md")
    if not os.path.isfile(path):
        raise ValueError(f"no candidate {name}")
    return path


def cmd_inbox(args, stdin, out):
    loaded, bad = cards.load_all(home.inbox_dir())
    if not loaded:
        print("inbox is empty", file=out)
    for path, c in loaded:
        ext = f"  extends={c['extends']}" if c.get("extends") else ""
        print(f"{os.path.basename(path)[:-3]}  [{c.get('kind')} · {c.get('project')}]  {c.get('title')}{ext}", file=out)
    for p in bad:
        print(f"unreadable: {p}", file=out)
    return 0


def cmd_accept(args, stdin, out):
    try:
        path = _inbox_path(args.name)
        with open(path, encoding="utf-8") as f:
            cand = cards.parse(f.read())
        if args.edited:
            edits = json.loads(stdin.read())
            if not isinstance(edits, dict):
                raise ValueError("edited card must be a JSON object")
            cand.update(edits)
        target = cand.get("extends")
        by_id = {c.get("id"): p for p, c in cards.load_all(home.cards_dir())[0]}
        if target and target in by_id:
            with open(by_id[target], encoding="utf-8") as f:
                old = cards.parse(f.read())
            new = cards.new_card(dict(cards.merge_update(old, cand), status="accepted"))
            written = cards.replace(by_id[target], new)
            action = "updated"
        else:
            cand.pop("extends", None)
            fields = {k: v for k, v in cand.items() if k not in ("id", "status")}
            written = cards.write(home.cards_dir(), cards.new_card(dict(fields, status="accepted")))
            action = "accepted"
    except (ValueError, cards.CardError) as e:
        print(f"error: {e}", file=out)
        return 2
    os.remove(path)
    index.write(home.root())
    _log(args, "review.log.jsonl", {"candidate": os.path.basename(path)[:-3], "action": action,
                                    "edited": bool(args.edited)})
    print(f"{action}: {written}", file=out)
    return 0


def cmd_discard(args, stdin, out):
    try:
        path = _inbox_path(args.name)
    except ValueError as e:
        print(f"error: {e}", file=out)
        return 2
    os.remove(path)
    _log(args, "review.log.jsonl", {"candidate": os.path.basename(path)[:-3], "action": "discarded"})
    print(f"discarded: {os.path.basename(path)[:-3]}", file=out)
    return 0


def main(argv=None, stdin=None, out=None):
    stdin, out = stdin or sys.stdin, out or sys.stdout
    p = argparse.ArgumentParser(prog="engram")
    p.add_argument("--data", help="working-state directory (default: $CLAUDE_PLUGIN_DATA)")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init")
    sub.add_parser("write-card")
    sub.add_parser("index")
    f = sub.add_parser("find")
    f.add_argument("--kind", choices=cards.KINDS)
    f.add_argument("--project")
    f.add_argument("--limit", type=int, default=10)
    sub.add_parser("pending")
    sub.add_parser("config")
    sub.add_parser("context").add_argument("project")
    sub.add_parser("add-candidates").add_argument("session_id")
    sub.add_parser("inbox")
    a = sub.add_parser("accept")
    a.add_argument("name")
    a.add_argument("--edited", action="store_true", help="read an edited card JSON object from stdin")
    sub.add_parser("discard").add_argument("name")
    args = p.parse_args(argv)
    handlers = {"init": cmd_init, "write-card": cmd_write_card, "index": cmd_index, "find": cmd_find,
                "pending": cmd_pending, "config": cmd_config, "context": cmd_context, "add-candidates": cmd_add_candidates,
                "inbox": cmd_inbox, "accept": cmd_accept, "discard": cmd_discard}
    return handlers[args.cmd](args, stdin, out)


if __name__ == "__main__":
    sys.exit(main())

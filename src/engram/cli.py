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
  cli.py --data D queue [--json] [--session ID]  what is waiting, being distilled, given up, dropped; today's spend
  cli.py --data D skip <id-prefix>              set a waiting session's digest aside; the worker passes it over
  cli.py --data D skip --session <full id>      the same for a session with no digest yet, such as the current one
  cli.py --data D unskip <id-prefix>            undo a skip: the session waits again (--session as for skip)
"""
import argparse
import datetime
import glob
import json
import os
import re
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engram import distil, status  # noqa: E402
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


def cmd_config(args, stdin, out):
    print(json.dumps(home.load_config()), file=out)
    return 0


def cmd_pending(args, stdin, out):
    paths = sorted(glob.glob(os.path.join(_data_dir(args), "pending", "*.md")), key=os.path.getmtime)
    if not paths:
        print("no pending sessions", file=out)
    for p in paths:
        h = distil.digest_header(p)
        sid = os.path.basename(p)[:-3]
        print(f"{sid}  project={h.get('project', '?')}  time={h.get('time', '?')}", file=out)
        print(f"  {p}", file=out)
        print(f"  signals: {h.get('signals', '')}", file=out)
    return 0


def cmd_queue(args, stdin, out):
    snap = status.snapshot(_data_dir(args), home.load_config(), datetime.date.today().isoformat(),
                           session_id=args.session)
    print(json.dumps(snap) if args.json else status.render_text(snap), file=out)
    return 0


SESSION_ID = re.compile(r"[A-Za-z0-9_-]{6,128}\Z")   # a prefix of at least 6 characters, or a whole id


def _find(d, session_id, exts, exact):
    """Digests in pending/ with one of exts whose session id is session_id (exact) or starts with it."""
    found = {}
    for ext in exts:
        for p in glob.glob(os.path.join(d, "pending", "*" + ext)):
            sid = os.path.basename(p)[:-len(ext)]
            if sid == session_id if exact else sid.startswith(session_id):
                found.setdefault(sid, []).append(p)
    return found


def _one(found, args, out, none_text):
    """The one session id found, or None after saying why not. With --session the id need not have a digest."""
    if len(found) > 1:
        print("error: more than one session starts with that: " + ", ".join(sorted(found)), file=out)
        return None
    if not found and not args.session:
        print(f"error: {none_text} (see: queue)", file=out)
        return None
    return next(iter(found)) if found else args.id


def cmd_skip(args, stdin, out):
    """Do not distil a session: its digest is set aside as pending/<id>.skipped, and `unskip` undoes it.
    A digest the worker is distilling right now cannot be stopped: nothing changes."""
    d = _data_dir(args)
    if not SESSION_ID.match(args.id):
        print("error: that is not a session id (6 or more letters, digits, - or _)", file=out)
        return 2
    found = _find(d, args.id, (".md", ".distilling", ".skipped"), args.session)
    sid = _one(found, args, out, "no waiting session starts with that")
    if sid is None:
        return 2
    paths = found.get(sid, [])
    if any(p.endswith(".distilling") for p in paths):
        print(f"error: {sid} is being distilled right now and cannot be stopped; "
              "discard its candidates in /engram:review when it finishes", file=out)
        return 2
    # Set the digest aside before recording the skip: the worker claims a digest by renaming it too, so if it
    # took this one between _find and here, the rename fails and nothing is recorded.
    for p in paths:
        if p.endswith(".md"):
            try:
                os.replace(p, p[:-len(".md")] + ".skipped")
            except FileNotFoundError:
                if os.path.exists(p[:-len(".md")] + ".distilling"):
                    print(f"error: {sid} was just taken by the worker and cannot be stopped; "
                          "discard its candidates in /engram:review when it finishes", file=out)
                    return 2
    distil.set_skipped(d, sid, True)
    print(f"skipped: {sid}", file=out)
    return 0


def cmd_unskip(args, stdin, out):
    """Undo a skip: the set-aside digest waits again, or the current session is queued when it ends."""
    d = _data_dir(args)
    if not SESSION_ID.match(args.id):
        print("error: that is not a session id (6 or more letters, digits, - or _)", file=out)
        return 2
    found = _find(d, args.id, (".skipped",), args.session)
    sid = _one(found, args, out, "no skipped session starts with that")
    if sid is None:
        return 2
    # Record first, then rename: a worker that sees the .md while the id is still marked skipped would set it
    # aside again.
    distil.set_skipped(d, sid, False)
    for p in found.get(sid, []):
        try:
            os.replace(p, p[:-len(".skipped")] + ".md")
        except FileNotFoundError:
            pass   # moved meanwhile (another unskip, or pruned): the skip is undone all the same
    print(f"waiting: {sid}", file=out)
    return 0


def cmd_context(args, stdin, out):
    lines = distil.context_lines(args.project)
    print("\n".join(lines) if lines else f"no existing cards for project {args.project}", file=out)
    return 0


def cmd_add_candidates(args, stdin, out):
    sid = args.session_id
    if not re.fullmatch(r"[\w-]+", sid):
        print("error: bad session id", file=out)
        return 2
    try:
        written, dropped = distil.add_candidates(_data_dir(args), sid, stdin.read())
    except distil.CandidateError as e:
        print(f"error: {e} (nothing written; the digest is kept)", file=out)
        return 2
    for p in written:
        print(p, file=out)
    if not written:
        print("no cards for this session", file=out)
    if dropped:
        print(f"note: kept the first {distil.MAX_CARDS} of {distil.MAX_CARDS + dropped} cards", file=out)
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
    q = sub.add_parser("queue")
    q.add_argument("--json", action="store_true", help="the same data as JSON, for the pane")
    q.add_argument("--session", help="the current session's id, to say what will happen to it")
    for name in ("skip", "unskip"):
        k = sub.add_parser(name)
        k.add_argument("id")
        k.add_argument("--session", action="store_true", help="the id is a whole session id, with or without a digest")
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
                "pending": cmd_pending, "queue": cmd_queue, "skip": cmd_skip, "unskip": cmd_unskip, "config": cmd_config, "context": cmd_context, "add-candidates": cmd_add_candidates,
                "inbox": cmd_inbox, "accept": cmd_accept, "discard": cmd_discard}
    return handlers[args.cmd](args, stdin, out)


if __name__ == "__main__":
    sys.exit(main())

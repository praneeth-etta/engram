"""A read-only picture of engram's queue, for `cli.py queue` and the /engram-queue pane (issue #2).

One list of the sessions engram has taken on, each in one of these states:
  waiting     passed the gate, not distilled yet (including ones the worker gave up on: /engram:review takes them)
  skipped     passed the gate, set aside by the developer (pending/<id>.skipped); `unskip` makes it wait again
  distilling  the worker is on it now; it cannot be skipped
  done        distilled in the last DONE_DAYS days; its cards, if any, are in the inbox
Sessions the gate dropped are not listed. Waiting and skipped sort together, so a row keeps its place when its
state flips.

snapshot() reads the working state only and writes nothing. render_text() turns it into lines a person reads.
"""
import datetime as _dt
import glob
import json
import os
import time

from engram import distil, worker
from engram.store import home

DONE_DAYS = 7
ORDER = {"distilling": 0, "waiting": 1, "skipped": 1, "done": 2}


def _rows(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict):
                    out.append(row)
    except OSError:
        pass
    return out


def _sid(path):
    return os.path.basename(path).rsplit(".", 1)[0]


def when(t, now):
    """'today 09:15', 'yesterday 18:02', 'Mon 11:40' within a week, else 'Nov 3'. Local time."""
    if not t:
        return ""
    d, n = _dt.datetime.fromtimestamp(t), _dt.datetime.fromtimestamp(now)
    days = (n.date() - d.date()).days
    if days == 0:
        return d.strftime("today %H:%M")
    if days == 1:
        return d.strftime("yesterday %H:%M")
    if 1 < days < 7:
        return d.strftime("%a %H:%M")
    return f"{d.strftime('%b')} {d.day}"


def _ended(time_field):
    """The end of a digest's 'time: <start> to <end>' as epoch seconds, or None."""
    end = (time_field or "").split(" to ")[-1].strip()
    try:
        return _dt.datetime.fromisoformat(end.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _digest_row(path, state, now):
    """The row for one digest, or None if it was moved or removed after it was listed: the worker and the
    session-start pipeline rename files in pending/ at any moment, and the next reload shows where it went."""
    try:
        head = distil.digest_header(path)
        t = _ended(head.get("time")) or os.path.getmtime(path)
    except OSError:
        return None
    title = head.get("title", "")
    return {"id": _sid(path), "state": state, "title": "" if title == "-" else title,
            "project": head.get("project", ""), "t": t, "when": when(t, now)}


def _header(mode, calls, cap, candidates):
    parts = ["engram", f"{calls} of {cap} today" if mode == "auto" else "manual"]
    if candidates:
        parts.append(f"{candidates} card{'s' if candidates != 1 else ''} to review")
    return " · ".join(parts)


def _alert(paused):
    if not paused:
        return None
    if paused.get("percent") is None:
        return "Paused: weekly usage could not be read."
    return f"Paused: weekly usage is at {paused['percent']}%, the limit is {paused['limit']}% (weekly_limit_percent)."


def snapshot(data_dir, cfg, today, now=None, session_id=None):
    now = now or time.time()
    gate = {r["session_id"]: r for r in _rows(os.path.join(data_dir, "gate.log.jsonl"))
            if r.get("session_id") and r.get("title")}             # the latest row that names the session
    rows = [r for state, ext in (("waiting", "md"), ("distilling", "distilling"), ("skipped", "skipped"))
            for p in glob.glob(os.path.join(data_dir, "pending", "*." + ext))
            for r in [_digest_row(p, state, now)] if r]
    listed = {r["id"] for r in rows}

    done = {}
    for r in _rows(os.path.join(data_dir, "distil.log.jsonl")):
        sid, t = r.get("session_id"), r.get("t") or 0
        if sid and sid not in listed and now - t <= DONE_DAYS * 86400:
            done[sid] = r                           # the log is in time order: keep the latest distil
    for sid, r in done.items():
        g = gate.get(sid, {})
        rows.append({"id": sid, "state": "done", "title": g.get("title") or "", "project": g.get("project") or "",
                     "t": r.get("t"), "when": when(r.get("t"), now), "cards": r.get("cards") or 0})
    rows.sort(key=lambda r: (ORDER[r["state"]], -(r["t"] or 0), r["id"]))   # the id breaks ties, so order is stable

    this = None
    if session_id:
        skipped = session_id in distil.skipped_ids(data_dir)
        mine = next((r for r in rows if r["id"] == session_id), None)
        this = {"id": session_id, "skipped": skipped,
                "state": "skipped" if skipped else mine["state"] if mine else "when it ends"}
        rows = [r for r in rows if r["id"] != session_id]

    state = worker.load_state(data_dir, today)
    inbox = len(glob.glob(os.path.join(home.inbox_dir(), "*.md")))
    paused = worker.paused(data_dir, cfg, today) if cfg["mode"] == "auto" else None
    return {
        "header": _header(cfg["mode"], state["count"], cfg["daily_cap"], inbox),
        "alert": _alert(paused),
        "this_session": this,
        "rows": rows,
    }


def render_text(snap):
    lines = [snap["header"]]
    if snap["alert"]:
        lines.append(snap["alert"])
    if snap["this_session"]:
        lines.append(f"  {'This session':<44}  {snap['this_session']['state']}")
    for r in snap["rows"]:
        title = r["title"] or "(no title)"
        title = title if len(title) <= 44 else title[:43] + "…"
        lines.append(f"  {title:<44}  {r['state']}")
    if not snap["rows"]:
        lines.append("  Nothing waiting, and nothing distilled in the last week.")
    return "\n".join(lines)

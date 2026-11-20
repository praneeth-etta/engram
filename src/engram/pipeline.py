"""Session-start work: turn queued sessions into pending digests, and decide on the daily notice.

Runs inside the SessionStart hook, so it is plain code with no model calls. Working state lives in the
plugin data directory: queue.jsonl, pending/, gate.log.jsonl, state.json.
"""
import datetime as _dt
import fnmatch
import glob
import json
import os
import subprocess
import sys
import time

from engram import distil, worker
from engram.store import home
from engram.transcript import condense, gate, parse

MAX_PER_START = 20
PENDING_DAYS = 90
STALE_CLAIM_SECONDS = 3600


def _read_jsonl(path):
    out = []
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    out.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    return out


def _append_jsonl(path, rows):
    if rows:
        with open(path, "a", encoding="utf-8") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)


def take_queue(data_dir, now):
    """Claim the queue atomically. Also re-claims work left behind by a crashed start."""
    claimed = []
    q = os.path.join(data_dir, "queue.jsonl")
    mine = os.path.join(data_dir, f"queue.claimed-{os.getpid()}-{int(now)}.jsonl")
    try:
        os.rename(q, mine)
        claimed.append(mine)
    except FileNotFoundError:
        pass
    for old in glob.glob(os.path.join(data_dir, "queue.claimed-*.jsonl")):
        if old != mine and now - os.path.getmtime(old) > STALE_CLAIM_SECONDS:
            claimed.append(old)
    entries = [e for p in claimed for e in _read_jsonl(p)]
    latest = {}
    for e in entries:
        if isinstance(e, dict) and e.get("session_id") and e.get("transcript_path"):
            latest[e["session_id"]] = e          # a resumed session ends again; keep the newest entry
    todo = list(latest.values())
    _append_jsonl(q, todo[MAX_PER_START:])      # the rest waits for the next start
    for p in claimed:
        os.remove(p)
    return todo[:MAX_PER_START]


def ignored(cwd, patterns):
    cwd = (cwd or "").rstrip("/")
    name = os.path.basename(cwd)
    return any(fnmatch.fnmatch(name, p) or fnmatch.fnmatch(cwd, os.path.expanduser(p)) for p in patterns)


def process_entry(entry, pending_dir, cfg):
    """Gate one queued session; write its digest if it passes. Returns a gate-log row."""
    row = {"session_id": entry["session_id"], "t": time.time()}
    if ignored(entry.get("cwd"), cfg["ignore"]):
        return dict(row, result="ignored")
    path = entry["transcript_path"]
    if not os.path.isfile(path):
        return dict(row, result="missing")
    events = parse.parse_session(path)
    ok, sig = gate.passes(events)
    row.update(score=gate.score(sig), signals=sorted(sig))
    if not ok:
        return dict(row, result="dropped")
    sha = parse.events_sha(events)
    if distil.already_distilled(os.path.dirname(pending_dir), entry["session_id"], sha):
        return dict(row, result="unchanged")   # reopened and closed, or resumed with nothing new said or done
    text = condense.condense(entry["session_id"], events, parse.meta(path), sig, events_sha=sha)
    condense.write_digest(pending_dir, entry["session_id"], text)
    return dict(row, result="pending")


def prune_pending(pending_dir, now):
    for p in glob.glob(os.path.join(pending_dir, "*.md")):
        if now - os.path.getmtime(p) > PENDING_DAYS * 86400:
            os.remove(p)


def _count_md(d):
    return len(glob.glob(os.path.join(d, "*.md")))


def notice(data_dir, today, cfg):
    """The once-a-day line for the user, or None.

    In auto mode, pending sessions the worker will handle are not mentioned; only candidates, and sessions
    left over when the daily cap is used up or the worker gave up on them.
    """
    pending_dir = os.path.join(data_dir, "pending")
    if cfg["mode"] == "auto" and worker.remaining(data_dir, cfg, today) > 0:
        pending = len(worker.given_up(data_dir, today))
    else:
        pending = _count_md(pending_dir)
    inbox = _count_md(home.inbox_dir())
    if not pending and not inbox:
        return None
    state_path = os.path.join(data_dir, "state.json")
    try:
        with open(state_path, encoding="utf-8") as f:
            state = json.load(f)
    except (OSError, ValueError):
        state = {}
    if state.get("last_notice") == today:
        return None
    state["last_notice"] = today
    with open(state_path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(state, f)
    os.replace(state_path + ".tmp", state_path)
    parts = []
    if pending:
        parts.append(f"{pending} session{'s' if pending != 1 else ''} ready to distil")
    if inbox:
        parts.append(f"{inbox} candidate card{'s' if inbox != 1 else ''} waiting")
    return "engram: " + ", ".join(parts) + ". Run /engram:review."


def maybe_start_worker(data_dir, cfg, today):
    """In auto mode, start the detached worker if there is work, cap left, and no worker running."""
    if cfg["mode"] != "auto" or worker.remaining(data_dir, cfg, today) <= 0 or worker.is_running(data_dir):
        return False
    pending = glob.glob(os.path.join(data_dir, "pending", "*.md"))
    given_up = set(worker.given_up(data_dir, today))
    if not [p for p in pending if p not in given_up]:
        return False
    with open(os.path.join(data_dir, "worker.out"), "a") as out:
        subprocess.Popen([sys.executable, worker.__file__, data_dir], cwd=data_dir, stdin=subprocess.DEVNULL,
                         stdout=out, stderr=out, start_new_session=True, close_fds=True)
    return True


def on_session_start(data_dir, now=None, today=None):
    now = now or time.time()
    today = today or _dt.date.today().isoformat()
    os.makedirs(data_dir, exist_ok=True)
    home.init()
    cfg = home.load_config()
    pending_dir = os.path.join(data_dir, "pending")
    rows = [process_entry(e, pending_dir, cfg) for e in take_queue(data_dir, now)]
    _append_jsonl(os.path.join(data_dir, "gate.log.jsonl"), rows)
    prune_pending(pending_dir, now)
    worker.recover_stale(data_dir, now)   # a crashed worker's claims go back to pending before we look for work
    maybe_start_worker(data_dir, cfg, today)
    return notice(data_dir, today, cfg)

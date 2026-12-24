"""Background distiller for auto mode (HANDOFF.md section 6, "Where the model runs").

The SessionStart hook starts it detached; it outlives the hook and the session. One worker at a time
(worker.lock). It distils pending digests oldest first, at most daily_cap calls a day, and only while the
weekly plan usage is under weekly_limit_percent (checked before each call), counting every
call it starts, and claims each digest (pending/<id>.distilling) so /engram:review never sees it twice.

    python3 worker.py <data_dir>
"""
import datetime as _dt
import glob
import json
import os
import sys
import time

if __package__ in (None, ""):
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from engram import distil  # noqa: E402
from engram.store import home  # noqa: E402

MAX_FAILURES = 3
LOCK = "worker.lock"
STATE = "worker.json"
MAX_RUN_SECONDS = 3600     # a worker starts no new digest after this long
LOCK_GRACE = distil.CALL_TIMEOUT + 60   # a call begun just before the deadline may still be running


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _read_lock(data_dir):
    """The lock as {"pid", "deadline"}. Older locks hold only a PID; a missing or broken one reads as pid 0."""
    try:
        with open(os.path.join(data_dir, LOCK), encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return {"pid": 0, "deadline": None}
    try:
        data = json.loads(text) if text else 0
    except ValueError:
        data = 0
    if isinstance(data, dict):
        deadline = data.get("deadline")
        return {"pid": int(data.get("pid") or 0),
                "deadline": deadline if isinstance(deadline, (int, float)) else None}
    return {"pid": data if isinstance(data, int) else 0, "deadline": None}


def lock_valid(data_dir, now=None):
    """True when a live worker holds the lock.

    A lock past its deadline (plus grace) is stale whatever its PID says: after a restart the PID may belong
    to an unrelated process, and a worker never runs this long on purpose.
    """
    lock = _read_lock(data_dir)
    if not lock["pid"]:
        return False
    if lock["deadline"] is not None and (now or time.time()) > lock["deadline"] + LOCK_GRACE:
        return False
    return _alive(lock["pid"])


def is_running(data_dir):
    return lock_valid(data_dir)


def acquire(data_dir, now=None):
    """Take the lock, replacing a stale one. Returns the worker's deadline, or None if a live worker holds it."""
    path = os.path.join(data_dir, LOCK)
    now = now or time.time()
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if lock_valid(data_dir, now):
                return None
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            continue
        deadline = now + MAX_RUN_SECONDS
        with os.fdopen(fd, "w") as f:
            json.dump({"pid": os.getpid(), "started_at": now, "deadline": deadline}, f)
        return deadline
    return None


def restore_claims(data_dir):
    """Rename digests claimed by a worker that is gone (*.distilling) back to *.md. Returns how many."""
    n = 0
    for left in glob.glob(os.path.join(data_dir, "pending", "*.distilling")):
        try:
            os.replace(left, left[: -len(".distilling")] + ".md")
            n += 1
        except FileNotFoundError:
            pass
    return n


def recover_stale(data_dir, now=None):
    """After a crash: with no valid lock, drop the leftover lock and return claimed digests to pending.

    Does nothing while a live worker holds the lock, so it never takes a digest from a running worker.
    Never kills a process. Returns the number of digests restored.
    """
    if lock_valid(data_dir, now):
        return 0
    try:
        os.remove(os.path.join(data_dir, LOCK))
    except FileNotFoundError:
        pass
    return restore_claims(data_dir)


def load_state(data_dir, today):
    try:
        with open(os.path.join(data_dir, STATE), encoding="utf-8") as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    if st.get("date") != today:
        st["date"], st["count"] = today, 0
    st.setdefault("failures", {})
    return st


def save_state(data_dir, st):
    path = os.path.join(data_dir, STATE)
    with open(path + ".tmp", "w", encoding="utf-8") as f:
        json.dump(st, f)
    os.replace(path + ".tmp", path)


def remaining(data_dir, cfg, today):
    return max(0, cfg["daily_cap"] - load_state(data_dir, today)["count"])


def given_up(data_dir, today):
    """Pending digests the worker will not try again; they wait for /engram:review."""
    fails = load_state(data_dir, today)["failures"]
    return [p for p in glob.glob(os.path.join(data_dir, "pending", "*.md"))
            if fails.get(os.path.basename(p)[:-3], 0) >= MAX_FAILURES]


def _next_digest(data_dir, failures, tried):
    paths = sorted(glob.glob(os.path.join(data_dir, "pending", "*.md")), key=os.path.getmtime)
    for p in paths:
        sid = os.path.basename(p)[:-3]
        if sid not in tried and failures.get(sid, 0) < MAX_FAILURES:
            return p
    return None


def paused(data_dir, cfg, today):
    """The usage pause the worker last recorded, or None.

    The pause belongs to one limit setting: once the user changes weekly_limit_percent it no longer applies.
    """
    p = load_state(data_dir, today).get("paused")
    return p if isinstance(p, dict) and p.get("limit") == cfg["weekly_limit_percent"] else None


def _error(data_dir, text):
    with open(os.path.join(data_dir, "errors.log"), "a", encoding="utf-8") as f:
        f.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} worker\n{text}\n")


def over_usage_limit(data_dir, cfg, st):
    """Check the weekly usage before a call. Returns True, with the pause saved in st, when the worker must stop.

    A limit of 100 turns the check off. When the percentage cannot be read the worker stops as well: the
    limit exists so that usage is not spent by accident.
    """
    limit = cfg["weekly_limit_percent"]
    if limit >= 100:
        return False
    percent = distil.weekly_usage_percent()
    if percent is not None and percent < limit:
        st.pop("paused", None)
        return False
    st["paused"] = {"percent": percent, "limit": limit, "t": time.time()}
    save_state(data_dir, st)
    if percent is None:
        _error(data_dir, "could not read the weekly usage from `claude -p /usage`; background distilling paused")
    _log(data_dir, {"paused": "weekly usage unreadable" if percent is None else f"weekly usage {percent}% >= {limit}%"})
    return True


def _log(data_dir, row):
    with open(os.path.join(data_dir, "worker.log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(row, t=time.time())) + "\n")


def run(data_dir, today=None):
    """Distil until the cap or the pending list runs out. Returns the number of calls made."""
    today = today or _dt.date.today().isoformat()
    deadline = acquire(data_dir)
    if deadline is None:
        return 0
    calls, tried = 0, set()   # one attempt per digest per run: a failure is retried on a later run
    try:
        restore_claims(data_dir)   # from a crashed worker; safe, we hold the lock
        cfg = home.load_config()
        if cfg["mode"] != "auto":
            return 0
        while True:
            st = load_state(data_dir, today)
            if st["count"] >= cfg["daily_cap"] or time.time() > deadline:
                break
            digest = _next_digest(data_dir, st["failures"], tried)
            if not digest:
                break
            sid = os.path.basename(digest)[:-3]
            if sid in distil.skipped_ids(data_dir):   # skipped after its digest was written: set it aside
                tried.add(sid)
                try:
                    os.replace(digest, digest[:-3] + ".skipped")
                except FileNotFoundError:
                    pass
                _log(data_dir, {"session_id": sid, "skipped": "skipped by the developer"})
                continue
            if over_usage_limit(data_dir, cfg, st):
                break
            tried.add(sid)
            claimed = digest[:-3] + ".distilling"
            try:
                os.replace(digest, claimed)
            except FileNotFoundError:  # taken by /engram:review meanwhile
                continue
            if distil.already_distilled(data_dir, sid, distil.digest_header(claimed).get("events_sha")):
                os.remove(claimed)      # same session, same content: a stop before the digest was removed
                _log(data_dir, {"session_id": sid, "skipped": "already distilled, content unchanged"})
                continue
            st["count"] += 1          # counted before the call: spend is bounded even if we crash
            save_state(data_dir, st)
            calls += 1
            project = distil.digest_header(claimed).get("project", "")
            r = distil.run_claude(distil.build_task(claimed, distil.context_lines(project)), cfg["model"],
                                  cwd=data_dir)
            row = {"session_id": sid, "cost_usd": r["cost_usd"]}
            error = r["error"]
            if not error:
                try:
                    written, _ = distil.add_candidates(data_dir, sid, r["reply"], digest_path=claimed)
                    row["cards"] = len(written)
                except distil.CandidateError as e:
                    error = f"bad reply: {e}"
            if error:
                os.replace(claimed, digest)
                st = load_state(data_dir, today)
                st["failures"][sid] = st["failures"].get(sid, 0) + 1
                save_state(data_dir, st)
                row["error"] = error
            _log(data_dir, row)
    finally:
        try:
            os.remove(os.path.join(data_dir, LOCK))
        except FileNotFoundError:
            pass
    return calls


if __name__ == "__main__":
    if os.environ.get("ENGRAM_DISTILLING") == "1" or len(sys.argv) != 2:
        sys.exit(0)
    try:
        run(sys.argv[1])
    except BaseException:
        import traceback
        try:
            with open(os.path.join(sys.argv[1], "errors.log"), "a", encoding="utf-8") as f:
                f.write(f"--- {time.strftime('%Y-%m-%dT%H:%M:%S')} worker\n{traceback.format_exc()}")
        except BaseException:
            pass
    sys.exit(0)

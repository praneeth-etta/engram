"""Background distiller for auto mode (HANDOFF.md section 6, "Where the model runs").

The SessionStart hook starts it detached; it outlives the hook and the session. One worker at a time
(worker.lock). It distils pending digests oldest first, at most daily_cap calls a day, counting every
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


def _alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _lock_pid(data_dir):
    try:
        with open(os.path.join(data_dir, LOCK), encoding="utf-8") as f:
            return int(f.read().strip() or 0)
    except (OSError, ValueError):
        return 0


def is_running(data_dir):
    pid = _lock_pid(data_dir)
    return bool(pid) and _alive(pid)


def acquire(data_dir):
    """Take the lock, replacing one left by a dead worker. Returns True on success."""
    path = os.path.join(data_dir, LOCK)
    for _ in range(2):
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            if is_running(data_dir):
                return False
            try:
                os.remove(path)
            except FileNotFoundError:
                pass
            continue
        with os.fdopen(fd, "w") as f:
            f.write(str(os.getpid()))
        return True
    return False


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


def _log(data_dir, row):
    with open(os.path.join(data_dir, "worker.log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(dict(row, t=time.time())) + "\n")


def run(data_dir, today=None):
    """Distil until the cap or the pending list runs out. Returns the number of calls made."""
    today = today or _dt.date.today().isoformat()
    if not acquire(data_dir):
        return 0
    calls, tried = 0, set()   # one attempt per digest per run: a failure is retried on a later run
    try:
        for left in glob.glob(os.path.join(data_dir, "pending", "*.distilling")):  # from a crashed worker
            os.replace(left, left[: -len(".distilling")] + ".md")
        cfg = home.load_config()
        if cfg["mode"] != "auto":
            return 0
        while True:
            st = load_state(data_dir, today)
            if st["count"] >= cfg["daily_cap"]:
                break
            digest = _next_digest(data_dir, st["failures"], tried)
            if not digest:
                break
            sid = os.path.basename(digest)[:-3]
            tried.add(sid)
            claimed = digest[:-3] + ".distilling"
            try:
                os.replace(digest, claimed)
            except FileNotFoundError:  # taken by /engram:review meanwhile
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

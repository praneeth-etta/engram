"""Distillation pieces shared by /engram:review (through the CLI), the background worker, and the golden runner."""
import json
import os
import re
import shutil
import subprocess
import time

from engram.store import cards, home

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPT = os.path.join(ROOT, "prompts", "distill.md")
MAX_CARDS = 3
CALL_TIMEOUT = 600
# A distil call only reads two files and answers in JSON. Without these flags `claude -p` also loads every MCP
# server and skill the user has set up: about 40% more input tokens (HANDOFF.md section 12). `--tools=Read` would
# save more, but with it the model put prose before the JSON in about half the runs of a golden case.
LEAN_FLAGS = ["--strict-mcp-config", "--disable-slash-commands"]
USAGE_TIMEOUT = 60
WEEK_LINE = re.compile(r"Current week \(all models\):\s*(\d{1,3})% used")

# The task given to the distiller. /engram:review's SKILL.md gives its subagent the same words.
TASK = """Read the instructions in `{prompt}` and follow them exactly.
The digest file is `{digest}`.
Existing cards for this project:
{context}"""


class CandidateError(ValueError):
    pass


def digest_header(path):
    head = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            if not line.strip():
                break
            k, sep, v = line.partition(": ")
            if sep:
                head[k.strip()] = v.strip()
    return head


def context_lines(project):
    """Existing cards of a project, one line each, for the distiller."""
    loaded, _ = cards.load_all(home.cards_dir())
    mine = [c for _, c in loaded if c.get("project") == project and c.get("status") != "archived"]
    return [f"- {c.get('id')} | {c.get('kind')} | {c.get('title')} | "
            + " ".join(str(c.get("in_short", "")).split())[:240] for c in mine]


def already_distilled(data_dir, session_id, events_sha):
    """True when this session, with exactly this content, was distilled before.

    distil.log.jsonl gets a row for every distil, including ones that produced no cards, and it survives
    review, so this holds after the candidates were accepted or discarded. A session resumed with new
    work has a different events_sha and is distilled again. A digest without a hash is never skipped.
    """
    if not events_sha:
        return False
    try:
        with open(os.path.join(data_dir, "distil.log.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and row.get("session_id") == session_id and row.get("events_sha") == events_sha:
                    return True
    except OSError:
        pass
    return False


SKIPPED = "skipped.jsonl"


def skipped_ids(data_dir):
    """Session ids the developer said not to distil, from skipped.jsonl; ids only, nothing from the session.

    A skip can be undone: each row is {"session_id", "t", "skip": true|false} and the latest row for an id wins.
    A row without "skip" (written before skips could be undone) is a skip."""
    latest = {}
    try:
        with open(os.path.join(data_dir, SKIPPED), encoding="utf-8") as f:
            for line in f:
                try:
                    row = json.loads(line)
                except ValueError:
                    continue
                if isinstance(row, dict) and isinstance(row.get("session_id"), str):
                    latest[row["session_id"]] = row.get("skip", True) is not False
    except OSError:
        pass
    return {sid for sid, skip in latest.items() if skip}


def set_skipped(data_dir, session_id, skip=True):
    """Skip a session, or undo the skip. Writes a row only when it changes something."""
    if (session_id in skipped_ids(data_dir)) == skip:
        return
    os.makedirs(data_dir, exist_ok=True)
    with open(os.path.join(data_dir, SKIPPED), "a", encoding="utf-8") as f:
        f.write(json.dumps({"session_id": session_id, "t": time.time(), "skip": skip}) + "\n")


def add_skipped(data_dir, session_id):
    set_skipped(data_dir, session_id, True)


def build_task(digest_path, context):
    return TASK.format(prompt=PROMPT, digest=digest_path, context="\n".join(context) or "none")


def add_candidates(data_dir, session_id, reply_text, digest_path=None):
    """Validate a distiller reply and write its cards to the inbox, then remove the digest.

    All or nothing: on a bad reply nothing is written, the digest is kept, and CandidateError is raised.
    Returns (written paths, number of cards dropped by the cap).
    """
    digest = digest_path or os.path.join(data_dir, "pending", f"{session_id}.md")
    project = digest_header(digest).get("project") if os.path.isfile(digest) else None
    existing = {c.get("id") for _, c in cards.load_all(home.cards_dir())[0]}
    try:
        data = json.loads(reply_text)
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
            src["sessions"] = list(dict.fromkeys(list(src.get("sessions") or []) + [session_id]))
            f["source"] = src
            if f.get("extends") not in existing:
                f.pop("extends", None)
            built.append(cards.new_card(f))
    except (ValueError, cards.CardError) as e:
        raise CandidateError(str(e)) from e
    os.makedirs(home.inbox_dir(), exist_ok=True)
    written = [cards.write(home.inbox_dir(), c) for c in built]
    sha = digest_header(digest).get("events_sha") if os.path.isfile(digest) else None
    # The log row goes in before the digest is removed: a stop in between leaves a digest whose hash is
    # already logged, so the next worker drops it instead of distilling the session a second time.
    with open(os.path.join(data_dir, "distil.log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"session_id": session_id, "cards": len(built), "events_sha": sha,
                            "t": time.time()}) + "\n")
    if os.path.isfile(digest):
        os.remove(digest)
    return written, max(0, len(items) - MAX_CARDS)


def run_claude(task, model, cwd=None, timeout=CALL_TIMEOUT):
    """One headless distil call. Engram's own hooks are switched off for it with ENGRAM_DISTILLING=1.

    Returns {"reply", "cost_usd", "exit", "error"}; never raises for a failed call.
    """
    exe = shutil.which("claude")
    if not exe:
        return {"reply": "", "cost_usd": None, "exit": None, "error": "claude not found on PATH"}
    env = dict(os.environ, ENGRAM_DISTILLING="1")
    try:
        r = subprocess.run([exe, "-p", "--model", model, "--allowedTools", "Read", *LEAN_FLAGS, "--output-format", "json", task],
                           capture_output=True, text=True, env=env, cwd=cwd, stdin=subprocess.DEVNULL,
                           timeout=timeout)
    except subprocess.TimeoutExpired:
        return {"reply": "", "cost_usd": None, "exit": None, "error": f"timed out after {timeout}s"}
    try:
        out = json.loads(r.stdout)
    except ValueError:
        return {"reply": "", "cost_usd": None, "exit": r.returncode, "error": "output was not JSON: " + r.stdout[:200]}
    err = None if r.returncode == 0 and not out.get("is_error") else f"exit {r.returncode}: {str(out.get('result'))[:200]}"
    return {"reply": (out.get("result") or "").strip(), "cost_usd": out.get("total_cost_usd"),
            "exit": r.returncode, "error": err}


def weekly_usage_percent(timeout=USAGE_TIMEOUT):
    """Share of the weekly plan usage already spent, from `claude -p "/usage"`; None when it cannot be read.

    The command makes no model call (HANDOFF.md section 12). The wording is not a documented interface, so a
    line that does not match reads as None and the caller must decide; the worker stops.
    """
    exe = shutil.which("claude")
    if not exe:
        return None
    try:
        r = subprocess.run([exe, "-p", "/usage"], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env=dict(os.environ, ENGRAM_DISTILLING="1"), timeout=timeout)
    except (subprocess.TimeoutExpired, OSError):
        return None
    m = WEEK_LINE.search(r.stdout)
    return int(m.group(1)) if r.returncode == 0 and m else None

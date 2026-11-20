"""Distillation pieces shared by /engram:review (through the CLI), the background worker, and the golden runner."""
import json
import os
import shutil
import subprocess
import time

from engram.store import cards, home

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROMPT = os.path.join(ROOT, "prompts", "distill.md")
MAX_CARDS = 3
CALL_TIMEOUT = 600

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


def inbox_covers_digest(session_id, digest_path):
    """True when this digest already produced the candidates now in the inbox (a distil cut off at the end).

    A candidate from the same session counts only if it is at least as new as the digest. A digest made
    after the candidates was written is later work on a resumed session and must be distilled. Renaming a
    digest keeps its modified time, so a claimed or restored digest compares as it did when it was made.
    """
    try:
        made = os.path.getmtime(digest_path)
    except OSError:
        return False
    loaded, _ = cards.load_all(home.inbox_dir())
    for path, c in loaded:
        if session_id in ((c.get("source") or {}).get("sessions") or []):
            try:
                if os.path.getmtime(path) >= made:
                    return True
            except OSError:
                pass
    return False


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
    if os.path.isfile(digest):
        os.remove(digest)
    with open(os.path.join(data_dir, "distil.log.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps({"session_id": session_id, "cards": len(built), "t": time.time()}) + "\n")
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
        r = subprocess.run([exe, "-p", "--model", model, "--allowedTools", "Read", "--output-format", "json", task],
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

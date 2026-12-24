"""Turn a parsed session into a short Markdown digest for the distiller.

The digest is the only thing the distiller sees. Raw transcripts are never stored (HANDOFF.md section 3).
"""
import json
import os

from engram.store.redact import redact

LIMITS = {"prompt": 2000, "text": 1500, "call": 400, "result": 400, "error": 1200}
MAX_CHARS = 60_000
HEAD_SHARE = 0.3        # when over MAX_CHARS, keep this share from the start, the rest from the end
_ENGRAM_CLI = "/src/engram/cli.py"


def _cut(s, n):
    s = (s or "").strip()
    return s if len(s) <= n else s[:n] + f" […{len(s) - n} chars cut]"


def _call_line(e):
    i = e.input
    if e.name == "Bash":
        what = i.get("command", "")
    elif e.name in ("Read", "Write", "Edit", "MultiEdit", "NotebookEdit"):
        what = i.get("file_path") or i.get("notebook_path") or ""
        if e.name == "Edit":
            what += f"\n  - old: {_cut(i.get('old_string'), 200)}\n  + new: {_cut(i.get('new_string'), 200)}"
        elif e.name == "Write":
            what += f"\n  content: {_cut(i.get('content'), 200)}"
    elif e.name in ("Agent", "Task"):
        what = f"{i.get('subagent_type', '')}: {i.get('description', '')}"
    else:
        what = json.dumps(i, ensure_ascii=False)
    return f"TOOL {e.name}: {_cut(what, LIMITS['call'])}"


def _lines(events):
    own = {e.id for e in events if e.kind == "tool_call" and e.name == "Bash"
           and _ENGRAM_CLI in e.input.get("command", "")}
    for e in events:
        pre = f"[subagent {e.agent}] " if e.agent else ""
        if e.kind in ("tool_call", "tool_result") and e.id in own:
            continue
        if e.kind == "prompt":
            yield f"{pre}USER: {_cut(e.text, LIMITS['prompt'])}"
        elif e.kind == "command":
            yield f"{pre}USER RAN: {e.name} {_cut(e.text, 300)}".rstrip()
        elif e.kind == "text":
            yield f"{pre}ASSISTANT: {_cut(e.text, LIMITS['text'])}"
        elif e.kind == "tool_call":
            yield pre + _call_line(e)
        elif e.kind == "tool_result":
            if e.is_error:
                yield f"{pre}RESULT (ERROR): {_cut(e.text, LIMITS['error'])}"
            else:
                yield f"{pre}RESULT: {_cut(e.text, LIMITS['result'])}"


def condense(session_id, events, meta, signals, events_sha=None, title=""):
    cwd = meta.get("cwd") or ""
    head = [
        f"# Session digest {session_id}",
        f"project: {os.path.basename(cwd.rstrip('/')) or 'unknown'}",
        f"title: {' '.join(title.split()) or '-'}",
        f"cwd: {cwd}",
        f"branch: {meta.get('git_branch') or '-'}",
        f"time: {meta.get('started') or '?'} to {meta.get('ended') or '?'}",
        "signals: " + ("; ".join(f"{k} ({', '.join(v)[:200]})" for k, v in signals.items()) or "none"),
    ]
    if events_sha:
        head.append(f"events_sha: {events_sha}")
    head.append("")
    body = list(_lines(events))
    size = sum(len(x) + 1 for x in body)
    if size > MAX_CHARS:
        keep_head, keep_tail, used = [], [], 0
        for line in body:
            if used + len(line) > MAX_CHARS * HEAD_SHARE:
                break
            keep_head.append(line)
            used += len(line) + 1
        for line in reversed(body[len(keep_head):]):
            if used + len(line) > MAX_CHARS:
                break
            keep_tail.insert(0, line)
            used += len(line) + 1
        omitted = len(body) - len(keep_head) - len(keep_tail)
        body = keep_head + [f"[… {omitted} events omitted to fit the digest size …]"] + keep_tail
    return "\n".join(head + body) + "\n"


def write_digest(pending_dir, session_id, text):
    """Redact, then write pending/<session_id>.md atomically. Returns the path."""
    os.makedirs(pending_dir, exist_ok=True)
    path = os.path.join(pending_dir, f"{session_id}.md")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(redact(text))
    os.replace(tmp, path)
    return path

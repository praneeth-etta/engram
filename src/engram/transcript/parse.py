"""Read a Claude Code transcript into a flat list of events.

Shape as observed on Claude Code 2.1.325 (HANDOFF.md section 12, tests/fixtures/transcripts/README.md).
Only `user`, `assistant`, and `system` records are conversation; everything else is bookkeeping, and
`api-request-blob` records repeat message blocks, so they must be skipped.
"""
import glob
import hashlib
import json
import os
import re
from dataclasses import dataclass, field

from engram.store.redact import redact

CONVERSATION = ("user", "assistant")
_COMMAND = re.compile(r"<command-name>(.*?)</command-name>", re.S)
_ARGS = re.compile(r"<command-args>(.*?)</command-args>", re.S)
_SKILL_BODY = "Base directory for this skill:"


@dataclass
class Event:
    kind: str                 # prompt | command | text | tool_call | tool_result
    text: str = ""
    name: str | None = None   # tool name, or slash command
    id: str | None = None     # tool_use id, shared by a call and its result
    input: dict = field(default_factory=dict)
    is_error: bool = False
    ts: str | None = None
    agent: str | None = None  # subagent id, None for the main session


def events_sha(events):
    """Fingerprint of what was said and done in a session, ignoring timestamps and tool-call ids.

    Built from the parsed events, not the transcript file: Claude Code appends bookkeeping records
    (cost-state, tools-used, ...) every time a session is opened and closed, so the file's bytes change
    even when nothing was said. The same conversation always gives the same value.
    """
    rows = [[e.kind, e.text, e.name, e.input, e.is_error, e.agent] for e in events]
    blob = json.dumps(rows, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(blob.encode("utf-8", "replace")).hexdigest()


def _records(path):
    try:
        f = open(path, encoding="utf-8", errors="replace")
    except OSError:
        return
    with f:
        for line in f:
            try:
                r = json.loads(line)
            except ValueError:
                continue
            if isinstance(r, dict):
                yield r


def _result_text(content):
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text")
    return ""


def _user_string(s, ts, agent):
    m = _COMMAND.search(s)
    if m:
        a = _ARGS.search(s)
        return Event("command", text=(a.group(1).strip() if a else ""), name=m.group(1).strip(), ts=ts, agent=agent)
    if s.lstrip().startswith(("<local-command", "<command-message>")):
        return None
    s = s.strip()
    return Event("prompt", text=s, ts=ts, agent=agent) if s else None


def parse_file(path, agent=None):
    events = []
    for r in _records(path):
        if r.get("type") not in CONVERSATION or r.get("isMeta"):
            continue
        msg = r.get("message")
        content = msg.get("content") if isinstance(msg, dict) else None
        ts = r.get("timestamp")
        if r["type"] == "user" and isinstance(content, str):
            e = _user_string(content, ts, agent)
            if e:
                events.append(e)
            continue
        if not isinstance(content, list):
            continue
        for b in content:
            if not isinstance(b, dict):
                continue
            t = b.get("type")
            if t == "text":
                text = (b.get("text") or "").strip()
                if not text or text.startswith(_SKILL_BODY):
                    continue
                if r["type"] == "user":
                    events.append(Event("prompt", text=text, ts=ts, agent=agent))
                else:
                    events.append(Event("text", text=text, ts=ts, agent=agent))
            elif t == "tool_use" and r["type"] == "assistant":
                inp = b.get("input") if isinstance(b.get("input"), dict) else {}
                events.append(Event("tool_call", name=b.get("name"), id=b.get("id"), input=inp, ts=ts, agent=agent))
            elif t == "tool_result" and r["type"] == "user":
                events.append(Event("tool_result", text=_result_text(b.get("content")), id=b.get("tool_use_id"),
                                    is_error=bool(b.get("is_error")), ts=ts, agent=agent))
    return events


def subagent_files(transcript_path):
    base = transcript_path[:-len(".jsonl")] if transcript_path.endswith(".jsonl") else transcript_path
    return sorted(glob.glob(os.path.join(glob.escape(base), "subagents", "agent-*.jsonl")))


def parse_session(transcript_path):
    """Main transcript events, then each subagent's events tagged with its agent id."""
    events = parse_file(transcript_path)
    for p in subagent_files(transcript_path):
        agent = os.path.basename(p)[len("agent-"):-len(".jsonl")]
        events += parse_file(p, agent=agent)
    return events


TITLE_MAX = 80


def title(transcript_path, events=()):
    """A name a person recognises the session by: Claude Code's own title (the last `ai-title` record),
    else the first prompt. One line, at most TITLE_MAX characters; '' when there is neither.

    Redacted here, on the whole text, before it is shortened: a secret cut in half no longer matches the
    redaction patterns (they need a minimum length), so shortening first would leave part of it."""
    text = ""
    for r in _records(transcript_path):
        if r.get("type") == "ai-title" and isinstance(r.get("aiTitle"), str) and r["aiTitle"].strip():
            text = r["aiTitle"]
    if not text:
        text = next((e.text for e in events if e.kind == "prompt" and e.agent is None), "")
    text = " ".join(redact(text).split())
    return text if len(text) <= TITLE_MAX else text[:TITLE_MAX - 1].rstrip() + "…"


def meta(transcript_path):
    """Session facts from conversation records: cwd, branch, first and last timestamp, version."""
    out = {"cwd": None, "git_branch": None, "started": None, "ended": None, "version": None}
    for r in _records(transcript_path):
        if r.get("type") not in ("user", "assistant", "system"):
            continue
        out["cwd"] = out["cwd"] or r.get("cwd")
        out["git_branch"] = out["git_branch"] or r.get("gitBranch")
        out["version"] = out["version"] or r.get("version")
        ts = r.get("timestamp")
        if ts:
            out["started"] = out["started"] or ts
            out["ended"] = ts
    return out

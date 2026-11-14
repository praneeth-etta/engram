"""Card files: Markdown with a small YAML frontmatter, as described in HANDOFF.md section 5.

Frontmatter is written as a YAML subset that json can read back: strings and lists
are JSON-encoded (valid YAML flow scalars), dates and enum words are bare, and
`source` is the only nested mapping.
"""
import datetime as _dt
import json
import os
import re

from .redact import redact

KINDS = ("flow", "gotcha", "decision", "technique")
STATUSES = ("candidate", "accepted", "archived")
FIELDS = ("id", "kind", "title", "status", "project", "created", "updated", "tags", "source", "related", "extends")
SOURCE_FIELDS = ("sessions", "commit", "files")
SECTIONS = (
    ("in_short", "In short"),
    ("pattern", "Pattern"),
    ("instance", "How it went here"),
    ("why", "Why"),
    ("easy_to_miss", "What the agent did that is easy to miss"),
)
REQUIRED = ("kind", "title", "project", "in_short", "pattern")
_BARE = ("id", "kind", "status", "created", "updated", "extends")


class CardError(ValueError):
    pass


def slugify(text: str, limit: int = 60) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug[:limit].rstrip("-") or "card"


def new_card(fields: dict, today: _dt.date | None = None) -> dict:
    """Fill defaults and validate a card dict built from user or model input."""
    missing = [k for k in REQUIRED if not str(fields.get(k) or "").strip()]
    if missing:
        raise CardError("missing fields: " + ", ".join(missing))
    if fields["kind"] not in KINDS:
        raise CardError(f"kind must be one of {', '.join(KINDS)}")
    day = (today or _dt.date.today()).isoformat()
    card = {k: fields[k] for k in fields if k in FIELDS or k in dict(SECTIONS)}
    card.setdefault("status", "accepted")
    if card["status"] not in STATUSES:
        raise CardError(f"status must be one of {', '.join(STATUSES)}")
    card.setdefault("created", day)
    card.setdefault("updated", card["created"])
    card.setdefault("id", f"{card['created']}-{slugify(card['title'])}")
    card["tags"] = [str(t) for t in card.get("tags") or []]
    card["related"] = [str(r) for r in card.get("related") or []]
    if not card.get("extends"):
        card.pop("extends", None)
    src = card.get("source") or {}
    card["source"] = {k: src[k] for k in SOURCE_FIELDS if src.get(k)}
    return card


def _scalar(key, value):
    if key in _BARE:
        return str(value)
    return json.dumps(value, ensure_ascii=False)


def render(card: dict) -> str:
    lines = ["---"]
    for key in FIELDS:
        if key not in card:
            continue
        value = card[key]
        if key == "source":
            if not value:
                continue
            lines.append("source:")
            lines += [f"  {k}: {json.dumps(value[k], ensure_ascii=False)}" for k in SOURCE_FIELDS if k in value]
        else:
            lines.append(f"{key}: {_scalar(key, value)}")
    lines.append("---")
    for key, heading in SECTIONS:
        text = str(card.get(key) or "").strip()
        if text:
            lines += ["", f"## {heading}", text]
    return "\n".join(lines) + "\n"


def _value(raw: str):
    raw = raw.strip()
    try:
        return json.loads(raw)
    except ValueError:
        return raw


def parse(text: str) -> dict:
    """Read a card file back into a dict. Unknown frontmatter keys are kept."""
    m = re.match(r"---\n(.*?)\n---\n?(.*)\Z", text, re.S)
    if not m:
        raise CardError("no frontmatter")
    card, current = {}, None
    for line in m.group(1).split("\n"):
        if not line.strip():
            continue
        if line.startswith("  ") and current is not None:
            k, _, v = line.strip().partition(":")
            current[k.strip()] = _value(v)
            continue
        k, _, v = line.partition(":")
        k = k.strip()
        if v.strip():
            card[k], current = _value(v), None
        else:
            card[k] = current = {}
    headings = {h: k for k, h in SECTIONS}
    for part in re.split(r"^## ", m.group(2), flags=re.M)[1:]:
        heading, _, body = part.partition("\n")
        card[headings.get(heading.strip(), heading.strip())] = body.strip()
    return card


def write(cards_dir: str, card: dict) -> str:
    """Redact, then write the card to a new file. Never overwrites; returns the path."""
    os.makedirs(cards_dir, exist_ok=True)
    text = redact(render(card))
    base, n = card["id"], 1
    while True:
        path = os.path.join(cards_dir, (base if n == 1 else f"{base}-{n}") + ".md")
        try:
            with open(path, "x", encoding="utf-8") as f:
                f.write(text)
            return path
        except FileExistsError:
            n += 1


def load_all(cards_dir: str) -> tuple[list[tuple[str, dict]], list[str]]:
    """Every card in cards_dir as (path, card), plus paths that could not be parsed."""
    good, bad = [], []
    try:
        names = sorted(n for n in os.listdir(cards_dir) if n.endswith(".md"))
    except FileNotFoundError:
        return good, bad
    for name in names:
        path = os.path.join(cards_dir, name)
        try:
            with open(path, encoding="utf-8") as f:
                good.append((path, parse(f.read())))
        except (OSError, UnicodeDecodeError, CardError):
            bad.append(path)
    return good, bad


def merge_update(old: dict, new: dict, today: _dt.date | None = None) -> dict:
    """An existing card updated by a later session: new text, old identity, union of sources."""
    day = (today or _dt.date.today()).isoformat()
    merged = dict(new)
    for k in ("id", "created", "project"):
        if old.get(k):
            merged[k] = old[k]
    merged["status"], merged["updated"] = "accepted", day
    merged.pop("extends", None)
    src_old, src_new = old.get("source") or {}, new.get("source") or {}
    src = {}
    for k in ("sessions", "files"):
        vals = list(src_old.get(k) or []) + [v for v in src_new.get(k) or [] if v not in (src_old.get(k) or [])]
        if vals:
            src[k] = vals
    if src_new.get("commit") or src_old.get("commit"):
        src["commit"] = src_new.get("commit") or src_old.get("commit")
    merged["source"] = src
    merged["tags"] = list(dict.fromkeys(list(old.get("tags") or []) + list(new.get("tags") or [])))
    merged["related"] = list(dict.fromkeys(list(old.get("related") or []) + list(new.get("related") or [])))
    return merged


def replace(path: str, card: dict) -> str:
    """Redact and overwrite an existing card file atomically."""
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(redact(render(card)))
    os.replace(tmp, path)
    return path

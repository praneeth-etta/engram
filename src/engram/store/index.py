"""Generate index.md: accepted cards grouped by project and by kind."""
import os

from . import cards
from .redact import redact


def _link(card: dict) -> str:
    title = str(card.get("title", "")).replace("|", "-").replace("]", ")")
    return f"[[{card.get('id', '')}|{title}]]"


def build(cards_dir: str) -> str:
    loaded, bad = cards.load_all(cards_dir)
    live = [c for _, c in loaded if c.get("status", "accepted") != "archived"]
    live.sort(key=lambda c: (str(c.get("updated", "")), str(c.get("id", ""))), reverse=True)
    archived = len(loaded) - len(live)

    out = ["# engram treasury", "",
           f"{len(live)} cards" + (f", {archived} archived" if archived else "") + ". Generated; do not edit.", ""]
    for heading, field, order in (("By project", "project", None), ("By kind", "kind", cards.KINDS)):
        groups: dict[str, list[dict]] = {}
        for c in live:
            groups.setdefault(str(c.get(field) or "unknown"), []).append(c)
        keys = [k for k in (order or ()) if k in groups] + sorted(k for k in groups if k not in (order or ()))
        out += [f"## {heading}", ""]
        for k in keys:
            out += [f"### {k}", ""]
            for c in groups[k]:
                other = c.get("kind") if field == "project" else c.get("project")
                out.append(f"- {_link(c)} · {other} · {c.get('updated', '')}")
            out.append("")
    if bad:
        out += ["## Could not read", ""] + [f"- {os.path.basename(p)}" for p in bad] + [""]
    return "\n".join(out)


def write(root: str) -> str:
    path = os.path.join(root, "index.md")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(redact(build(os.path.join(root, "cards"))))
    os.replace(tmp, path)
    return path

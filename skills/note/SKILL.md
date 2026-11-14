---
name: note
description: Capture one engram learning card from the current session, for the developer to keep. Use when the developer runs /engram:note or asks to save what was learned in this session.
argument-hint: "[what to capture]"
---

# Capture a card from this session

The card is for the **developer**, to read and learn from months later. It is not memory for the agent.

Developer's focus for this card (may be empty): $ARGUMENTS
Session id: ${CLAUDE_SESSION_ID}

## 1. Decide whether there is a card

Look back over this session. If the focus above is empty, pick the single most valuable thing. A card must pass all of these:

- Would the developer want this three months from now?
- Is it non-obvious, that is, not recoverable in a minute from the code or the docs?
- Is there a transferable pattern, not just a record of what changed?
- Is it specific enough to act on?

If nothing passes, say so in one or two sentences and stop. No card is a normal outcome.

## 2. Draft it

Pick one kind: `flow` (how a system, integration or process was put together), `gotcha` (something broke and the cause was non-obvious), `decision` (a choice between options and the reason), `technique` (a solution or optimisation worth reusing).

Write these fields:

- `title`: a short name for the pattern, not for the task.
- `in_short`: one or two sentences a developer can read in ten seconds.
- `pattern`: the transferable idea, written so it makes sense outside this project. For a `flow`, include a small Mermaid diagram in a fenced `mermaid` block.
- `instance`: how it went here: steps in order, config keys (never secret values), what was tried first and failed, and where the code lives.
- `why`: the reasoning and the alternatives rejected.
- `easy_to_miss`: what was done on the developer's behalf that they may not have registered: a library chosen, a default changed, a workaround applied. Omit if nothing.
- `tags`: a few lowercase topic words.
- `source`: `sessions` (the session id above, if it is a real id), `files` (the main files involved, relative to the repo), and `commit` (run `git rev-parse --short HEAD` if this is a git repo and the work is committed; otherwise omit).
- `project`: the name of the repository's top-level directory.

## 3. Show it and ask

Show the draft to the developer as readable Markdown, then ask whether to **save**, **edit**, or **discard**. Apply any edits and show it again. Do not write anything until they say save.

## 4. Save

Write the card as one JSON object through the engram CLI. Use a heredoc with the quoted delimiter exactly as shown, so nothing in the card is interpreted by the shell:

```bash
python3 "${CLAUDE_PLUGIN_ROOT}/src/engram/cli.py" write-card <<'ENGRAM_CARD_EOF'
{"kind": "...", "title": "...", "project": "...", "tags": ["..."], "source": {"sessions": ["..."], "files": ["..."]}, "in_short": "...", "pattern": "...", "instance": "...", "why": "...", "easy_to_miss": "..."}
ENGRAM_CARD_EOF
```

The CLI redacts secrets, writes the card, and prints its path. Tell the developer the path in one line. If it prints `error:`, fix the JSON and try again.

# engram

A Claude Code plugin that builds a personal treasury of **learning cards** from your coding sessions.

Work ships fast, and the understanding often does not come with it. You deliver a pipeline, a hard
fix, or a faster pipeline without ever holding the pattern in your head, and three months later nobody
remembers how it fits together. engram keeps the pattern: how a flow was wired, how a problem was solved, how
a process was made more efficient, and why.

The cards are for **you** to read. Nothing is injected back into Claude's sessions.

> **Status:** early development. Capture, search, background distilling, and review work. Backfill and tidy
> are planned. The plugin is not published yet; load it from a clone (see [Install](#install)).

## What a card looks like

Each card is one Markdown file with two layers: the **pattern**, written so it makes sense outside the
project (with a Mermaid diagram for flows), and the **instance**, which records how it went in this project.

```markdown
---
id: 2026-09-17-cognito-entra-sso
kind: flow
title: "SSO through an identity broker (Cognito + Entra ID)"
status: accepted
project: "acme-portal"
tags: ["auth", "sso", "saml", "oidc"]
source:
  sessions: ["…"]
  files: ["infra/cognito.tf", "app/auth/oidc.py"]
---

## In short
The app speaks OIDC to Cognito; Cognito federates to Entra ID over SAML.

## Pattern
The transferable idea, with a diagram.

## How it went here
Steps in order, config keys (never secret values), what failed first, where the code lives.

## Why
The reasoning and the alternatives rejected.

## What the agent did that is easy to miss
Things done on your behalf that you may not have registered.
```

Kinds: `flow` (how something was put together), `gotcha` (something broke for a non-obvious reason),
`decision` (a choice and its reason), `technique` (a solution worth reusing).

## How it works

```
session ends        → queued                                   (hook, no model call)
next session starts → plain code scores each queued session;   (no model call)
                      the few with signal are condensed into a digest
background worker   → a model call turns each digest into 0–3 candidate cards (auto mode, daily cap, weekly usage limit)
/engram:review      → you accept, edit, or discard each candidate
```

**Most sessions produce no card, and that is the intended outcome.** Two filters decide:

1. **The gate** (plain code, free) looks for signs of learning in the transcript: a tool error later fixed,
   you correcting the agent, infra, auth, CI or config files written, repeated attempts, dependencies added,
   long sessions. Routine sessions stop here.
2. **The distiller** (one model call per session) writes a card only if it would matter in three months, is
   not obvious from the code or the error message, carries a transferable pattern, and is specific enough to
   act on. If a card already covers the same work, it proposes an update instead of a duplicate.

Nothing enters your treasury until you accept it.

## Install

Requires Claude Code and Python 3.11+. No other dependencies.

```bash
git clone https://github.com/praneeth-etta/engram.git
claude --plugin-dir /path/to/engram
```

Until the plugin is published, every session must be started with `--plugin-dir`; a session started without
it is not seen. An alias helps:

```bash
alias claude-engram='claude --plugin-dir /path/to/engram'
```

The first session creates `~/.engram/` and does nothing else. Past sessions are never read on install.

## Commands

| Command                | What it does                                                              | Model usage                      |
| :--------------------- | :------------------------------------------------------------------------ | :------------------------------- |
| `/engram:note [what]`  | Draft a card from the current session; saved only when you say so         | the current session              |
| `/engram:review`       | Distil any pending sessions, then accept, edit, or discard each candidate | one subagent per pending session |
| `/engram:find <words>` | Search your cards                                                         | minimal                          |
| `/engram-queue`        | See the sessions engram is waiting on, distilling, or has done; skip or unskip one  | none                |
| `/engram:backfill`     | *Planned:* preview past sessions and distil the ones you pick             | after you confirm                |
| `/engram:tidy`         | *Planned:* merge duplicates, link related cards, propose pattern cards    | yes                              |

### Seeing and controlling the queue

`/engram-queue` (with a hyphen: Claude Code command names cannot hold a colon) opens a pane beside the chat
with the sessions engram has taken on, newest first:

```
engram · 2 of 5 today · 3 cards to review

This session                          when it ends
Pause at weekly usage limit           distilling
Recover worker after crash            skipped
Fix retry on 429                      waiting
Wire the queue pane                   done
```

- **waiting**: passed the gate and not distilled yet. **skipped**: you set it aside; engram will not distil
  it. **distilling**: engram is on it now. **done**: distilled in the last 7 days; its cards, if any, wait in
  `/engram:review`. Sessions the gate passed over are not listed.
- The top line shows background distils today against `daily_cap` (or `manual`) and cards to review. If the
  worker is paused at the weekly usage limit, a line under it says so.
- ↑↓ move. **Enter or ←/→** on a waiting row skips it, and on a skipped row makes it wait again: the state
  changes in place, so there is nothing to confirm. **This session** flips the same way; in auto mode it is
  the reliable moment to skip, because a session is distilled soon after the next one starts. Distilling and
  done rows cannot change; Enter says why. Esc closes.
- `/engram-queue skip` skips the session you are in, `/engram-queue skip <id>` a waiting session by id prefix
  (6 or more characters), and `/engram-queue text` prints the list as plain text.

The command costs no model usage. It needs a Claude Code that supports plugin modules (checked on 2.1.353);
without that, the rest of engram works as before.

## Daily use

1. Start sessions with the plugin loaded and work as usual.
2. engram works at **session start**: the session after your work is gated and, in auto mode, distilled in
   the background.
3. At most once a day you may see `engram: N candidate cards waiting. Run /engram:review.` This line is
   shown to you only; Claude does not see it.
4. Run `/engram:review` whenever you like. Candidates wait in `~/.engram/inbox/` and do not expire; you can
   also just open that folder and read them.
5. When you know in the moment that something is worth keeping, run `/engram:note`.

## Configuration

`~/.engram/config.toml`, created on first run:

```toml
mode = "auto"      # auto: distil in the background; manual: only in /engram:review
daily_cap = 5      # at most this many distil calls a day (auto mode)
weekly_limit_percent = 70   # auto mode stops once this % of your weekly usage is used; 100 turns it off
model = "sonnet"   # model used for distilling
ignore = []        # project names or path globs never to distil, e.g. ["client-*", "~/work/secret/**"]
```

## Where things live

| Path                               | Contents                                                                                                                                                                                                   |
| :--------------------------------- | :--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `~/.engram/cards/`                 | Accepted cards. Opens as an Obsidian vault (search, backlinks, graph).                                                                                                                                     |
| `~/.engram/inbox/`                 | Candidates awaiting review.                                                                                                                                                                                |
| `~/.engram/index.md`               | Generated list of cards by project and by kind.                                                                                                                                                            |
| `~/.engram/config.toml`            | Settings.                                                                                                                                                                                                  |
| `~/.claude/plugins/data/<plugin>/` | Working state: queue, pending digests, and logs (`gate.log.jsonl` shows why each session passed or was dropped; `worker.log.jsonl` shows each distil call and its cost; `errors.log` shows hook failures). |

Set `ENGRAM_HOME` to keep the treasury somewhere other than `~/.engram`.

## Privacy

- Everything stays on your machine. No account, no telemetry, no network calls beyond the model calls Claude
  Code already makes.
- Secrets (API keys, tokens, passwords, connection strings, private keys) are redacted before any digest or
  card is written to disk. Raw transcripts are never stored.
- A digest is sent to the model when it is distilled, just as your session was. Use `ignore` for projects
  that must never be distilled.

## Development

```bash
python3 -m unittest discover -s tests   # Python: parsing, gate, worker, CLI
claude plugin test .                    # the TypeScript module behind /engram-queue (hooks/register.tsx)
```

Tests never call a model: they put a fake `claude` on `PATH` and use temporary directories. The distil prompt
is checked by a golden set (`tests/golden/`), which does call the model and is run by hand; see
[tests/golden/README.md](tests/golden/README.md).

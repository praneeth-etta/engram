# engram

engram is a Claude Code plugin that builds a personal treasury of learning cards from a developer's coding sessions.

## The idea

Work ships fast, and the understanding often does not come with it. A developer can deliver an SSO integration, a hard fix, or a faster pipeline without ever holding the pattern in their head, and three months later nobody remembers how it fits together.

engram keeps the pattern: how a flow was wired, how a problem was solved, how a process was made more efficient, and why. The audience is the person, not the model. Nothing is injected back into a session.

## What it does

- **Notices** the few things in a session worth keeping. Most sessions produce no card, and that is the normal outcome.
- **Keeps** them as Markdown cards the developer can browse, search, and link, across all their projects.

A card has two layers: the **pattern**, written so it makes sense outside the project (with a diagram for flows), and the **instance**, which records how it went here, with files and a commit as anchors. It also notes what was done on the developer's behalf that is easy to miss.

Card kinds: `flow`, `gotcha`, `decision`, `technique`.

## How it works

1. When a session ends, a hook adds it to a queue. No model call.
2. At the next session start, plain code checks each queued session for signal (errors then recovery, corrections, infra or auth files touched, long sessions) and condenses the ones that pass.
3. Condensed sessions are distilled into candidate cards, in the background under a daily cap or on request.
4. Candidates wait in an inbox. Only cards the developer accepts enter the treasury.

Past sessions are never read on install. Backfill runs only when asked, after a preview.

## Commands

| Command | Purpose |
| :-- | :-- |
| `/engram:note` | Capture a card from the current session |
| `/engram:review` | Accept, edit, or discard candidate cards |
| `/engram:find` | Search the treasury |
| `/engram:backfill` | Preview and distil past sessions on demand |
| `/engram:tidy` | Merge duplicates, link related cards, propose pattern cards |

## Where things live

- `~/.engram/cards/`: accepted cards, one Markdown file each. Opens as an Obsidian vault.
- `~/.engram/inbox/`: candidates awaiting review.
- `~/.engram/config.toml`: mode, daily cap, ignore list.
- `${CLAUDE_PLUGIN_DATA}`: queue and working state.

## Properties the tool must keep

- Local only. No account, no telemetry, no network calls beyond the model call the user already makes.
- Hooks are fast and harmless: no model calls, and a failure inside a hook never breaks the user's session.
- Secrets are redacted before anything is written to disk.
- Model usage is bounded by the mode and the daily cap.
- Python 3.11+, standard library only.

## Status

Early development. The treasury, `/engram:note`, `/engram:find`, session queueing and gating, and `/engram:review` work. Background distilling, backfill, and tidy are not built yet; until then every session is distilled in `/engram:review`.

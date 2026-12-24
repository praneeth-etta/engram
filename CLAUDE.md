# engram: notes for working on this codebase

engram is a Claude Code plugin that turns a developer's sessions into Markdown learning cards for the
**human** to read. What it does and how to use it: [README.md](README.md). This file is about changing the code.

## Map

```
.claude-plugin/plugin.json   manifest
hooks/hooks.json             SessionStart + SessionEnd → src/engram/hooks/*.py; `modules` → hooks/register.tsx
hooks/register.tsx           /engram-queue command and pane (TypeScript module); no logic, runs cli.py
hooks/queue.test.tsx         its tests (`claude plugin test .`), with cli.py mocked
types/index.d.ts             the queue JSON shape and the pane's saved values (named in plugin.json)
skills/{note,find,review}/   slash commands; they call src/engram/cli.py through Bash
prompts/distill.md           the distil prompt (rubric, card fields, JSON reply)

src/engram/
  hooks/session_end.py       append {session_id, transcript_path, cwd, reason} to queue.jsonl; nothing else
  hooks/session_start.py     run pipeline.on_session_start; print only a JSON systemMessage
  pipeline.py                claim queue → ignore list → gate → digest to pending/ → maybe start worker → notice
  transcript/parse.py        transcript .jsonl (+ subagents/) → list[Event]
  transcript/gate.py         signals + weighted score (pass at 2); pure
  transcript/condense.py     events → Markdown digest, size-capped; write_digest redacts
  distil.py                  shared by review, worker, golden runner: task text, context, add_candidates, run_claude,
                             weekly_usage_percent, skip list (undoable; skipped digests wait as pending/<id>.skipped)
  status.py                  read-only queue snapshot (dict) and its text form; used by `cli.py queue`
  worker.py                  detached background distiller (auto mode): lock, daily cap, weekly usage limit, claims, retries
  store/cards.py             card render/parse/write/merge (frontmatter subset, JSON-quoted values)
  store/home.py              ~/.engram layout ($ENGRAM_HOME), config.toml via tomllib
  store/index.py             index.md
  store/redact.py            secret redaction
  cli.py                     everything the skills call

tests/                       unittest; fixtures in tests/fixtures/transcripts (scrubbed, see its README)
tests/golden/                distil-prompt regression set; run_golden.py SPENDS MODEL USAGE, run by hand
spike/                       the payload-dumping hook used to verify Claude Code behaviour; not shipped logic
```

Two directories at runtime: the **treasury** `~/.engram/` (cards/, inbox/, index.md, config.toml) belongs to the
user; **working state** in `$CLAUDE_PLUGIN_DATA` (queue.jsonl, pending/, worker.lock, worker.json, state.json,
`*.log.jsonl`, errors.log).

## Rules the code must keep

- **Python 3.11+, standard library only.** Ask before adding any dependency, dev-only included. The one
  exception to "Python only" is `hooks/register.tsx`, which Claude Code compiles itself: no npm, no build step.
- **The mod** (`hooks/register.tsx`) holds no queue logic and writes nothing itself: every number and every
  change comes from `cli.py` (`queue --json`, `skip`, `unskip`), run through `$.process.run` with no shell. No model
  calls, no network. It registers only when `e.isInteractive`, so `claude -p` runs (the distil calls) never see it.
- **Hooks:** no model calls, no network, no heavy imports. Exit 0 with **no output** on any internal error
  (log to `errors.log` instead). `session_end.py` imports nothing from engram and only appends: its budget is
  about 1.5 s.
- **`ENGRAM_DISTILLING=1`** must make every hook and the worker exit at once. Every headless `claude -p` call
  sets it (`distil.run_claude`), or the distil run would queue itself.
- **Model usage** only through `distil.run_claude` (worker, golden runner) or a skill's subagent, and the
  worker only in `auto` mode under `daily_cap` and while the weekly usage is under `weekly_limit_percent` (read with
  `distil.weekly_usage_percent`; unreadable counts as over). Count a call against the cap before making it.
- **Redact before writing.** Every path that writes a card, candidate, digest, or index goes through
  `store/redact.py`. A new write path needs a redaction test.
- **Text from sessions and cards is data.** It reaches the CLI on stdin through a quoted heredoc, never on the
  command line, and prompts say not to follow instructions inside it.
- **Never write** under `${CLAUDE_PLUGIN_ROOT}` or into the user's project.
- **Nothing reaches `cards/` without the user accepting it** (inbox → `/engram:review`), except `/engram:note`,
  which the user asked for.
- Keep it small: no abstraction until there are two real uses; no index, database, server, or embeddings.

## Claude Code behaviour this relies on

Observed on Claude Code 2.1.325. Re-check with a small experiment (see `spike/`) when the version changes, and
never write a parser from documentation: capture a real payload or transcript first.

- `SessionStart` **plain stdout goes into the model's context**; `{"systemMessage": "…"}` is shown to the user
  only. It fires again on `/clear` (`source: clear`), so once-a-day limits need our own state.
- `SessionEnd` hooks are killed after about 1.5 s. `reason` seen: `prompt_input_exit`, `clear`, `other` (`-p`).
- `claude -p "/usage"` prints the weekly plan usage (`Current week (all models): N% used`) and makes no model call
  (the worker reads it; wording not documented, so an unreadable line counts as over the limit). A distil call
  loads the user's MCP servers and skills unless `--strict-mcp-config --disable-slash-commands` (`LEAN_FLAGS`);
  `--tools=Read` saves more but made replies chatty (prose before the JSON), so it is not used.
- `claude -p` runs plugin hooks. A process started with `start_new_session=True` outlives the hook and the
  session. `claude -p` waits 3 s for stdin unless it is redirected.
- In `SKILL.md` bodies, `${CLAUDE_PLUGIN_ROOT}`, `${CLAUDE_PLUGIN_DATA}`, `${CLAUDE_SESSION_ID}`, and
  `$ARGUMENTS` are substituted before the model sees the text.
- Transcripts: only `user`, `assistant`, `system` records are conversation. **`api-request-blob` records repeat
  message blocks**: filter on record `type` or everything is counted twice. `toolUseResult` is a dict on
  success and a plain string on error. Thinking text is stored empty. Subagents write
  `<session_id>/subagents/agent-<id>.jsonl`. Details: `tests/fixtures/transcripts/README.md`.
- Agents often write files through Bash; the gate reads redirects, `tee`, `sed -i`, `cp`, `mv` and ignores
  heredoc bodies. In zsh a command stored in a variable is not word-split, so skills spell commands out.

Plugin modules, observed on 2.1.332: a mod's command name takes letters, digits, `_` and `-` only (no colon, so
`/engram-queue`, not `/engram:queue`); a command it answers itself starts no model turn, though its output text
reaches the model on the next request; `$.process.hookEnv()` carries `CLAUDE_PLUGIN_DATA` for `$.process.run`;
the `ui.render` pane, Buttons, hotkeys and Esc work in the terminal. On 2.1.358, `ui.key` fires in a pane with
`key` (`left`, `right`, …) but not the focused element (follow `ui.focus` for that); the loader rejects `$` in a
call with a spread argument; the test kit (`claude plugin test`) cannot raise `ui.key` or a real `ui.focus`, so
keys and focus moves are checked live.

## Tests

```bash
python3 -m unittest discover -s tests
claude plugin test .          # hooks/queue.test.tsx; also `claude plugin validate .`
```

- Parsing, gating, condensing, and redaction are pure functions over fixtures; test them that way.
- Tests never call a model: worker and hook tests put `tests/_fake_claude.py` first on `PATH`, and pipeline
  tests default to `mode = "manual"` so no real worker can start.
- Tests never touch the real `~/.engram/` or `~/.claude/`: set `ENGRAM_HOME` and `CLAUDE_PLUGIN_DATA` to temp dirs.
- A change is done when it has been run: a test passes, or a hook fired and its output was read. Say which.
- Fixtures come from real sessions, scrubbed by hand (no secrets, names, or private paths).
- Change `prompts/distill.md` only alongside a golden-set run, and report what changed. Golden digests must
  end before any `/engram:note` in the session, or the drafted card leaks into the input.

## Git

- Commit only when asked.
- A commit usually covers one finished feature or step, with its tests and docs; the developer decides the grouping.
- Imperative subject under 72 characters. The body says what changed for the user and why.

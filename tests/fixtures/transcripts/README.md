# Transcript fixtures

Real Claude Code 2.1.325 transcripts (`~/.claude/projects/<dir>/<session_id>.jsonl`), scrubbed by hand
before being added here. Each folder keeps the real on-disk layout, including `subagents/`.

| Folder | What it exercises |
| :-- | :-- |
| `error_recovery/` | A plain question, then a Bash tool error (`is_error: true`) followed by a recovery. |
| `skill_note_find/` | A Python error then a fix, then `/engram:note` and `/engram:find` skill invocations: command wrappers, injected skill text, heredoc CLI calls. |
| `headless_subagent/` | A `claude -p` run whose skill spawns a subagent; the subagent transcript is under `<session_id>/subagents/`. |

## Scrubbing

- Conversation records (`user`, `assistant`, `system`) keep only: `type`, `uuid`, `parentUuid`, `timestamp`,
  `isMeta`, `isSidechain`, `sessionId`, `cwd`, `gitBranch`, `version`, `entrypoint`, `message` (`role`,
  `content`, `model`), `toolUseResult`, `subtype`, `durationMs`, `agentId`, `promptId`. Thinking signatures and
  `tool_use.caller` were dropped.
- Bookkeeping records are reduced to a stub `{"type": ..., "sessionId": ..., "_scrubbed": true}`
  (attachments keep their `attachment.type`). They exist only so the parser is tested on skipping them.
- One `api-request-blob` record per file is kept, holding a copy of a real content block. Real blobs repeat
  message blocks, and a parser that does not filter on record `type` would double-count them.
- Paths rewritten: the session directory to `/work`, the plugin directory to `/plugins/engram`, the home
  directory to `/home/dev`. Account, organisation, email, and connector details were removed with the
  bookkeeping records. Checked with a deny-list grep and by reading every conversation record.

## Shape (as observed; see HANDOFF.md section 12)

- `user.message.content` is a string (typed prompt; slash-command wrapper `<command-name>…`; `isMeta` text) or a
  list of blocks: `tool_result` (`tool_use_id`, `content` string or list of `text` blocks, `is_error`) or `text`
  (injected skill body, starts with `Base directory for this skill:`).
- `user.toolUseResult`: dict on success, plain string (`"Error: …"`) on error.
- `assistant.message.content`: `text`, `tool_use` (`id`, `name`, `input`), `thinking` (text always empty).
- `system`: `subtype: turn_duration`, no content.

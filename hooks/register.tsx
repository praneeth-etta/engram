// engram's queue view: /engram-queue opens a pane listing the sessions engram has taken on, one line each:
// waiting, skipped, distilling or done. Enter on a waiting row (or on "This session") skips it, and on a
// skipped row undoes that: the state flips in place, with nothing to confirm because it can be flipped back.
// It holds no queue logic of its own: every row and every skip comes from src/engram/cli.py, so Python
// stays the only code that reads or changes the working folder. No model calls, no network.
import { atom, read, update } from 'claude-code'
import type { EngineInterface, Register } from 'claude-code'

import type { QueueRow, QueueSnapshot } from '../types'

const PANE = 'engram-queue'
// Command names take letters, digits, _ and - only: no colon, so not engram:queue like the skills.
const COMMAND = 'engram-queue'
const STATE_WIDTH = 14

// Change a tag when what its atom holds changes: it declines what an earlier version stored.
// The JSON text of `cli.py queue --json`, or '' before the first load.
const snapshot = atom({ plugin: 'engram', key: 'snapshot' } as const, '', { shape: 'snapshot-3' })
// One line under the header: what the last action did, or why it could not.
const note = atom({ plugin: 'engram', key: 'note' } as const, '', { shape: 'note-1' })
// The key of the row the focus ring is on, so ←/→ act on that row: '' before the ring moves (the first row,
// which takes it on open), NOT_A_ROW when it is on one of the engine's own stops, such as the close mark.
const NOT_A_ROW = '-'
const focused = atom({ plugin: 'engram', key: 'focused' } as const, '', { shape: 'focused-1' })

// The CLI, run without a shell and with the plugin's data folder in its environment.
async function cli($: EngineInterface, args: string[]) {
  const env = await $.process.hookEnv()

  return $.process.run(['python3', `${$.plugin.root}/src/engram/cli.py`, ...args], { env })
}

const firstLine = (text: string) => text.trim().split('\n')[0] ?? ''
const message = (err: unknown) => (err instanceof Error ? err.message : String(err))

// Reload the list into the pane's state. A failure becomes the note, never an exception.
async function load($: EngineInterface) {
  try {
    const r = await cli($, ['queue', '--json', '--session', await $.session.id()])
    if (r.exitCode !== 0) throw new Error(firstLine(r.stderr || r.stdout) || `exit ${r.exitCode}`)
    const snap = JSON.parse(r.stdout) as QueueSnapshot
    if (!Array.isArray(snap.rows)) throw new Error('unexpected output')
    await update($, snapshot, () => r.stdout.trim())
  } catch (err) {
    await update($, snapshot, () => '')
    await update($, note, () => `Could not read the queue: ${message(err)}`)
  }
}

// Run `skip` or `unskip` and say what the CLI said; ok is false when it refused.
async function change($: EngineInterface, verb: 'skip' | 'unskip', args: string[]) {
  try {
    const r = await cli($, [verb, ...args])
    return { ok: r.exitCode === 0, text: firstLine(r.stdout || r.stderr) || `${verb} exited ${r.exitCode}` }
  } catch (err) {
    return { ok: false, text: `Could not ${verb}: ${message(err)}` }
  }
}
const skip = async ($: EngineInterface, args: string[]) => (await change($, 'skip', args)).text

// Enter on a row flips waiting and skipped in place; other rows say why they cannot change.
async function choose($: EngineInterface, row: QueueRow | 'this', title: string, state: string) {
  if (state === 'distilling') {
    return update($, note, () => `"${title}" is being distilled right now and cannot be skipped.`)
  }
  if (state === 'done') {
    const cards = row === 'this' ? 0 : row.cards ?? 0
    return update($, note, () => cards
      ? `"${title}" is done: ${cards} card${cards === 1 ? '' : 's'} in your inbox. Run /engram:review.`
      : `"${title}" is done: nothing in it was worth a card.`)
  }
  const args = row === 'this' ? ['--session', await $.session.id()] : [row.id]
  const r = await change($, state === 'skipped' ? 'unskip' : 'skip', args)
  await update($, note, () => (r.ok ? '' : r.text))   // the row's new state says it; only a refusal needs words
  await load($)
}

// The row a key names ('row-this' or 'row-<id>'; '' for the first row), with what `choose` needs.
function target(snap: QueueSnapshot, key: string): [QueueRow | 'this', string, string] | null {
  const me = snap.this_session
  if ((key === 'row-this' || key === '') && me) return ['this', 'This session', me.state]
  const r = key === '' ? snap.rows[0] : snap.rows.find(x => `row-${x.id}` === key)
  return r ? [r, r.title || '(no title)', r.state] : null
}

// What each form of the command does. Throws only on something unexpected; the hook turns that into text.
async function run($: EngineInterface, arg: string) {
  if (arg === 'text') {
    const r = await cli($, ['queue', '--session', await $.session.id()])

    return { text: r.stdout.trim() || firstLine(r.stderr) }
  }
  if (arg === 'skip') {
    return { text: await skip($, ['--session', await $.session.id()]) }
  }
  if (arg.startsWith('skip ')) {
    return { text: await skip($, [arg.slice(5).trim()]) }
  }
  await update($, note, () => '')
  await update($, focused, () => '')
  await load($)
  await $.ui.open({ id: PANE, title: 'engram queue', focus: true, closeOnEscape: true })

  return { text: 'engram queue opened.' }
}

// Cut or pad to exactly n characters, so the state column lines up.
const fit = (text: string, n: number) => (text.length > n ? `${text.slice(0, Math.max(n - 1, 0))}…` : text.padEnd(n))

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    // Not in `claude -p`: the distil calls load this plugin too, and must not see a command.
    if (e.isInteractive) {
      try {
        await $.command.register({
          name: COMMAND,
          description: "Show the sessions engram is working on; skip one",
          argumentHint: '[text | skip [id]]',
        })
      } catch (err) {
        // The queue view is a convenience; the hooks work without it. Say why in the debug log (claude --debug).
        $.ui.log(`engram: could not register /${COMMAND}: ${message(err)}`, { to: 'debug' })
      }
    }

    return next(e)
  })

  on('command.run', { command: COMMAND }, async ($, e) => {
    try {
      return await run($, e.args.trim())
    } catch (err) {
      return { text: `engram queue failed: ${message(err)}` }
    }
  })

  // ←/→ do what Enter does, on the row the focus ring is on. Other keys go on as usual.
  on('ui.focus', { requestId: PANE }, async ($, e, next) => {
    await update($, focused, () => (e.element?.startsWith('row-') ? e.element : NOT_A_ROW))

    return next(e)
  })
  on('ui.key', { component: 'Pane', requestId: PANE }, async ($, e, next) => {
    if (e.key !== 'left' && e.key !== 'right') return next(e)
    const raw = await read($, snapshot)
    const key = await read($, focused)
    const row = raw && key !== NOT_A_ROW ? target(JSON.parse(raw) as QueueSnapshot, key) : null
    // Answer the key now and flip in the background: a key hook unanswered in 50 ms lets the key go on to the
    // engine, and the flip runs two Python processes. The note says it if the flip fails.
    if (row) {
      void choose($, row[0], row[1], row[2]).catch(err => update($, note, () => `Could not change it: ${message(err)}`))
    }

    return {}
  })

  on('ui.render', { component: 'Pane', requestId: PANE }, async ($, e) => {
    const { Box, Text, Button } = $.ui.resolve(e)
    const raw = await read($, snapshot)
    const said = await read($, note)
    let snap: QueueSnapshot | null = null
    try {
      snap = raw ? (JSON.parse(raw) as QueueSnapshot) : null
    } catch {
      snap = null
    }
    const titleWidth = Math.max((e.props.bodyColumns ?? 80) - STATE_WIDTH - 4, 16)
    const row = (key: string, title: string, state: string, onPress: () => unknown, first: boolean) => (
      <Button key={key} plain {...(state === 'skipped' ? { dimColor: true } : {})} {...(first ? { autoFocus: true as const } : {})} onPress={onPress}>
        {`${fit(title, titleWidth)}  ${state}`}
      </Button>
    )

    const rows = snap
      ? [
        ...(snap.this_session
          ? [row('row-this', 'This session', snap.this_session.state,
            () => choose($, 'this', 'This session', snap!.this_session!.state), true)]
          : []),
        ...snap.rows.map((r, i) => {
          const title = r.title || '(no title)'
          return row(`row-${r.id}`, title, r.state, () => choose($, r, title, r.state), i === 0 && !snap!.this_session)
        }),
      ]
      : []

    return (
      <Box flexDirection="column">
        {snap && <Text bold>{snap.header}</Text>}
        {snap?.alert && <Text color="warning">{snap.alert}</Text>}
        {said !== '' && <Text dimColor>{said}</Text>}
        <Box flexDirection="column" marginTop={1}>
          {snap
            ? rows.length ? rows : <Text dimColor>Nothing waiting, and nothing distilled in the last week.</Text>
            : <Text dimColor>No queue loaded.</Text>}
        </Box>
        <Text color="subtle">↑↓ move · Enter or ←/→ skip or unskip · Esc close</Text>
      </Box>
    )
  })
}

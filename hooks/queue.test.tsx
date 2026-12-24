import { expect, test } from 'claude-code/testing'

const PANE = {
  plugin: 'engram',
  component: 'Pane',
  requestId: 'engram-queue',
  props: { title: 'engram queue', isFocused: false, bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 20 }, view: {} },
} as const

const ROW = { project: 'demo', t: 1, when: 'today 10:00' }
const SNAPSHOT = {
  header: 'engram · 2 of 5 today · 3 cards to review',
  alert: null as string | null,
  this_session: { id: 'sess-1234-5678', skipped: false, state: 'when it ends' },
  rows: [
    { ...ROW, id: 'busy00000000', state: 'distilling', title: 'Pause at the weekly limit' },
    { ...ROW, id: 'abcdef123456', state: 'waiting', title: 'Recover worker after crash' },
    { ...ROW, id: 'zzzzzz000000', state: 'waiting', title: '' },
    { ...ROW, id: 'done00000000', state: 'done', title: 'Wire the queue pane', cards: 2 },
    { ...ROW, id: 'done11111111', state: 'done', title: 'Fix typo', cards: 0 },
  ],
}

type Call = { args: string[]; env: Record<string, string> | undefined; file: string }

// Stands for the engine under the plugin: a fake cli.py behind `process.run`, and the person's answer to `ui.ask`.
function setUp(on: any, answer: (args: string[]) => { exitCode: number; stdout: string; stderr: string }, says = 'Skip') {
  const calls: Call[] = []
  const asked: string[] = []
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_DATA: '/data/engram' } }))
  on('process.run', (_: unknown, e: { argv: string[]; init?: { env?: Record<string, string> } }) => {
    calls.push({ args: e.argv.slice(2), env: e.init?.env, file: e.argv[1] })

    return { value: answer(e.argv.slice(2)) }
  })
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('session.id', () => ({ value: 'sess-1234-5678' }))
  // $.ui.ask is raised as a tool.call of AskUserQuestion; the person's pick is the answer to its question.
  on('tool.call', (_: unknown, e: { tool: string; questions: { question: string }[] }) => {
    const question = e.questions[0].question
    asked.push(question)

    return { result: { answers: { [question]: says } } }
  })

  return { calls, asked }
}

const ok = (stdout: string) => ({ exitCode: 0, stdout, stderr: '' })
const queue = (snap: object) => (args: string[]) => ok(args[0] === 'queue' ? JSON.stringify(snap) : '')

test('the pane shows the header, this session and one line per session', async ($, on) => {
  setUp(on, queue({ ...SNAPSHOT, alert: 'Paused: weekly usage is at 72%, the limit is 70% (weekly_limit_percent).' }))
  await $.command.run({ command: 'engram-queue', args: '' })

  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...PANE, surface })
    expect(await ui.find({ type: 'Text', text: /^engram · 2 of 5 today · 3 cards to review$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /Paused: weekly usage is at 72%/ })).toBeTruthy()
    expect(await ui.find({ type: 'Button', text: /^This session +when it ends$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Button', text: /^Pause at the weekly limit +distilling$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Button', text: /^Recover worker after crash +waiting$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Button', text: /^\(no title\) +waiting$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Button', text: /^Wire the queue pane +done$/ })).toBeTruthy()
    expect(await ui.find({ type: 'Text', text: /Enter or ←\/→ skip or unskip/ })).toBeTruthy()
    await ui.unmount()
  }
})

test('the state column lines up and long titles are cut to the pane', async ($, on) => {
  const long = 'A very long session title that goes on and on well past the width of a narrow pane'
  setUp(on, queue({ ...SNAPSHOT, rows: [{ ...ROW, id: 'long00000000', state: 'waiting', title: long }] }))
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal', props: { ...PANE.props, bodyColumns: 60 } })
  const a = await ui.find({ type: 'Button', text: /waiting$/ })
  const b = await ui.find({ type: 'Button', text: /^This session/ })
  expect(String(a?.text).indexOf('waiting')).toBe(String(b?.text).indexOf('when it ends'))   // states start in one column
  expect(String(a?.text).indexOf('waiting')).toBe(60 - 14 - 4 + 2)                            // title cut to the pane
  expect(String(a?.text)).toContain('…')
  await ui.unmount()
})

// A fake cli.py that remembers skips, so a skip and an unskip can be followed through the pane.
function flipping() {
  const skipped = new Set<string>()
  let me = false
  const answer = (args: string[]) => {
    const [verb, ...rest] = args
    if (verb === 'skip' || verb === 'unskip') {
      if (rest[0] === '--session') me = verb === 'skip'
      else if (rest[0] === 'busy00000000') return { exitCode: 2, stdout: 'error: busy00000000 is being distilled right now and cannot be stopped\n', stderr: '' }
      else if (verb === 'skip') skipped.add(rest[0])
      else skipped.delete(rest[0])

      return ok(`${verb === 'skip' ? 'skipped' : 'waiting'}: ${rest.at(-1)}\n`)
    }
    const rows = SNAPSHOT.rows.map(r => (skipped.has(r.id) ? { ...r, state: 'skipped' } : r))
    const this_session = { ...SNAPSHOT.this_session, skipped: me, state: me ? 'skipped' : 'when it ends' }

    return ok(JSON.stringify({ ...SNAPSHOT, rows, this_session }))
  }

  return answer
}

test('Enter flips a waiting row to skipped and back, in place and without a dialog', async ($, on) => {
  const { calls, asked } = setUp(on, flipping())
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })

  await ui.press({ key: 'row-abcdef123456' })
  expect(calls.map(c => c.args)).toContainEqual(['skip', 'abcdef123456'])
  expect(calls.at(-1)?.args).toEqual(['queue', '--json', '--session', 'sess-1234-5678'])   // reloaded
  expect(await ui.find({ type: 'Button', text: /^Recover worker after crash +skipped$/ })).toBeTruthy()

  await ui.press({ key: 'row-abcdef123456' })
  expect(calls.map(c => c.args)).toContainEqual(['unskip', 'abcdef123456'])
  expect(await ui.find({ type: 'Button', text: /^Recover worker after crash +waiting$/ })).toBeTruthy()
  expect(asked).toEqual([])                                   // nothing to confirm: it can be flipped back
  await ui.unmount()
})

test('Enter flips this session by its whole id', async ($, on) => {
  const { calls } = setUp(on, flipping())
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'row-this' })
  expect(calls.map(c => c.args)).toContainEqual(['skip', '--session', 'sess-1234-5678'])
  expect(await ui.find({ type: 'Button', text: /^This session +skipped$/ })).toBeTruthy()
  await ui.press({ key: 'row-this' })
  expect(calls.map(c => c.args)).toContainEqual(['unskip', '--session', 'sess-1234-5678'])
  expect(await ui.find({ type: 'Button', text: /^This session +when it ends$/ })).toBeTruthy()
  await ui.unmount()
})

test('distilling and done rows say why they cannot change, and change nothing', async ($, on) => {
  const { calls } = setUp(on, flipping())
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'row-busy00000000' })
  expect(await ui.find({ type: 'Text', text: /is being distilled right now and cannot be skipped/ })).toBeTruthy()
  await ui.press({ key: 'row-done00000000' })
  expect(await ui.find({ type: 'Text', text: /is done: 2 cards in your inbox\. Run \/engram:review\./ })).toBeTruthy()
  await ui.press({ key: 'row-done11111111' })
  expect(await ui.find({ type: 'Text', text: /is done: nothing in it was worth a card/ })).toBeTruthy()
  expect(calls.filter(c => c.args[0] === 'skip' || c.args[0] === 'unskip')).toEqual([])
  await ui.unmount()
})

test('a refusal from the CLI is shown', async ($, on) => {
  // The worker claimed it between the last reload and the press: the pane still says waiting.
  setUp(on, (() => {
    const answer = flipping()
    return (args: string[]) => (args[0] === 'queue'
      ? ok(JSON.stringify({ ...SNAPSHOT, rows: [{ ...SNAPSHOT.rows[0], state: 'waiting' }] }))
      : answer(args))
  })())
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  await ui.press({ key: 'row-busy00000000' })
  expect(await ui.find({ type: 'Text', text: /being distilled right now and cannot be stopped/ })).toBeTruthy()
  await ui.unmount()
})

test('an empty list says so', async ($, on) => {
  setUp(on, queue({ ...SNAPSHOT, this_session: null, rows: [] }))
  await $.command.run({ command: 'engram-queue', args: '' })
  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Nothing waiting, and nothing distilled in the last week/ })).toBeTruthy()
  await ui.unmount()
})

test('the CLI is run without a shell, with the data folder in its environment', async ($, on) => {
  const { calls } = setUp(on, queue(SNAPSHOT))
  await $.command.run({ command: 'engram-queue', args: '' })

  expect(calls[0].args).toEqual(['queue', '--json', '--session', 'sess-1234-5678'])
  expect(calls[0].file.endsWith('/src/engram/cli.py')).toBe(true)
  expect(calls[0].env).toEqual({ CLAUDE_PLUGIN_DATA: '/data/engram' })
})

test('the command forms: text, skip this session, skip by prefix', async ($, on) => {
  const { calls } = setUp(on, args => {
    if (args[0] === 'queue' && args[1] === '--json') return ok(JSON.stringify(SNAPSHOT))
    if (args[0] === 'queue') return ok(`plain text for ${args.slice(1).join(' ')}\n`)
    if (args[0] === 'skip' && args[1] === '--session') return ok('skipped: sess-1234-5678 (it will not be queued when it ends)\n')

    return ok('skipped: abcdef123456 (digest removed)\n')
  })

  expect((await $.command.run({ command: 'engram-queue', args: 'text' })).text).toBe('plain text for --session sess-1234-5678')
  expect((await $.command.run({ command: 'engram-queue', args: 'skip' })).text).toContain('will not be queued')
  expect(calls.at(-1)?.args).toEqual(['skip', '--session', 'sess-1234-5678'])
  expect((await $.command.run({ command: 'engram-queue', args: 'skip abcdef' })).text).toContain('digest removed')
  expect(calls.map(c => c.args)).toContainEqual(['skip', 'abcdef'])
})

test('the command is registered in an interactive session only', async ($, on) => {
  const registered: string[] = []
  on('command.register', (_: unknown, e: { name: string }) => {
    registered.push(e.name)

    return { value: { command: e.name } }
  })
  on('session.start', (_: unknown, e: { cwd: string }) => ({ cwd: e.cwd }))

  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: false })
  expect(registered).toEqual([])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  expect(registered).toEqual(['engram-queue'])
})

test('a CLI that fails becomes a note, not an error', async ($, on) => {
  setUp(on, () => ({ exitCode: 1, stdout: '', stderr: 'error: no data directory; pass --data\n' }))
  const opened = await $.command.run({ command: 'engram-queue', args: '' })
  expect(opened.text).toBe('engram queue opened.')

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect(await ui.find({ type: 'Text', text: /Could not read the queue: error: no data directory/ })).toBeTruthy()
  expect(await ui.find({ type: 'Text', text: /No queue loaded/ })).toBeTruthy()
  await ui.unmount()
})

test('a process that cannot start gives text, not an exception', async ($, on) => {
  on('process.hookEnv', () => ({ value: { CLAUDE_PLUGIN_DATA: '/d' } }))
  on('process.run', () => ({ deny: 'no python3' }))

  const shown = await $.command.run({ command: 'engram-queue', args: 'text' })
  expect(shown.text).toMatch(/engram queue failed/)
})

// What `src/engram/cli.py queue --json` returns (see src/engram/status.py), and the pane's saved values.
export type QueueRow = {
  id: string
  state: 'waiting' | 'skipped' | 'distilling' | 'done'
  title: string
  project: string
  t: number | null
  when: string
  cards?: number
}

export type QueueSnapshot = {
  header: string
  alert: string | null
  this_session: { id: string; skipped: boolean; state: string } | null
  rows: QueueRow[]
}

declare module 'claude-code' {
  interface PluginState {
    engram: { snapshot: Shaped<string>; note: Shaped<string>; focused: Shaped<string> }
  }
}

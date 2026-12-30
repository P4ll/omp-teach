import { execFile } from 'node:child_process'
import { createServer, type Server, type Socket } from 'node:net'
import type { ExtensionContext } from '@oh-my-pi/pi-coding-agent'

export type EditActivity = { log(text: string): void; position(file: string): void; close(): void }

function activityLine(text: string) {
  return text.slice(0, 240).replace(/[\p{C}\p{Zl}\p{Zp}]/gu, ' ')
}

export function editActivity(ctx: ExtensionContext, dir: string, file: string): EditActivity {
  const title = 'Teach · Работа агента'
  let location = activityLine(`Текущий файл: ${file}`)
  const lines: string[] = []
  const terminal = process.env.ORCA_TERMINAL_HANDLE
  let viewer: Socket | undefined
  let server: Server | undefined
  let closed = false
  const updateWidget = () => {
    const visible = !closed && (!viewer || viewer.destroyed)
    ctx.ui.setWidget('teach-edit', visible ? [title, location, ...lines.slice(-5)] : undefined)
  }
  function showLine(line: string) {
    if (!viewer || viewer.destroyed) updateWidget()
    else if (viewer.writableLength < 64 * 1024) viewer.write(line + '\n')
  }
  if (terminal) {
    const path = dir + '/activity'
    server = createServer(client => {
      if (closed || viewer) return client.destroy()
      viewer = client
      client.on('error', () => client.destroy())
      client.on('close', () => { if (!closed) updateWidget() })
      client.write([title, location, ...lines, ''].join('\n'))
      updateWidget()
    })
    // The OMP widget is already showing progress if Orca is unavailable.
    server.on('error', () => {})
    server.listen(path, () => {
      if (closed) return
      execFile(process.env.ORCA_CLI_COMMAND || 'orca', [
        'terminal', 'split', '--environment', 'local', '--terminal', terminal, '--direction', 'vertical',
        '--command', `exec /usr/bin/nc -d -U ${path}`,
      ], { timeout: 8000 }, () => {})
    })
  }
  return {
    log(text: string) {
      // Never forward control sequences, tool payloads, or unbounded output to a terminal.
      const line = activityLine(text)
      if (lines.length === 32) lines.shift()
      lines.push(line)
      showLine(line)
    },
    position(file: string) {
      const next = activityLine(`Текущий файл: ${file}`)
      if (next === location) return
      location = next
      showLine(location)
    },
    close() {
      closed = true
      server?.close()
      viewer?.end()
      updateWidget()
    },
  }
}


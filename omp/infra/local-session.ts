import { createHash, randomBytes } from 'node:crypto'
import { lstatSync, mkdirSync, realpathSync, unlinkSync } from 'node:fs'
import { createServer, type Socket } from 'node:net'
import { join, relative } from 'node:path'
import { source } from './source'

export type Selection = { file: string; first: number; last: number; visual: boolean }
export type LaunchReply = (message: { pending: true } | { socket: string } | { error: string }) => void
export type LaunchSelection = (selection: Selection, reply: LaunchReply, client: Socket) => void

function selectionMessage(root: string, client: Socket, line: string, launch: LaunchSelection) {
  const reply: LaunchReply = message => {
    const data = JSON.stringify(message) + '\n'
    if ('pending' in message) client.write(data)
    else client.end(data)
  }
  try {
    const msg = JSON.parse(line)
    if (msg.root !== root) return reply({ error: 'Сессия OMP относится к другому проекту.' })
    if (msg.type === 'probe') return client.end(JSON.stringify({ pid: process.pid }) + '\n')
    if (msg.type !== 'launch' || typeof msg.file !== 'string' || typeof msg.visual !== 'boolean' ||
        !Number.isSafeInteger(msg.first) || !Number.isSafeInteger(msg.last) || msg.first < 1 || msg.last < msg.first) throw Error()
    const file = relative(root, realpathSync(msg.file))
    if (msg.last > source(root, file).length) throw Error()
    client.setTimeout(0)
    launch({ file, visual: msg.visual, first: msg.first, last: msg.last }, reply, client)
  } catch { reply({ error: 'Нужен сохранённый текстовый файл внутри проекта.' }) }
}

function acceptSelection(root: string, client: Socket, launch: LaunchSelection) {
  client.on('error', () => client.destroy())
  client.setTimeout(2500, () => client.destroy())
  client.setEncoding('utf8')
  let input = ''
  function read(data: string) {
    input += data
    if (input.length > 8192) return client.destroy()
    const end = input.indexOf('\n')
    if (end < 0) return
    client.off('data', read)
    selectionMessage(root, client, input.slice(0, end), launch)
  }
  client.on('data', read)
}

export function advertise(root: string, launch: LaunchSelection) {
  const uid = process.getuid?.()
  if (uid === undefined) return
  const dir = process.env.OMP_TEACH_RUNTIME || `/tmp/omp-teach-sessions-${uid}`
  try {
    mkdirSync(dir, { mode: 0o700, recursive: true })
    const stat = lstatSync(dir)
    if (!stat.isDirectory() || stat.uid !== uid || (stat.mode & 0o777) !== 0o700) return
  } catch { return }
  const project = createHash('sha256').update(root).digest('hex').slice(0, 20)
  const path = join(dir, `${project}-${process.pid}-${randomBytes(3).toString('hex')}`)
  const clients = new Set<Socket>()
  let stopped = false
  const server = createServer(client => {
    if (stopped) return client.destroy()
    clients.add(client)
    client.on('close', () => clients.delete(client))
    acceptSelection(root, client, launch)
  })
  server.on('error', () => {})
  server.listen(path)
  return () => {
    stopped = true
    for (const client of clients) client.destroy()
    server.close()
    try { unlinkSync(path) } catch { /* Node may have removed the socket on close. */ }
  }
}

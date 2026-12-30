import { mkdtempSync, rmSync } from 'node:fs'
import { createServer, type Server, type Socket } from 'node:net'
import { createInterface } from 'node:readline'
import type { ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { LaunchReply } from './local-session'
import { editorCommand, launchEditor } from './neovim'

type PanelRequest = { frame: number; index: number; request: number; question: string }
export type QuestionRequest = PanelRequest & { type: 'question' | 'dive'; first: number; preset?: boolean }
export type EditRequest = PanelRequest & { type: 'edit' }
export type PanelMessage = (QuestionRequest | EditRequest | { type: 'position'; frame: number; index: number } |
  { type: 'cancel_edit'; request: number } | { type: 'ready' | 'stop' }) & { id: string }

type PanelHandler = {
  hello(): object
  receive(message: PanelMessage): void
  close(cancel?: boolean): void
  malformedMessage(): void
}

export class PanelChannel {
  readonly dir = mkdtempSync('/tmp/omp-teach-')
  readonly id = crypto.randomUUID()
  readonly #socket = this.dir + '/ui'
  readonly #ready = Promise.withResolvers<string>()
  readonly opened = this.#ready.promise
  #server: Server
  #cancelTimer?: () => void
  #peer?: Socket
  #connected = false
  #stopped = false

  constructor(private readonly ctx: ExtensionContext, private readonly handler: PanelHandler) {
    this.#server = createServer(client => this.accept(client))
    this.#server.on('error', err => {
      this.#ready.resolve(`Ошибка локального канала: ${err.message}`)
      this.handler.close()
    })
    this.resetTimer()
  }

  get connected() { return this.#connected }

  listen(root: string, reply?: LaunchReply) {
    this.#server.listen(this.#socket, async () => {
      if (this.#stopped) return
      if (reply) return reply({ socket: this.#socket })
      try { await launchEditor(root, this.#socket, () => this.#stopped, () => this.fallback()) }
      catch { this.fallback() }
    })
  }

  send(data: object) {
    this.#peer?.write(JSON.stringify({ id: this.id, ...data }) + '\n')
  }

  close() {
    this.#stopped = true
    this.clearTimer()
    this.#ready.resolve('Разбор закрыт. Не открывай его заново.')
    this.#peer?.end()
    this.#server.close()
    rmSync(this.dir, { recursive: true, force: true })
  }

  private clearTimer() {
    this.#cancelTimer?.()
    this.#cancelTimer = undefined
  }

  private resetTimer() {
    this.clearTimer()
    const timer = this.ctx.setTimeout(() => this.fallback(), 6000)
    this.#cancelTimer = () => this.ctx.clearTimer(timer)
  }

  private fallback() {
    if (this.#connected || this.#stopped) return
    const stale = this.#peer
    this.#peer = undefined
    stale?.destroy()
    this.#ready.resolve(`Команда подключения к готовому разбору:\n${editorCommand(this.#socket)}`)
  }

  private accept(client: Socket) {
    if (this.#peer || this.#stopped) return client.destroy()
    this.#peer = client
    this.resetTimer()
    const disconnect = () => {
      if (client !== this.#peer || this.#stopped) return
      if (this.#connected) this.handler.close(true)
      else this.fallback()
    }
    client.on('error', disconnect)
    client.on('close', disconnect)
    createInterface({ input: client }).on('line', line => this.receive(client, line))
    this.send(this.handler.hello())
  }

  private receive(client: Socket, line: string) {
    if (this.#stopped || client !== this.#peer) return
    try {
      const msg: PanelMessage = JSON.parse(line)
      if (msg.id !== this.id) return
      if (msg.type === 'ready') {
        this.#connected = true
        this.clearTimer()
        this.#ready.resolve('Разбор открыт в Neovim.')
      } else if (this.#connected) {
        this.handler.receive(msg)
      }
    } catch { this.handler.malformedMessage() }
  }
}

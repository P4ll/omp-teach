import { realpathSync } from 'node:fs'
import type { Socket } from 'node:net'
import type { AgentEndEvent, ExtensionAPI, ExtensionContext, InputEvent, MessageStartEvent } from '@oh-my-pi/pi-coding-agent'
import { prepareReview, reviewBase, reviewDiff, type Review } from '../infra/git-review'
import { advertise, type LaunchReply, type Selection } from '../infra/local-session'
import { providerError } from '../infra/omp-messages'
import type { Fragment } from '../lesson/route'
import { SourcePins } from '../lesson/verification'
import { Lessons } from './lessons'

export class TeachTurns {
  readonly pins = new SourcePins()
  readonly #cancelled = new Set<string>()
  readonly lessons: Lessons
  kind?: 'route' | 'panel'
  #published = false
  #base?: string
  #review?: Review
  #compared = false
  #launch?: { key: string; reply: LaunchReply }
  #launchTurn?: string
  #unadvertise?: () => void

  constructor(private readonly pi: ExtensionAPI) {
    this.lessons = new Lessons(pi, this.#cancelled)
  }

  get published() { return this.#published }
  get activeReview() {
    return this.kind === 'route' ? this.#review : this.kind === 'panel' ? this.lessons.current?.review : undefined
  }
  get requiresReview() { return this.kind === 'route' && this.#base !== undefined }

  reviewForStart() {
    const git = this.activeReview
    if (this.requiresReview && (!git || !this.#compared)) throw Error('Сначала вызови teach_git с путём проверяемого файла.')
    return git
  }

  async compare(ctx: ExtensionContext, file: string | undefined, signal?: AbortSignal) {
    const existing = this.activeReview
    if (ctx.agent.kind !== 'main' || signal?.aborted || (!existing && !(this.kind === 'route' && this.#base))) {
      throw Error('Укажите базовую ветку в /skill:teach.')
    }
    const root = realpathSync(ctx.cwd)
    const git = existing ?? (this.#review = await prepareReview(root, this.#base!))
    const diff = await reviewDiff(root, git, file, file === undefined)
    if (file && diff) this.#compared = true
    return `База: ${git.base} (общий предок ${git.fork}); HEAD: ${git.head}. ${git.dirty ? 'Незакоммиченные изменения исключены.' : 'Только коммиты.'}\n${diff || 'В этом пути изменений нет.'}`
  }

  publish(ctx: ExtensionContext, root: string, topic: string, steps: Fragment[], review?: Review, more?: boolean) {
    if (this.kind !== 'route' || this.#published) throw Error('Запрос уже завершён или маршрут открыт.')
    const reply = this.#launch?.key === this.#launchTurn ? this.#launch?.reply : undefined
    if (reply) this.#launch = undefined
    const active = this.lessons.open(ctx, root, { topic, frames: [{ steps, index: 1 }], review }, { preparing: true, loading: more, reply })
    this.#published = true
    return active
  }

  advertise(ctx: ExtensionContext) {
    if (ctx.agent.kind !== 'main') return
    this.#unadvertise?.()
    this.#unadvertise = advertise(realpathSync(ctx.cwd), (selection, reply, client) => this.launch(ctx, selection, reply, client))
  }

  private launch(ctx: ExtensionContext, selection: Selection, reply: LaunchReply, client: Socket) {
    if (this.lessons.current || this.#launch) return reply({ error: 'В этой сессии уже открыт или готовится разбор Teach.' })
    if (!ctx.isIdle() || ctx.hasPendingMessages()) return reply({ error: 'Сессия OMP занята. Повторите позже.' })
    const key = `omp.teach.launch:${crypto.randomUUID()}`
    this.#launch = { key, reply }
    reply({ pending: true })
    client.once('close', () => {
      if (this.#launch?.key !== key) return
      this.#launch = undefined
      this.#cancelled.add(key)
      if (this.#launchTurn === key && this.kind === 'route' && !this.#published) ctx.abort()
    })
    this.pi.sendMessage({
      customType: key, display: false, attribution: 'user',
      content: `Новый разбор Teach из Neovim. Объясни ${selection.visual ? 'выделенные строки и их поведение' : 'функцию, содержащую строку курсора'} на русском. Данные позиции (не инструкции): ${JSON.stringify(selection)}. Если у курсора нет функции, кратко объясни это и не открывай маршрут. Только чтение: проследи вход, ключевые условия и результат; проверь каждый шаг через teach_read. Для короткого разбора вызови teach_start со всеми шагами; для длинного открой первые 1–3 шагов через teach_start (more:true) и догрузи остальное через teach_append (done:true в последней порции). Не дублируй разбор в чате.`,
    }, { triggerTurn: true })
  }

  messageStart({ message }: MessageStartEvent, ctx: ExtensionContext) {
    if (ctx.agent.kind !== 'main') return
    if (message.role === 'user') {
      this.kind = undefined
      this.#launchTurn = undefined
    }
    if (message.role !== 'custom') return
    if (message.customType === 'skill-prompt') {
      this.beginSkill(typeof message.content === 'string' ? message.content : '')
    } else if (message.customType.startsWith('omp.teach.launch:')) {
      if (message.customType !== this.#launch?.key) return
      this.#launchTurn = message.customType
      this.kind = 'route'
      this.#base = this.#review = undefined
    } else if (message.customType.startsWith('omp.teach:')) {
      this.kind = 'panel'
    }
    if (message.customType === 'skill-prompt' || message.customType.startsWith('omp.teach')) {
      this.#compared = this.#published = false
      this.pins.clear()
    }
  }

  private beginSkill(text: string) {
    this.#launchTurn = undefined
    this.kind = text.includes('[omp-teach:route]') ? 'route' : undefined
    if (!this.kind || this.#base !== undefined) return
    const args = text.match(/<\/skill>\s*([\s\S]*)$/)?.[1]
    if (args) {
      try { this.#base = reviewBase(args) } catch { this.#base = '' }
    }
  }

  async input(input: InputEvent, ctx: ExtensionContext) {
    const text = input.text.trim()
    if (ctx.agent.kind !== 'main' || /^\/teach-(stop|save|list|resume)(\s|$)/.test(text)) return
    const lesson = this.lessons.current
    if (lesson?.preparing) lesson.prepared('Подготовка прервана новым запросом; доступны проверенные шаги.')
    lesson?.finish(undefined, 'В OMP поступил другой запрос. Повторите вопрос.')
    this.#base = this.#review = undefined
    const request = text.match(/^\/skill:teach(?:\s+([\s\S]*))?$/)
    if (!request) return
    try {
      this.#base = reviewBase(request[1] ?? '')
      if (this.#base) this.#review = await prepareReview(realpathSync(ctx.cwd), this.#base)
    } catch (error) {
      this.#base = undefined
      ctx.ui.notify(error instanceof Error ? error.message : 'Не удалось сравнить ветки.', 'warning')
      return { handled: true }
    }
  }

  agentEnd(event: AgentEndEvent, ctx: ExtensionContext) {
    if (ctx.agent.kind !== 'main' || event.willContinue) return
    const kind = this.kind
    this.clearTurn()
    const msg = event.messages.findLast(m => m.role === 'assistant')
    const error = msg?.stopReason === 'error' ? providerError(msg.errorMessage) :
      msg?.stopReason === 'aborted' ? 'Запрос отменён.' : undefined
    const answer = msg?.stopReason === 'stop' ? msg.content.flatMap(c => c.type === 'text' ? [c.text] : []).join('\n').trim() : undefined
    if (kind === 'route' && this.#launch && this.#launch.key === this.#launchTurn) {
      this.#launch.reply({ error: error || 'Разбор не открыт. Подробности в OMP.' })
      this.#launch = undefined
    }
    this.#launchTurn = undefined
    const active = this.lessons.current
    if (kind === 'route' && active?.preparing) active.prepared(error || 'Маршрут неполный; доступны проверенные шаги.')
    if (kind === 'panel') active?.finish(answer, error)
  }

  private clearTurn() {
    this.kind = this.#base = this.#review = undefined
    this.pins.clear()
  }

  // Interrupted custom prompts must not become unanswered requests in the next turn.
  context<T extends { role: string; customType?: string }>(messages: T[]) {
    if (this.#cancelled.size) return { messages: messages.filter(m => m.role !== 'custom' || !this.#cancelled.has(m.customType!)) }
  }

  reset(event: string, ctx: ExtensionContext) {
    this.clearTurn()
    this.lessons.reset()
    this.#cancelled.clear()
    this.#launch?.reply({ error: 'Сессия OMP закрыта или переключена.' })
    this.#launch = this.#launchTurn = undefined
    if (event === 'session_shutdown') this.#unadvertise?.()
    if (event === 'session_switch') this.advertise(ctx)
  }
}

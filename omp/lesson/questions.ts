import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { QuestionRequest } from '../infra/panel-channel'
import { panelFrame, type Fragment, type RouteNode, type RouteState } from './route'
import { isCurrent } from './verification'

type Pending = QuestionRequest & { origin: RouteNode; step: Fragment }

export class Questions {
  #pending?: Pending
  #customType?: string
  #branch?: Fragment[]

  constructor(private readonly routes: RouteState, private readonly root: string, private readonly cancelled: Set<string>) {}

  get answering() { return !!this.#pending }
  get diving() { return this.#pending?.type === 'dive' }
  get dispatched() { return !!this.#customType }

  queue(question: QuestionRequest, origin: RouteNode, step: Fragment) {
    this.#pending = { ...question, origin, step }
  }

  branch(steps: Fragment[]) {
    if (this.#branch) throw Error('Вложенный маршрут уже подготовлен')
    this.#branch = steps
  }

  dispatch(pi: ExtensionAPI, ctx: ExtensionContext, id: string) {
    const q = this.#pending
    if (!q) return
    if (!ctx.isIdle() || ctx.hasPendingMessages()) return 'OMP занят. Повторите вопрос, когда он освободится.'
    if (!isCurrent(this.root, q.step)) return 'Код на исходном шаге изменился. Обновите разбор.'
    this.#customType = `omp.teach:${id}:${q.request}`
    pi.sendMessage({ customType: this.#customType, display: false, attribution: 'user', content: this.prompt(q) }, { triggerTurn: true })
  }

  finish(answer: string | undefined, error = 'Нет ответа от OMP. Повторите вопрос.', obsolete = false) {
    const q = this.#pending
    if (!q) return
    const steps = this.#branch
    if (!answer && this.#customType) this.cancelled.add(this.#customType)
    this.#pending = undefined
    this.#customType = undefined
    this.#branch = undefined
    const origin = { frame: q.origin.id, index: q.index, request: q.request }
    if ((answer || steps) && (obsolete || !isCurrent(this.root, q.step))) {
      return { ...origin, error: 'Код на исходном шаге изменился. Ответ больше не актуален.' }
    }
    if (q.type === 'dive') {
      if (!steps || answer === undefined) return { ...origin, error: answer || error }
      const child = this.routes.add({ steps, index: 1 }, q.origin, q.index)
      return { ...origin, child: panelFrame(child) }
    }
    if (!answer) return { ...origin, error }
    q.step.history.push({ question: q.question, answer })
    return { ...origin, answer }
  }

  origin() {
    const q = this.#pending
    if (q) return { frame: q.origin, index: q.index, step: q.step }
  }

  close() {
    if (this.#pending && this.#customType) this.cancelled.add(this.#customType)
    this.#pending = undefined
    this.#customType = undefined
    this.#branch = undefined
  }

  private prompt(q: Pending) {
    const { topic, review } = this.routes.state
    const { file, title, lines, explanation, history } = q.step
    const previous = history.slice(-2).map(pair => ({ question: pair.question.slice(0, 500), answer: pair.answer.slice(0, 1500) }))
    const data = { topic, file, title, lines, explanation, index: q.index, first: q.first, last: q.first + lines.length - 1,
      total: q.origin.steps.length, previous, question: q.question }
    const instruction = q.type === 'dive'
      ? 'Nested walkthrough requested from the Neovim panel. Trace the call implementation. Verify it with teach_read, then call teach_start once with the nested steps and end the turn with one line. If the implementation is unavailable, explain why in text.'
      : 'Follow-up from the Neovim panel for this turn only. Respond in plain final text.'
    const git = review ? `This is a committed, read-only Git review against ${review.base}. Use teach_git and teach_read for repository evidence, not the working tree. ` : ''
    const language = q.type === 'dive' || q.preset === true
      ? 'Use the language of the current step’s explanation, not the generated prompt.'
      : 'Match the language of the typed question. If it is unclear, use the language of the current step’s explanation.'
    return `Teach: ${instruction} ${language} Only read the project. ${git}Line numbers in the editor may differ from the file on disk. Step data and question:\n${JSON.stringify(data)}`
  }
}

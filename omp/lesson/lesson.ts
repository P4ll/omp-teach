import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import { editActivity, type EditActivity } from '../infra/edit-activity'
import type { LaunchReply } from '../infra/local-session'
import { PanelChannel, type EditRequest, type PanelMessage, type QuestionRequest } from '../infra/panel-channel'
import { save } from '../infra/snapshots'
import type { EditResult, EditRunner } from './edit-worker'
import { Questions } from './questions'
import { RouteState, panelFrame, sameStep, type Fragment, type LessonState, type RouteNode } from './route'

export type ClosedLesson = { root: string; state: LessonState; stale: boolean }
type EditJob = { request: number; frames: RouteNode[]; controller: AbortController; result?: EditResult }
type OpenLesson = { state: LessonState; preparing?: boolean; stale?: boolean; loading?: boolean; reply?: LaunchReply }

export class Lesson {
  readonly #routes: RouteState
  readonly #panel: PanelChannel
  readonly #questions: Questions
  #edit?: EditJob
  #activity?: EditActivity
  #stopped = false
  #partial?: string
  #stale: boolean
  #loading: boolean
  #preparing: boolean

  constructor(private readonly pi: ExtensionAPI, private readonly ctx: ExtensionContext, private readonly root: string,
              options: OpenLesson, private readonly editor: EditRunner, cancelled: Set<string>,
              private readonly onClose: (closed?: ClosedLesson) => void) {
    this.#routes = new RouteState(options.state)
    this.#questions = new Questions(this.#routes, root, cancelled)
    this.#stale = !!options.stale
    this.#loading = !!options.loading
    this.#preparing = !!options.preparing
    this.#panel = new PanelChannel(ctx, this)
    this.#panel.listen(root, options.reply)
  }

  get opened() { return this.#panel.opened }
  get review() { return this.#routes.state.review }
  get preparing() { return this.#preparing }
  get loading() { return this.#loading }
  get answering() { return this.#questions.answering }
  get diving() { return this.#questions.diving }
  get editing() { return !!this.#edit }

  hello() {
    const { topic, review } = this.#routes.state
    return { root: this.root, topic, ...this.#routes.panelPosition(), queuedEdits: !review, stale: this.#stale,
      ...(this.#loading && { loading: true }), partial: this.#partial, ...(review && { base: review.base, dirty: review.dirty }) }
  }

  receive(msg: PanelMessage) {
    switch (msg.type) {
      case 'stop': return this.close(true)
      case 'question': case 'dive': case 'edit': return this.ask(msg)
      case 'cancel_edit':
        if (this.#edit?.request === msg.request && !this.#edit.result) this.#edit.controller.abort()
        return
      case 'position': {
        const node = this.#routes.node(msg.frame)
        if (!Number.isSafeInteger(msg.index) || !node?.steps[msg.index - 1]) return
        this.#routes.select(node, msg.index)
        this.#activity?.position(this.#routes.file)
      }
    }
  }

  malformedMessage() {
    this.finish(undefined, 'Ошибка связи с Neovim. Повторите вопрос.')
  }

  close(cancel = false) {
    if (this.#stopped) return
    this.#stopped = true
    const owned = this.#questions.dispatched || this.#preparing
    this.#questions.close()
    this.onClose(this.#panel.connected ? { root: this.root, state: this.#routes.state, stale: this.#stale || this.editing } : undefined)
    this.#edit?.controller.abort()
    this.#activity?.close()
    this.#panel.close()
    if (owned && cancel) this.ctx.abort()
  }

  save() {
    if (this.#stale) throw Error('Сначала обновите разбор через f в Neovim.')
    return save(this.root, this.#routes.state)
  }

  append(steps: Fragment[], done: boolean) {
    if (!this.#loading) throw Error('Догрузка маршрута уже завершена.')
    const frame = this.#routes.append(steps)
    if (steps.length) this.#panel.send({ type: 'route_append', frame, steps })
    if (done) this.stopLoading()
  }

  branch(steps: Fragment[]) { this.#questions.branch(steps) }

  prepared(error?: string) {
    this.#preparing = false
    this.stopLoading(error)
    if (this.answering) this.ctx.setTimeout(() => { if (!this.#stopped) this.dispatchQuestion() }, 0)
  }

  finish(answer?: string, error?: string) {
    if (!this.answering) return
    const origin = this.#questions.origin()
    const edit = this.#edit
    let obsolete = false
    if (origin && edit?.result?.reload) {
      const replacement = edit.result.frames?.[edit.frames.indexOf(origin.frame)]?.[origin.index - 1]
      obsolete = !replacement || !sameStep(origin.step, replacement)
    }
    const reply = this.#questions.finish(answer, error, obsolete)
    if (reply) this.#panel.send(reply)
    this.publishEdit()
  }

  private stopLoading(error?: string) {
    if (!this.#loading) return
    this.#loading = false
    this.#partial = error
    this.#panel.send({ type: 'route_end', error })
  }

  private ask(q: QuestionRequest | EditRequest) {
    const origin = this.#routes.node(q.frame)
    const step = origin?.steps[q.index - 1]
    if (!origin || !step || !Number.isSafeInteger(q.index) || !Number.isSafeInteger(q.request) ||
        typeof q.question !== 'string' || !q.question.trim() || q.question.length > 16384) return
    if (q.type === 'edit') return this.startEdit(q, step)
    if (this.answering || this.#stale || (q.type === 'dive' && this.editing) || !Number.isSafeInteger(q.first) || q.first < 1) {
      this.#panel.send({ frame: origin.id, index: q.index, request: q.request, error: 'Этот шаг пока недоступен для вопросов.' })
      return
    }
    this.#questions.queue(q, origin, step)
    if (!this.#preparing) this.dispatchQuestion()
  }

  private dispatchQuestion() {
    const error = this.#questions.dispatch(this.pi, this.ctx, this.#panel.id)
    if (error) this.finish(undefined, error)
  }

  private startEdit(q: EditRequest, step: Fragment) {
    if (this.#edit) return
    const { topic, review } = this.#routes.state
    if (this.editor.busy || this.#loading || review || this.diving) {
      this.#panel.send({ type: 'edit_result', request: q.request, error: 'Правка пока недоступна.' })
      return
    }
    const { file, first, last, title } = step
    const job = this.#edit = { request: q.request, frames: this.#routes.capture(), controller: new AbortController() }
    const activity = this.#activity ??= editActivity(this.ctx, this.#panel.dir, this.#routes.file)
    activity.log(`▶ Правка ${file}:${first}`)
    void this.editor.run(this.ctx, { root: this.root, topic, frames: job.frames, question: q.question,
      target: { file, first, last, title }, signal: job.controller.signal,
      log: line => { if (!this.#stopped) activity.log(line) },
    }).then(result => this.editFinished(job, activity, result))
  }

  private editFinished(job: EditJob, activity: EditActivity, result: EditResult) {
    if (this.#stopped) return
    job.result = result
    activity.log(result.error ? `✗ Правка не завершена: ${result.error}` : `✓ Правка завершена.${result.answer ? ' ' + result.answer : ''}`)
    if (!this.answering || !result.reload) return this.publishEdit()
    activity.log('Результат появится в Neovim после ответа в основной сессии.')
    this.#panel.send({ type: 'edit_waiting', request: job.request, ...(result.frames ? { check: true } : { invalidate: true }) })
  }

  private publishEdit() {
    const edit = this.#edit
    if (!edit?.result) return
    const { frames: updated, ...report } = edit.result
    if (report.reload) this.#stale = !updated
    if (updated) this.#routes.apply(edit.frames, updated)
    this.#edit = undefined
    this.#activity?.position(this.#routes.file)
    this.#panel.send({ type: 'edit_result', request: edit.request, ...report,
      ...(updated && { frames: edit.frames.map(panelFrame) }) })
  }
}

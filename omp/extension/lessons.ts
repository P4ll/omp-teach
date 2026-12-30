import { realpathSync } from 'node:fs'
import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { LaunchReply } from '../infra/local-session'
import { load, restore, savedIds, snapshot } from '../infra/snapshots'
import { EditRunner } from '../lesson/edit-worker'
import { Lesson, type ClosedLesson } from '../lesson/lesson'
import type { LessonState } from '../lesson/route'

export class Lessons {
  readonly #editor: EditRunner
  #current?: Lesson
  #lastClosed?: ClosedLesson

  constructor(private readonly pi: ExtensionAPI, private readonly cancelled: Set<string>) {
    this.#editor = new EditRunner(pi)
  }

  get current() { return this.#current }

  open(ctx: ExtensionContext, root: string, state: LessonState, options: {
    preparing?: boolean; loading?: boolean; stale?: boolean; reply?: LaunchReply
  }) {
    this.#current?.close()
    this.#current = new Lesson(this.pi, ctx, root, { state, ...options }, this.#editor, this.cancelled, closed => {
      if (closed) this.#lastClosed = closed
      this.#current = undefined
    })
    return this.#current
  }

  reset() {
    this.#current?.close()
    this.#lastClosed = undefined
  }

  save(ctx: ExtensionContext) {
    const lesson = this.#current
    if (!lesson || lesson.answering || lesson.editing || lesson.preparing) {
      return ctx.ui.notify('Нужен открытый разбор без активного запроса.', 'warning')
    }
    try { ctx.ui.notify(`Сохранено: /teach-resume ${lesson.save()}`, 'info') }
    catch (error) { ctx.ui.notify(String(error), 'error') }
  }

  list(ctx: ExtensionContext) {
    const root = realpathSync(ctx.cwd)
    const rows = savedIds(root).map(id => {
      try { return `${id}  ${load(root, id, this.pi.zod).topic}` }
      catch { return `${id}  (повреждён)` }
    })
    ctx.ui.notify(rows.join('\n') || 'Нет сохранённых разборов.', 'info')
  }

  async resume(args: string, ctx: ExtensionContext) {
    if (this.#current || !ctx.isIdle()) return ctx.ui.notify('Завершите текущий запрос и закройте разбор через /teach-stop.', 'warning')
    try {
      const root = realpathSync(ctx.cwd)
      const requested = args.trim()
      const remembered = !requested && this.#lastClosed?.root === root ? this.#lastClosed : undefined
      let state: LessonState
      if (remembered) {
        // An interrupted edit may have changed the source; reopen it without showing old explanations.
        state = remembered.stale ? remembered.state : restore(root, snapshot(remembered.state))
      } else {
        const ids = savedIds(root)
        const id = requested ? ids.find(id => id === requested) : ids[0]
        if (!id) return ctx.ui.notify('Разбор не найден. См. /teach-list.', 'warning')
        state = restore(root, load(root, id, this.pi.zod))
      }
      const active = this.open(ctx, root, state, { stale: remembered?.stale })
      ctx.ui.notify(await active.opened, 'info')
    } catch (error) { ctx.ui.notify(String(error), 'error') }
  }
}

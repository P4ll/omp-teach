import { realpathSync } from 'node:fs'
import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import { label, result } from '../infra/omp-messages'
import { teachSchemas } from '../infra/teach-schemas'
import type { Range, Step } from '../lesson/route'
import type { TeachTurns } from './turns'

type StartRoute = { topic: string; steps: Step[]; more?: boolean }
type AppendRoute = { steps: Step[]; done: boolean }

async function start(turn: TeachTurns, route: StartRoute, ctx: ExtensionContext, signal?: AbortSignal) {
  const nested = turn.kind === 'panel' && turn.lessons.current?.diving
  if (ctx.agent.kind !== 'main' || signal?.aborted || (turn.kind !== 'route' && !nested)) {
    throw Error('Запустите /skill:teach в основной сессии')
  }
  if (!route.steps.length || !route.topic.trim()) throw Error('Нужны тема и шаги')
  if (!nested && turn.published) throw Error('Маршрут уже открыт; для догрузки вызови teach_append.')
  if (nested && route.more) throw Error('Вложенный маршрут открывается целиком.')
  const git = turn.reviewForStart()
  const root = realpathSync(ctx.cwd)
  const steps = await turn.pins.verify(root, route.steps, git)
  if (signal?.aborted) throw Error('Подготовка отменена.')
  if (nested && turn.lessons.current?.diving) {
    turn.lessons.current.branch(steps)
    return result('Вложенный маршрут готов. Заверши ход одной строкой.')
  }
  const active = turn.publish(ctx, root, route.topic, steps, git, route.more)
  const stop = () => route.more ? active.prepared('Подготовка прервана; доступны проверенные шаги.') : active.close()
  signal?.addEventListener('abort', stop, { once: true })
  try {
    const status = await active.opened
    return result(route.more ? `${status}\nДогрузи проверенные шаги через teach_append в этом же ходе.` : status)
  } finally { signal?.removeEventListener('abort', stop) }
}

async function append(turn: TeachTurns, params: AppendRoute, ctx: ExtensionContext, signal?: AbortSignal) {
  const active = turn.lessons.current
  if (ctx.agent.kind !== 'main' || turn.kind !== 'route' || !active?.loading || signal?.aborted) {
    throw Error('Нет открытого маршрута для догрузки.')
  }
  if (!params.steps.length && !params.done) throw Error('Нужны шаги или done:true.')
  const steps = await turn.pins.verify(realpathSync(ctx.cwd), params.steps, active.review)
  if (signal?.aborted || turn.lessons.current !== active || turn.kind !== 'route') throw Error('Подготовка отменена.')
  active.append(steps, params.done)
  return result(params.done ? 'Маршрут готов. Заверши ход одной строкой.' : 'Шаги добавлены. Продолжай догрузку.')
}

export function registerRouteTools(pi: ExtensionAPI, turn: TeachTurns) {
  const z = pi.zod
  const schema = teachSchemas(z)
  pi.registerTool({
    ...schema.read,
    renderCall: () => label('Teach · Проверка фрагмента'),
    renderResult: (r, options) => options.expanded || r.isError ? undefined : label('Фрагмент проверен'),
    async execute(_id, p: Range, _signal, _update, ctx) {
      const root = realpathSync(ctx.cwd)
      const git = turn.activeReview
      if (!git && turn.requiresReview) throw Error('Сначала вызови teach_git.')
      return result(await turn.pins.read(root, p, git))
    },
  })
  pi.registerTool({
    name: 'teach_git', label: 'Teach • Git', loadMode: 'essential', approval: 'read',
    description: 'Only for the Git branch review requested by the user. Omit file for the change list, pass file for the commit diff of one relative path. Base is set by the real user invocation, not by the model.',
    parameters: z.object({ file: z.string().optional() }),
    renderCall: () => label('Teach · Сравнение коммитов'),
    async execute(_id, p: { file?: string }, signal, _update, ctx) {
      return result(await turn.compare(ctx, p.file, signal))
    },
  })
  pi.registerTool({
    name: 'teach_start', label: 'Teach • Neovim', loadMode: 'essential',
    description: 'Publish verified steps once for /skill:teach or a nested walkthrough. For a longer top-level route send the first 1–3 steps with more:true, then use teach_append. For short or nested routes send all steps and finish.',
    parameters: z.object({ topic: z.string(), steps: z.array(schema.step), more: z.boolean().optional() }),
    renderCall: () => label('Teach · Открытие маршрута'),
    execute(_id, p: StartRoute, signal, _update, ctx) { return start(turn, p, ctx, signal) },
  })
  pi.registerTool({
    name: 'teach_append', label: 'Teach • продолжение', loadMode: 'essential',
    description: 'Append the next verified steps to the route opened with more:true. Set done:true for the final batch (it may be empty). A rejected batch adds nothing.',
    parameters: z.object({ steps: z.array(schema.step), done: z.boolean() }),
    renderCall: () => label('Teach · Догрузка шагов'),
    execute(_id, p: AppendRoute, signal, _update, ctx) { return append(turn, p, ctx, signal) },
  })
}

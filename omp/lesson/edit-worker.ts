import type { AgentSession, ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { AssistantMessage } from '@oh-my-pi/pi-ai'
import { editDiff, type Change } from '../infra/edit-diff'
import { providerError, result } from '../infra/omp-messages'
import { source } from '../infra/source'
import { teachSchemas } from '../infra/teach-schemas'
import type { Fragment, Frame, Range, Step } from './route'
import { SourcePins } from './verification'

export type EditResult = { reload?: true; frames?: Fragment[][]; answer?: string; error?: string; changes?: Change[]; limited?: true }
export type EditTask = {
  root: string; topic: string; frames: Frame[]; question: string; target: Range & { title: string }
  signal: AbortSignal; log: (line: string) => void
}

function observe(session: AgentSession, task: EditTask, writers: string[]) {
  const record = editDiff(task.root)
  let reload: true | undefined
  let final: AssistantMessage | undefined
  const calls = new Map<string, string>()
  const unsubscribe = session.subscribe(event => {
    if (event.type === 'tool_execution_start') {
      const { args, toolName, toolCallId } = event
      if (writers.includes(toolName)) reload = true
      const detail = toolName === 'bash' ? args?.i : args?.path ?? args?.file
      const label = typeof detail === 'string' && detail ? `${toolName} · ${detail.slice(0, 200)}` : toolName
      calls.set(toolCallId, label)
      record.before(toolCallId, toolName, args?.path)
      task.log(`→ ${label}`)
    } else if (event.type === 'tool_execution_end') {
      record.after(event.toolCallId, event.toolName, event.result?.details)
      task.log(`${event.isError ? '✗' : '✓'} ${calls.get(event.toolCallId) ?? event.toolName}`)
      calls.delete(event.toolCallId)
    } else if (event.type === 'message_end' && event.message.role === 'assistant') {
      final = event.message
    }
  })
  return {
    unsubscribe,
    get final() { return final },
    report(): EditResult {
      return { reload, ...(record.changes.length && { changes: record.changes }), ...(record.limited && { limited: true }) }
    },
  }
}

function editRoute(frames: Frame[]) {
  return frames.map(({ index, steps }) => ({
    index, steps: steps.map(({ file, first, last, title, explanation }) => ({ file, first, last, title, explanation })),
  }))
}

async function createWorker(pi: ExtensionAPI, ctx: ExtensionContext, root: string, frames: Frame[], readers: string[], writers: string[]) {
  const { createAgentSession, AgentRegistry, SessionManager, Settings } = pi.pi
  // The SDK clone retains the host's config and runtime approval overrides.
  const settings = await (await Settings.init()).cloneForCwd(root)
  const pins = new SourcePins()
  const z = pi.zod
  const schema = teachSchemas(z)
  let refreshed: Step[][] | undefined
  function verify(routes: Step[][]) {
    const files = new Map<string, string[]>()
    return routes.map(steps => pins.check(root, steps, files))
  }
  const { session } = await createAgentSession({
    cwd: root, model: ctx.model, modelRegistry: ctx.modelRegistry, bindProcessState: false,
    agentRegistry: new AgentRegistry(), sessionManager: SessionManager.inMemory(root),
    settings,
    toolNames: [...readers, ...writers, 'teach_read', 'teach_refresh'],
    restrictToolNames: true, allowRestrictedCustomTools: true, enableMCP: false, enableIrc: false,
    customTools: [
      { ...schema.read, async execute(_id: string, p: Range) { return result(pins.pin(p, source(root, p.file))) } },
      {
        name: 'teach_refresh', label: 'Teach • обновление', approval: 'read', loadMode: 'essential',
        description: 'Update all route frames, outermost first, keeping the same number and order of steps. Pin final snippets with teach_read after edits and checks.',
        parameters: z.object({ frames: z.array(z.object({ steps: z.array(schema.step) })) }),
        async execute(_id: string, params: { frames: { steps: Step[] }[] }) {
          if (params.frames.length !== frames.length || params.frames.some(({ steps }, i) => steps.length !== frames[i].steps.length)) {
            throw Error('Сохраните число уровней и число шагов на каждом уровне')
          }
          const updated = params.frames.map(({ steps }) => steps)
          verify(updated)
          await session.setActiveToolsByName(readers)
          refreshed = updated
          return result('Обновлённый маршрут готов. Заверши ход коротким отчётом.')
        },
      },
    ],
  })
  return { session, verifiedRefresh: () => refreshed && verify(refreshed) }
}

function inPlanMode(ctx: ExtensionContext) {
  if (ctx.sessionModes) return ctx.sessionModes.getState().plan.status === 'active'
  // RPC journals plan transitions instead of exposing live session modes.
  const last = ctx.sessionManager.getBranch().findLast(entry => entry.type === 'mode_change')
  return last?.type === 'mode_change' && last.mode === 'plan'
}

async function runEdit(pi: ExtensionAPI, ctx: ExtensionContext, task: EditTask): Promise<EditResult> {
  const { root, topic, frames, question, target, signal } = task
  let observer: { report(): EditResult } | undefined
  try {
    const active = new Set(pi.getActiveTools())
    const writers = ['edit', 'write', 'bash'].filter(name => active.has(name))
    if (inPlanMode(ctx) || !writers.some(name => name !== 'bash')) {
      return { error: 'Правки недоступны в режиме только чтения.' }
    }
    const route = editRoute(frames)
    const readers = ['read', 'grep', 'glob'].filter(name => active.has(name))
    const { session, verifiedRefresh } = await createWorker(pi, ctx, root, frames, readers, writers)
    const trace = observer = observe(session, task, writers)
    let aborting: Promise<void> | undefined
    const abort = () => { aborting = session.abort() }
    signal.addEventListener('abort', abort, { once: true })
    try {
      signal.throwIfAborted()
      await session.prompt(`Teach edit worker: Apply only the requested project change at the target step, which may differ from the current route position. Check the current files; earlier edits may have moved the code. Preserve concurrent changes. Make all project writes using edit or write (the user reviews their actual diffs); bash is only for focused checks. Then use teach_read on final snippets and teach_refresh to update every route frame without adding, removing or reordering steps. Even if no change is needed, verify and update the route. Write a short report in the user's language.\n${JSON.stringify({ topic, question, target, route })}`)
      signal.throwIfAborted()
      const report = trace.report()
      const final = trace.final
      if (final?.stopReason === 'error') return { ...report, error: providerError(final.errorMessage) }
      const answer = final?.content.flatMap(block => block.type === 'text' ? [block.text] : []).join('\n').trim()
      const updated = verifiedRefresh()
      return updated ? { ...report, reload: true, frames: updated, answer } : { ...report, error: 'Агент не обновил разбор.' + (answer ? ` ${answer}` : '') }
    } finally {
      signal.removeEventListener('abort', abort)
      try { await aborting } finally {
        trace.unsubscribe()
        await session.dispose()
      }
    }
  } catch (error) {
    const report = observer?.report()
    const message = signal.aborted
      ? 'Правка отменена.' + (report?.reload ? ' Уже записанные изменения сохранены.' : '')
      : providerError(error instanceof Error ? error.message : undefined)
    return { ...report, error: message }
  }
}

// A closing lesson may still be waiting for its agent to stop. Do not overlap the next writer.
export class EditRunner {
  #busy = false

  constructor(private readonly pi: ExtensionAPI) {}

  get busy() { return this.#busy }

  async run(ctx: ExtensionContext, task: EditTask) {
    this.#busy = true
    try { return await runEdit(this.pi, ctx, task) }
    finally { this.#busy = false }
  }
}

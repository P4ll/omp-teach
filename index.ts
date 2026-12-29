import { execFile } from 'node:child_process'
import { mkdtempSync, realpathSync, rmSync, writeFileSync } from 'node:fs'
import { createServer, type Server, type Socket } from 'node:net'
import { createInterface } from 'node:readline'
import { promisify } from 'node:util'
import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { AssistantMessage } from '@oh-my-pi/pi-ai'

import { fragment, load, restore, save, savedIds, snapshot, source, type Fragment, type Frame, type LessonState, type Range, type Route } from './routes'

type PanelRequest = { index: number; request: number; question: string }
type Question = PanelRequest & { type: 'question' | 'dive'; first: number; preset?: boolean }
type EditRequest = PanelRequest & { type: 'edit'; target: Range & { title: string } }
type Pins = Map<string, Map<number, string>>
type EditResult = { reload?: true; frames?: Fragment[][]; answer?: string; error?: string }
type EditJob = { request: number; frames: Frame[]; controller: AbortController; result?: EditResult }
type EditActivity = { log(text: string): void; position(file: string): void; close(): void }
type Lesson = {
  opened: Promise<string>
  readonly answering: boolean
  readonly diving: boolean
  readonly editing: boolean
  preparing: boolean
  prepared(): void
  branch(steps: Fragment[]): void
  save(): string
  close(cancel?: boolean): void
  finish(answer?: string, error?: string): void
}

// Provider errors can contain request bodies and credentials. Only relay known categories.
function providerError(message = '') {
  if (/\b429\b|rate.?limit|quota|usage limit/i.test(message)) return 'Исчерпан лимит провайдера. Повторите вопрос позже.'
  if (/\b40[13]\b|unauthori[sz]ed|authentication|api.?key/i.test(message)) return 'Провайдер отклонил авторизацию. Проверьте вход в OMP.'
  if (/timeout|timed out|ETIMEDOUT/i.test(message)) return 'Провайдер не ответил вовремя. Повторите вопрос.'
  if (/\b5\d\d\b|ECONN|ENOTFOUND|network|unavailable|overloaded/i.test(message)) return 'Провайдер недоступен. Проверьте соединение и повторите вопрос.'
  if (/context length|context window|too many tokens/i.test(message)) return 'Превышен размер контекста. Сократите беседу в OMP.'
  return 'Ошибка провайдера. Подробности в OMP.'
}

const exec = promisify(execFile)

async function findEditor(root: string) {
  const uid = process.getuid?.()
  if (uid === undefined) return
  const { stdout } = await exec('/usr/sbin/lsof', ['-a', '-u', String(uid), '-c', 'nvim', '-U', '-Fn0'],
    { timeout: 1500 }).catch(() => ({ stdout: '' }))
  const paths = new Set(Array.from(stdout.matchAll(/\0n(\/[^\0]+)\0/g), match => match[1]))
  const probe = `luaeval("#vim.api.nvim_list_uis() > 0 and vim.json.encode({vim.fn.getpid(), vim.uv.fs_realpath(vim.fn.getcwd()) or ''}) or ''")`
  const candidates = await Promise.all(Array.from(paths, async path => {
    try {
      const { stdout } = await exec('nvim', ['--server', path, '--remote-expr', probe], { timeout: 1500 })
      if (!stdout) return
      const [pid, cwd]: [number, string] = JSON.parse(stdout)
      return { pid, cwd, path }
    } catch { /* Socket closed, unresponsive, or not a Neovim RPC server. */ }
  }))

  const editors = [...new Map(candidates.flatMap(editor => editor ? [[editor.pid, editor] as const] : [])).values()]
  if (editors.length === 1) return editors[0].path
  const matches = editors.filter(editor => editor.cwd === root)
  if (matches.length === 1) return matches[0].path
}

function launch(linked: string | undefined, socket: string, command: string, fail: () => void) {
  if (linked) {
    // socket comes exclusively from mkdtemp, never from the project or model.
    const expr = `luaeval("require('omp_teach').connect(_A)", '${socket}')`
    execFile('nvim', ['--server', linked, '--remote-expr', expr], { timeout: 5000 }, err => { if (err) fail() })
  } else if (process.env.ORCA_TERMINAL_HANDLE) {
    execFile(process.env.ORCA_CLI_COMMAND || 'orca', [
      'terminal', 'create', '--environment', 'local', '--worktree', 'current', '--title', 'Teach — Neovim',
      '--command', command, '--focus',
    ], { timeout: 5000 }, err => { if (err) fail() })
  } else {
    // macOS uses separate associations for .command and public.unix-executable.
    const script = socket + '-launch'
    writeFileSync(script, `#!/bin/sh\nexport PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"\nexec ${command}\n`, { mode: 0o700 })
    execFile('/usr/bin/open', [script], err => { if (err) fail() })
  }
}

function activityLine(text: string) {
  return text.slice(0, 240).replace(/[\p{C}\p{Zl}\p{Zp}]/gu, ' ')
}

function editActivity(ctx: ExtensionContext, dir: string, file: string): EditActivity {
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

const result = (text: string) => ({ content: [{ type: 'text' as const, text }], details: {} })
const label = (text: string) => ({ render: () => [text] })

export default function teach(pi: ExtensionAPI) {
  const z = pi.zod
  const range = { file: z.string(), first: z.number().int().positive(), last: z.number().int().positive() }
  const target = { ...range, title: z.string() }
  const editTarget = z.object(target)
  const step = z.object({ ...target, explanation: z.string() })
  const seen: Pins = new Map()
  const cancelled = new Set<string>()
  let current: Lesson | undefined
  let lastClosed: { root: string; state: LessonState; stale: boolean } | undefined
  let turn: 'route' | 'panel' | undefined

  function lesson(ctx: ExtensionContext, root: string, state: LessonState, preparing: boolean, stale = false) {
    const { frames, topic } = state
    let frame = frames[frames.length - 1]
    const dir = mkdtempSync('/tmp/omp-teach-')
    const socket = dir + '/ui'
    const id = crypto.randomUUID()
    const command = `env OMP_TEACH_SOCKET=${socket} nvim -c "lua require('omp_teach').connect(vim.env.OMP_TEACH_SOCKET,true)"`
    let peer: Socket | undefined
    let connected = false
    let branch: Fragment[] | undefined
    let edit: EditJob | undefined
    let activity: EditActivity | undefined
    let pending: Question | undefined
    let questionType = ''
    let stopped = false
    const { promise: opened, resolve: ready } = Promise.withResolvers<string>()
    function fallback() {
      if (connected || stopped) return
      const stale = peer
      peer = undefined
      stale?.destroy()
      ready(`Команда подключения к готовому разбору:\n${command}`)
    }
    let timer = ctx.setTimeout(fallback, 6000)
    const send = (data: object) => peer?.write(JSON.stringify({ id, ...data }) + '\n')

    function close(cancel = false) {
      if (stopped) return
      stopped = true
      const owned = questionType || current?.preparing
      if (pending && questionType) cancelled.add(questionType)
      if (connected) lastClosed = { root, state, stale: stale || !!edit }
      current = undefined
      ctx.clearTimer(timer)
      ready('Разбор закрыт. Не открывай его заново.')
      peer?.end()
      server.close()
      edit?.controller.abort()
      activity?.close()
      rmSync(dir, { recursive: true, force: true })
      if (owned && cancel) ctx.abort()
      pending = undefined
    }

    function publishEdit() {
      if (pending || !edit?.result) return
      const { request, frames: captured, result } = edit
      if (result.reload) stale = !result.frames
      result.frames?.forEach((steps, i) => {
        const old = captured[i]
        steps.forEach((next, j) => {
          const previous = old.steps[j]
          if (previous.file === next.file && previous.explanation === next.explanation &&
              previous.lines.length === next.lines.length && previous.lines.every((line, k) => line === next.lines[k])) {
            next.history = previous.history
          }
        })
        old.steps = steps
      })
      edit = undefined
      activity?.position(frame.steps[frame.index - 1].file)
      send({ type: 'edit_result', request, ...result })
    }

    function startEdit(q: EditRequest) {
      if (edit) return
      const selected = editTarget.safeParse(q.target)
      if (!selected.success) return send({ type: 'edit_result', request: q.request, error: 'Не удалось определить исходный шаг правки.' })
      const job: EditJob = { request: q.request, frames: [...frames], controller: new AbortController() }
      edit = job
      const { log } = activity ??= editActivity(ctx, dir, frame.steps[frame.index - 1].file)
      log(`▶ Правка ${selected.data.file}:${selected.data.first}`)
      void runEdit(ctx, root, topic, job.frames, { ...q, target: selected.data }, job.controller.signal, text => {
        if (!stopped) log(text)
      }).then(result => {
        if (stopped) return
        job.result = result
        log(result.error ? `✗ Правка не завершена: ${result.error}` : `✓ Правка завершена.${result.answer ? ' ' + result.answer : ''}`)
        if (!pending) return publishEdit()
        log('Результат появится в Neovim после ответа в основной сессии.')
        send({ type: 'edit_waiting', request: job.request })
      })
    }

    function finish(answer?: string, error = 'Нет ответа от OMP. Повторите вопрос.') {
      if (!pending) return
      const { index, request, question, type } = pending
      pending = undefined
      if (!answer && questionType) cancelled.add(questionType)
      questionType = ''
      const steps = branch
      branch = undefined
      if (type === 'dive' && steps && answer !== undefined) {
        frame = { steps, index: 1 }
        frames.push(frame)
        send({ index, request, steps })
      } else if (type === 'dive') {
        send({ index, request, error: answer || error })
      } else {
        if (answer) frame.steps[index - 1].history.push({ question, answer })
        send({ index, request, ...(answer ? { answer } : { error }) })
      }
      publishEdit()
    }

    function ask(q: Question | EditRequest) {
      if (q.index !== frame.index || !Number.isSafeInteger(q.request) || typeof q.question !== 'string' || !q.question.trim()) return
      if (q.type === 'edit') return startEdit(q)
      if (pending || stale || !Number.isSafeInteger(q.first) || q.first < 1) return
      pending = q
      if (current?.preparing) return
      dispatch(q)
    }

    function dispatch(q: Question) {
      if (!ctx.isIdle() || ctx.hasPendingMessages()) return finish(undefined, 'OMP занят. Повторите вопрос, когда он освободится.')
      const { file, title, lines, explanation, history } = frame.steps[q.index - 1]
      const previous = history.slice(-2).map(pair => ({ question: pair.question.slice(0, 500), answer: pair.answer.slice(0, 1500) }))
      const data = { topic, file, title, lines, explanation, index: q.index, first: q.first, last: q.first + lines.length - 1,
        total: frame.steps.length, previous, question: q.question }
      const instruction = q.type === 'dive'
        ? 'Nested walkthrough requested from the Neovim panel. Trace the call implementation. Verify it with teach_read, then call teach_start once with the nested steps and end the turn with one line. If the implementation is unavailable, explain why in text.'
        : 'Follow-up from the Neovim panel for this turn only. Respond in plain final text.'
      const language = q.type === 'dive' || q.preset === true
        ? 'Use the language of the current step’s explanation, not the generated prompt.'
        : 'Match the language of the typed question. If it is unclear, use the language of the current step’s explanation.'
      questionType = `omp.teach:${id}:${q.request}`
      pi.sendMessage({
        customType: questionType, display: false, attribution: 'user',
        content: `Teach: ${instruction} ${language} Only read the project. Line numbers in the editor may differ from the file on disk. Step data and question:\n${JSON.stringify(data)}`,
      }, { triggerTurn: true })
    }

    const server = createServer(client => {
      if (peer || stopped) return client.destroy()
      peer = client
      ctx.clearTimer(timer)
      timer = ctx.setTimeout(fallback, 6000)
      const disconnect = () => {
        if (client !== peer || stopped) return
        if (connected) close(true)
        else fallback()
      }
      client.on('error', disconnect)
      client.on('close', disconnect)
      const input = createInterface({ input: client })
      input.on('line', line => {
        if (stopped || client !== peer) return
        try {
          const msg = JSON.parse(line)
          if (msg.id !== id) return
          if (msg.type === 'ready') {
            connected = true
            ctx.clearTimer(timer)
            ready('Разбор открыт в Neovim.')
          }
          if (!connected) return
          if (msg.type === 'stop') close(true)
          if (msg.type === 'question' || msg.type === 'dive' || msg.type === 'edit') ask(msg)
          if (!pending && msg.type === 'position' && Number.isSafeInteger(msg.index)) {
            const step = frame.steps[msg.index - 1]
            if (!step) return
            frame.index = msg.index
            activity?.position(step.file)
          }
          if (!pending && msg.type === 'back' && frames.length > 1) {
            frames.pop()
            frame = frames[frames.length - 1]
          }
        } catch {
          finish(undefined, 'Ошибка связи с Neovim. Повторите вопрос.')
        }
      })
      send({ root, topic, ...frame, parents: frames.slice(0, -1), queuedEdits: true, stale })
    })
    server.on('error', err => { ready(`Ошибка локального канала: ${err.message}`); close() })
    server.listen(socket, async () => {
      if (stopped) return
      try {
        const linked = process.env.NVIM || await findEditor(root)
        if (!stopped) launch(linked, socket, command, fallback)
      } catch { fallback() }
    })
    return {
      opened, close, finish, preparing,
      save() {
        if (stale) throw Error('Сначала обновите разбор через f в Neovim.')
        return save(root, state)
      },
      get answering() { return !!pending },
      get diving() { return pending?.type === 'dive' },
      get editing() { return !!edit },
      branch(steps: Fragment[]) {
        if (branch) throw Error('Вложенный маршрут уже подготовлен')
        branch = steps
      },
      prepared() {
        this.preparing = false
        if (pending) ctx.setTimeout(() => { if (pending) dispatch(pending) }, 0)
      },
    }
  }

  function pinSource(root: string, p: Range, pins: Pins) {
    const lines = source(root, p.file)
    if (p.first > lines.length || p.last < p.first) throw Error(`Диапазон вне файла (${lines.length} строк)`)
    const snapshot = pins.get(p.file) ?? new Map<number, string>()
    pins.set(p.file, snapshot)
    return result(lines.slice(p.first - 1, p.last).map((line, i) => {
      snapshot.set(p.first + i, line)
      return `${p.first + i} | ${line}`
    }).join('\n'))
  }

  function checkedSteps(root: string, steps: Route['steps'], files: Map<string, string[]>, pins: Pins) {
    return steps.map(step => {
      const { file, first, last } = step
      let lines = files.get(file)
      if (!lines) {
        lines = source(root, file)
        files.set(file, lines)
      }
      const snapshot = pins.get(file)
      if (!step.title.trim() || !step.explanation.trim() || first < 1 || last < first || last > lines.length) throw Error(`Неверный шаг ${file}:${first}-${last}`)
      const checked = fragment(step, lines)
      if (checked.lines.some((line, i) => snapshot?.get(first + i) !== line)) throw Error(`Сначала проверь teach_read ${file}:${first}-${last}`)
      return checked
    })
  }

  const readTool = {
    name: 'teach_read', label: 'Teach • код', approval: 'read' as const, loadMode: 'essential' as const,
    description: 'Read and pin project lines before publishing a route. Relative path, 1-based inclusive; last may exceed EOF.',
    parameters: z.object(range),
  }

  async function runEdit(
    ctx: ExtensionContext, root: string, topic: string, frames: Frame[], q: EditRequest, signal: AbortSignal, log: (line: string) => void,
  ): Promise<EditResult> {
    let reload: true | undefined
    try {
      const active = new Set(pi.getActiveTools())
      const writers = ['edit', 'write', 'bash'].filter(name => active.has(name))
      if (ctx.sessionModes?.getState().plan === 'active' || !writers.some(name => name !== 'bash')) {
        return { error: 'Правки недоступны в режиме только чтения.' }
      }
      const route = frames.map(({ index, steps }) => ({
        index, steps: steps.map(({ file, first, last, title, explanation }) => ({ file, first, last, title, explanation })),
      }))
      const pins: Pins = new Map()
      let refreshed: Route['steps'][] | undefined
      const verify = (routes: Route['steps'][]) => {
        const files = new Map<string, string[]>()
        return routes.map(steps => checkedSteps(root, steps, files, pins))
      }
      const { createAgentSession, AgentRegistry, SessionManager, Settings } = pi.pi
      const settings = await (await Settings.init()).cloneForCwd(root)
      const approval = ctx.getApprovalMode?.()
      const readers = ['read', 'grep', 'glob'].filter(name => active.has(name))
      const { session } = await createAgentSession({
        cwd: root, model: ctx.model, modelRegistry: ctx.modelRegistry, bindProcessState: false,
        agentRegistry: new AgentRegistry(), sessionManager: SessionManager.inMemory(root),
        settings: approval ? settings.overlay({ 'tools.approvalMode': approval }) : settings,
        toolNames: [...readers, ...writers, 'teach_read', 'teach_refresh'],
        restrictToolNames: true, allowRestrictedCustomTools: true, enableMCP: false, enableIrc: false,
        customTools: [
          { ...readTool, async execute(_id, p: Range) { return pinSource(root, p, pins) } },
          {
            name: 'teach_refresh', label: 'Teach • обновление', approval: 'read', loadMode: 'essential',
            description: 'Update all route frames, outermost first, keeping the same number and order of steps. Pin final snippets with teach_read after edits and checks.',
            parameters: z.object({ frames: z.array(z.object({ steps: z.array(step) })) }),
            async execute(_id, params: { frames: { steps: Route['steps'] }[] }) {
              if (params.frames.length !== route.length || params.frames.some(({ steps }, i) => steps.length !== route[i].steps.length)) {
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
      let final: AssistantMessage | undefined
      const calls = new Map<string, string>()
      const unsubscribe = session.subscribe(event => {
        if (event.type === 'tool_execution_start') {
          const { args, toolName, toolCallId } = event
          const detail = toolName === 'bash' ? args?.i : args?.path ?? args?.file
          const callLabel = typeof detail === 'string' && detail ? `${toolName} · ${detail.slice(0, 200)}` : toolName
          calls.set(toolCallId, callLabel)
          log(`→ ${callLabel}`)
        } else if (event.type === 'tool_execution_end') {
          log(`${event.isError ? '✗' : '✓'} ${calls.get(event.toolCallId) ?? event.toolName}`)
          calls.delete(event.toolCallId)
        } else if (event.type === 'message_end' && event.message.role === 'assistant') {
          final = event.message
        }
      })
      const abort = () => { void session.abort() }
      signal.addEventListener('abort', abort, { once: true })
      try {
        signal.throwIfAborted()
        reload = true
        await session.prompt(`Teach edit worker: Apply only the requested project change at the target step, which may differ from the current route position. Check the current files; earlier edits may have changed or moved the code. Preserve concurrent changes and run focused checks. Then use teach_read on all final snippets and teach_refresh to update every route frame without adding, removing or reordering steps. Even if no code change is needed, verify and update the route. Write a short report in the user's language.\n${JSON.stringify({ topic, question: q.question, target: q.target, route })}`)
        if (final?.stopReason === 'error') return { reload, error: providerError(final.errorMessage) }
        const answer = final?.content.flatMap(block => block.type === 'text' ? [block.text] : []).join('\n').trim()
        return refreshed ? { reload, frames: verify(refreshed), answer } : { reload, error: 'Сабагент не обновил разбор.' + (answer ? ` ${answer}` : '') }
      } finally {
        signal.removeEventListener('abort', abort)
        unsubscribe()
        await session.dispose()
      }
    } catch (error) {
      return { reload, error: providerError(error instanceof Error ? error.message : undefined) }
    }
  }

  pi.registerTool({
    ...readTool,
    renderCall: () => label('Teach · Проверка фрагмента'),
    renderResult: (r, options) => options.expanded || r.isError ? undefined : label('Фрагмент проверен'),
    async execute(_id, p: Range, _signal, _update, ctx) {
      return pinSource(realpathSync(ctx.cwd), p, seen)
    },
  })

  pi.registerTool({
    name: 'teach_start', label: 'Teach • Neovim', loadMode: 'essential',
    description: 'Only for /skill:teach. Publish the complete verified route once. Every step must be covered by teach_read in this turn. Finish the turn immediately.',
    parameters: z.object({ topic: z.string(), steps: z.array(step) }),
    renderCall: () => label('Teach · Открытие маршрута в Neovim'),
    async execute(_id, route: Route, signal, _update, ctx) {
      if (ctx.agent.kind !== 'main' || signal?.aborted || (turn !== 'route' && !current?.diving)) throw Error('Запустите /skill:teach в основной сессии')
      if (!route.steps.length || !route.topic.trim()) throw Error('Нужны тема и шаги')
      const root = realpathSync(ctx.cwd)
      const steps = checkedSteps(root, route.steps, new Map(), seen)
      if (current?.diving) {
        current.branch(steps)
        return result('Вложенный маршрут готов. Заверши ход одной строкой.')
      }
      current?.close()
      const active = current = lesson(ctx, root, { topic: route.topic, frames: [{ steps, index: 1 }] }, true)
      const stop = () => active.close()
      signal?.addEventListener('abort', stop, { once: true })
      try { return result(await active.opened) } finally { signal?.removeEventListener('abort', stop) }
    },
  })

  // Skill invocations arrive as custom messages, including when dequeued as steering.
  pi.on('message_start', ({ message }, ctx) => {
    if (ctx.agent.kind !== 'main') return
    if (message.role === 'user') turn = undefined
    if (message.role === 'custom' && message.customType === 'skill-prompt') {
      turn = typeof message.content === 'string' && message.content.includes('[omp-teach:route]') ? 'route' : undefined
    }
    // A queued question can be dismissed before the model finishes its tool calls.
    if (message.role === 'custom' && message.customType.startsWith('omp.teach:')) turn = 'panel'
  })
  // An interrupted custom prompt otherwise survives as an unanswered request in the next turn.
  pi.on('context', event => {
    if (cancelled.size) return { messages: event.messages.filter(m => m.role !== 'custom' || !cancelled.has(m.customType)) }
  })
  pi.on('tool_call', (event, ctx) => {
    if (ctx.agent.kind !== 'main' || !turn) return
    if (['read', 'grep', 'glob', 'find', 'todo'].includes(event.toolName)) return
    if (event.toolName === 'lsp' && ['definition', 'references', 'hover', 'symbols', 'type_definition', 'implementation', 'diagnostics'].includes(String(event.input.action))) return
    if ((turn === 'route' || current?.diving) && ['teach_read', 'teach_start'].includes(event.toolName)) return
    return { block: true, reason: 'Teach: только чтение кода и ответ текстом.' }
  })
  pi.on('input', (input, ctx) => {
    if (!current || ctx.agent.kind !== 'main' || /^\/teach-(stop|save|list|resume)(\s|$)/.test(input.text.trim())) return
    current.preparing = false
    current.finish(undefined, 'В OMP поступил другой запрос. Повторите вопрос.')
  })
  pi.on('agent_end', (event, ctx) => {
    if (ctx.agent.kind !== 'main' || event.willContinue) return
    seen.clear()
    turn = undefined
    if (!current) return
    const msg = event.messages.findLast(m => m.role === 'assistant')
    if (msg?.stopReason === 'aborted' && (current.preparing || current.answering)) return current.close()
    if (current.preparing) return current.prepared()
    if (current.answering) {
      const answer = msg?.stopReason === 'stop' ? msg.content.flatMap(c => c.type === 'text' ? [c.text] : []).join('\n').trim() : undefined
      current.finish(answer, msg?.stopReason === 'error' ? providerError(msg.errorMessage) : undefined)
    }
  })
  for (const event of ['session_shutdown', 'session_switch', 'session_branch', 'session_tree', 'session_clear'] as const) {
    pi.on(event, () => {
      turn = undefined
      seen.clear()
      current?.close()
      lastClosed = undefined
      cancelled.clear()
    })
  }
  pi.registerCommand('teach-save', {
    description: 'Сохранить текущий разбор с позицией и ответами',
    handler: async (_, ctx) => {
      if (!current || current.answering || current.editing) return ctx.ui.notify('Нужен открытый разбор без активного запроса.', 'warning')
      try { ctx.ui.notify(`Сохранено: /teach-resume ${current.save()}`, 'info') }
      catch (error) { ctx.ui.notify(String(error), 'error') }
    },
  })
  pi.registerCommand('teach-list', {
    description: 'Список разборов текущего проекта',
    handler: async (_, ctx) => {
      const root = realpathSync(ctx.cwd)
      const rows = savedIds(root).map(id => {
        try { return `${id}  ${load(root, id, z).topic}` }
        catch { return `${id}  (повреждён)` }
      })
      ctx.ui.notify(rows.join('\n') || 'Нет сохранённых разборов.', 'info')
    },
  })
  pi.registerCommand('teach-resume', {
    description: 'Переоткрыть разбор этой сессии или загрузить сохранённый по ID',
    handler: async (args, ctx) => {
      if (current || !ctx.isIdle()) return ctx.ui.notify('Завершите текущий запрос и закройте разбор через /teach-stop.', 'warning')
      try {
        const root = realpathSync(ctx.cwd)
        const requested = args.trim()
        const remembered = !requested && lastClosed?.root === root ? lastClosed : undefined
        let state: LessonState
        if (remembered) {
          // An interrupted edit may have changed the source; reopen it without showing old explanations.
          state = remembered.stale ? remembered.state : restore(root, snapshot(remembered.state))
        } else {
          const ids = savedIds(root)
          const id = requested ? ids.find(id => id === requested) : ids[0]
          if (!id) return ctx.ui.notify('Разбор не найден. См. /teach-list.', 'warning')
          state = restore(root, load(root, id, z))
        }
        current = lesson(ctx, root, state, false, remembered?.stale)
        ctx.ui.notify(await current.opened, 'info')
      } catch (error) { ctx.ui.notify(String(error), 'error') }
    },
  })
  pi.registerCommand('teach-stop', {
    description: 'Закрыть разбор Teach, в том числе до подключения редактора',
    handler: async () => current?.close(true),
  })
}

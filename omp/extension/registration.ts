import type { ExtensionAPI, ExtensionContext } from '@oh-my-pi/pi-coding-agent'
import type { TeachTurns } from './turns'

const readers = ['read', 'grep', 'glob', 'find', 'todo']
const readLsp = ['definition', 'references', 'hover', 'symbols', 'type_definition', 'implementation', 'diagnostics']

export function registerLifecycle(pi: ExtensionAPI, turns: TeachTurns) {
  pi.on('session_start', (_event, ctx) => turns.advertise(ctx))
  pi.on('message_start', (event, ctx) => turns.messageStart(event, ctx))
  pi.on('context', event => turns.context(event.messages))
  pi.on('input', (event, ctx) => turns.input(event, ctx))
  pi.on('agent_end', (event, ctx) => turns.agentEnd(event, ctx))
  pi.on('tool_call', (event, ctx) => {
    const kind = turns.kind
    if (ctx.agent.kind !== 'main' || !kind) return
    const tool = event.toolName
    const git = turns.activeReview || turns.requiresReview
    const publishing = kind === 'route' || turns.lessons.current?.diving
    if (tool === 'teach_git' && git) return
    if (tool === 'teach_read' && (git || publishing)) return
    if (tool === 'teach_start' && publishing) return
    if (tool === 'teach_append' && kind === 'route') return
    if (!git && readers.includes(tool)) return
    if (!git && tool === 'lsp' && readLsp.includes(String(event.input.action))) return
    return { block: true, reason: 'Teach: только чтение кода и ответ текстом.' }
  })
  const reset = (event: { type: string }, ctx: ExtensionContext) => turns.reset(event.type, ctx)
  pi.on('session_shutdown', reset)
  pi.on('session_switch', reset)
  pi.on('session_branch', reset)
  pi.on('session_tree', reset)
  pi.on('session_clear', reset)
}

export function registerCommands(pi: ExtensionAPI, turns: TeachTurns) {
  const { lessons } = turns
  pi.registerCommand('teach-save', {
    description: 'Сохранить текущий разбор с позицией и ответами',
    handler: async (_, ctx) => lessons.save(ctx),
  })
  pi.registerCommand('teach-list', {
    description: 'Список разборов текущего проекта',
    handler: async (_, ctx) => lessons.list(ctx),
  })
  pi.registerCommand('teach-resume', {
    description: 'Переоткрыть разбор этой сессии или загрузить сохранённый по ID',
    handler: (args, ctx) => lessons.resume(args, ctx),
  })
  pi.registerCommand('teach-stop', {
    description: 'Закрыть разбор Teach, в том числе до подключения редактора',
    handler: async (_, ctx) => {
      if (lessons.current) lessons.current.close(true)
      else if (turns.kind === 'route') ctx.abort()
    },
  })
}

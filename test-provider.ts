// Offline replies for test_omp.py. Only load in its isolated OMP process.
import { readFileSync, watch, writeFileSync } from 'node:fs'
import { AssistantMessageEventStream } from '@oh-my-pi/pi-ai'
import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent'

export default function fixture(pi: ExtensionAPI) {
  const plan = process.env.TEACH_TEST_PLAN
  if (!plan) throw Error('Use test_omp.py')
  const cost = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }
  pi.registerProvider('teach-test', {
    api: 'teach-test', baseUrl: 'https://teach.invalid', apiKey: 'offline',
    models: [{ id: 'fixture', name: 'Fixture', reasoning: false, input: ['text'], cost, contextWindow: 128000, maxTokens: 8192 }],
    streamSimple(model, context, options) {
      const editing = context.messages.some(message => message.role === 'user' &&
        (typeof message.content === 'string' ? message.content : message.content.flatMap(block => block.type === 'text' ? [block.text] : []).join(''))
          .includes('Teach edit worker:'))
      const input = editing ? plan + '.edit' : plan
      const stream = new AssistantMessageEventStream()
      const replies = JSON.parse(readFileSync(input, 'utf8'))
      const reply = replies.shift() ?? { error: 'Unexpected provider request' }
      writeFileSync(input, JSON.stringify(replies))
      const reason = reply.error ? 'error' as const : reply.name ? 'toolUse' as const : 'stop' as const
      const block = reply.name ? { type: 'toolCall', id: crypto.randomUUID(), ...reply } : { type: 'text', text: reply.text || '' }
      const message = { role: 'assistant' as const, api: model.api, provider: model.provider, model: model.id,
        content: [block], stopReason: reason, timestamp: Date.now(), usage: { ...cost, totalTokens: 0, cost: { ...cost, total: 0 } } }
      stream.push({ type: 'start', partial: { ...message, content: [] } })
      const part = { contentIndex: 0, partial: message }
      if (reply.name) {
        stream.push({ type: 'toolcall_start', ...part })
        stream.push({ type: 'toolcall_delta', ...part, delta: JSON.stringify(reply.arguments) })
        stream.push({ type: 'toolcall_end', ...part, toolCall: block })
      } else if (reply.text) {
        stream.push({ type: 'text_start', ...part })
        stream.push({ type: 'text_delta', ...part, delta: reply.text })
        stream.push({ type: 'text_end', ...part, content: reply.text })
      }
      const finish = () => {
        if (reason === 'error') stream.push({ type: 'error', reason, error: { ...message, errorMessage: reply.error } })
        else stream.push({ type: 'done', reason, message })
        stream.end()
      }
      if (reply.hold) {
        const release = () => {
          if (readFileSync(input, 'utf8') !== 'release') return
          watcher.close()
          options?.signal?.removeEventListener('abort', abort)
          finish()
        }
        const watcher = watch(input, release)
        const abort = () => {
          watcher.close()
          if (reply.aborted) writeFileSync(reply.aborted, 'cancelled\n')
          stream.end()
        }
        options?.signal?.addEventListener('abort', abort, { once: true })
        if (reply.waiting) writeFileSync(reply.waiting, 'waiting\n')
        release()
      } else finish()
      return stream
    },
  })
}

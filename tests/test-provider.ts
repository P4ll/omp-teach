// Scripted replies for the isolated OMP processes in tests/test_omp.py and tests/test_nvim.py.
import { readFileSync, writeFileSync } from 'node:fs'
import { createConnection } from 'node:net'
import { AssistantMessageEventStream } from '@oh-my-pi/pi-ai'
import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent'

export default function fixture(pi: ExtensionAPI) {
  const plan = process.env.TEACH_TEST_PLAN
  if (!plan) throw Error('Use tests/test_omp.py or tests/test_nvim.py --offline')
  const cost = { input: 0, output: 0, cacheRead: 0, cacheWrite: 0 }
  pi.registerProvider('teach-test', {
    api: 'teach-test', baseUrl: 'https://teach.invalid', apiKey: 'offline',
    models: [{ id: 'fixture', name: 'Fixture', reasoning: false, input: ['text'], cost, contextWindow: 128000, maxTokens: 8192 }],
    streamSimple(model, context, options) {
      const texts = context.messages.map(message => typeof message.content === 'string' ? message.content :
        message.content.flatMap(block => block.type === 'text' ? [block.text] : []).join(''))
      const editing = context.messages.some((message, index) => message.role === 'user' && texts[index].includes('Teach edit worker:'))
      const input = editing ? plan + '.edit' : plan
      const stream = new AssistantMessageEventStream()
      const replies = JSON.parse(readFileSync(input, 'utf8'))
      let reply = replies.shift() ?? { error: 'Unexpected provider request' }
      if (reply.requireContext && !texts.some(text => text.includes(reply.requireContext))) {
        reply = { error: 'Expected conversation context was not sent to the test provider' }
      }
      writeFileSync(input, JSON.stringify(replies))
      const reason = reply.error ? 'error' as const : reply.name ? 'toolUse' as const : 'stop' as const
      const block = reply.name ? { type: 'toolCall', id: crypto.randomUUID(), name: reply.name, arguments: reply.arguments } : { type: 'text', text: reply.text || '' }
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
        const gate = createConnection(reply.gate ?? input + '.release')
        let command = ''
        const abort = () => {
          gate.destroy()
          if (reply.aborted) writeFileSync(reply.aborted, 'cancelled\n')
          stream.end()
        }
        gate.setEncoding('utf8')
        gate.on('data', chunk => {
          command += chunk
          if (command !== 'release\n') return
          options?.signal?.removeEventListener('abort', abort)
          gate.destroy()
          finish()
        })
        gate.on('error', () => stream.end())
        options?.signal?.addEventListener('abort', abort, { once: true })
        if (reply.waiting) writeFileSync(reply.waiting, 'waiting\n')
      } else finish()
      return stream
    },
  })
}

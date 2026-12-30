import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent'

export function teachSchemas(z: ExtensionAPI['zod']) {
  const range = { file: z.string(), first: z.number().int().positive(), last: z.number().int().positive() }
  return {
    step: z.object({ ...range, title: z.string(), explanation: z.string() }),
    read: {
      name: 'teach_read', label: 'Teach • код', approval: 'read' as const, loadMode: 'essential' as const,
      description: 'Read and pin project lines before publishing a route. Relative path, 1-based inclusive; last may exceed EOF.',
      parameters: z.object(range),
    },
  }
}

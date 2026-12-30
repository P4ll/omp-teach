import { readFileSync, realpathSync, statSync } from 'node:fs'
import { isAbsolute, relative, resolve } from 'node:path'

const max = 2 * 1024 * 1024
export type Change = { file: string; from?: string; before?: string | null; after?: string | null; diff?: string }

type ToolDiff = { path?: string; sourcePath?: string; op?: string; oldText?: string; newText?: string; diff?: string }

export function editDiff(root: string) {
  const changes: Change[] = []
  const writes = new Map<string, { file: string; before: string | null | undefined }>()
  let bytes = 0
  let limited = false
  function projectFile(path: unknown) {
    if (typeof path !== 'string' || /[\x00-\x1f]/.test(path)) return
    const file = relative(root, resolve(root, path))
    if (file && file !== '..' && !file.startsWith('../') && !isAbsolute(file)) return file
  }
  function read(file: string) {
    const path = resolve(root, file)
    try {
      if (!projectFile(realpathSync(path))) return
      const stat = statSync(path)
      if (!stat.isFile() || stat.size > max) return
      const contents = readFileSync(path, 'utf8')
      if (!contents.includes('\0') && !contents.includes('\uFFFD')) return contents
    } catch (error) {
      if ((error as NodeJS.ErrnoException).code === 'ENOENT') return null
    }
  }
  function record(change: Change) {
    if (!change.diff && change.before === change.after && !change.from) return
    const size = Buffer.byteLength(change.diff ?? '') + Buffer.byteLength(change.before ?? '') + Buffer.byteLength(change.after ?? '')
    const previous = changes.findLast(entry => entry.file === change.file)
    if (previous && !previous.diff && !change.diff && !change.from && previous.after === change.before) {
      const total = bytes - Buffer.byteLength(previous.after ?? '') + Buffer.byteLength(change.after ?? '')
      if (total > max) { limited = true; return }
      bytes = total
      previous.after = change.after
      if (!previous.from && previous.before === previous.after) {
        bytes -= 2 * Buffer.byteLength(previous.before ?? '')
        changes.splice(changes.indexOf(previous), 1)
      }
      return
    }
    if (bytes + size > max) { limited = true; return }
    bytes += size
    changes.push(change)
  }
  return {
    changes,
    get limited() { return limited },
    before(id: string, tool: string, path: unknown) {
      if (tool !== 'write') return
      const file = projectFile(path)
      if (file) writes.set(id, { file, before: read(file) })
    },
    after(id: string, tool: string, details: unknown) {
      const write = writes.get(id)
      if (write) {
        writes.delete(id)
        const after = read(write.file)
        if (write.before === undefined || after === undefined) limited = true
        else record({ ...write, after })
      }
      if (tool !== 'edit' || !details || typeof details !== 'object') return
      const result = details as ToolDiff & { perFileResults?: ToolDiff[] }
      for (const item of result.perFileResults ?? [result]) {
        const file = projectFile(item.path)
        const from = projectFile(item.sourcePath)
        if (!file || (item.sourcePath && !from)) continue
        const before = item.op === 'create' ? null : item.oldText
        const after = item.op === 'delete' ? null : item.newText
        if (before !== undefined && after !== undefined) record({ file, from, before, after })
        else if (item.diff) record({ file, from, diff: item.diff })
        else limited = true
      }
    },
  }
}

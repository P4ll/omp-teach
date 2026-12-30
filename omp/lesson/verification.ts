import { reviewSource, type Review } from '../infra/git-review'
import { restore, snapshot } from '../infra/snapshots'
import { source } from '../infra/source'
import { fragment, type Fragment, type Range, type Step } from './route'

export class SourcePins {
  readonly #pins = new Map<string, Map<number, string>>()

  clear() { this.#pins.clear() }

  pin(range: Range, lines: string[]) {
    const { file, first, last } = range
    if (first > lines.length || last < first) throw Error(`Диапазон вне файла (${lines.length} строк)`)
    const pins = this.#pins.get(file) ?? new Map<number, string>()
    this.#pins.set(file, pins)
    return lines.slice(first - 1, last).map((line, i) => {
      pins.set(first + i, line)
      return `${first + i} | ${line}`
    }).join('\n')
  }

  check(root: string, steps: Step[], files: Map<string, string[]>) {
    return steps.map(step => {
      const { file, first, last } = step
      let lines = files.get(file)
      if (!lines) {
        lines = source(root, file)
        files.set(file, lines)
      }
      if (!step.title.trim() || !step.explanation.trim() || first < 1 || last < first || last > lines.length) {
        throw Error(`Неверный шаг ${file}:${first}-${last}`)
      }
      const checked = fragment(step, lines)
      const pins = this.#pins.get(file)
      if (checked.lines.some((line, i) => pins?.get(first + i) !== line)) throw Error(`Сначала проверь teach_read ${file}:${first}-${last}`)
      return checked
    })
  }

  async read(root: string, range: Range, git?: Review) {
    return this.pin(range, git ? await reviewSource(root, git, range.file) : source(root, range.file))
  }

  async verify(root: string, steps: Step[], git?: Review) {
    const files = new Map<string, string[]>()
    if (git) {
      for (const { file } of steps) if (!files.has(file)) files.set(file, await reviewSource(root, git, file))
    }
    const checked = this.check(root, steps, files)
    if (git && checked.length) restore(root, snapshot({ topic: '', frames: [{ index: 1, steps: checked }] }))
    return checked
  }
}

export function isCurrent(root: string, step: Fragment) {
  try {
    restore(root, snapshot({ topic: '', frames: [{ index: 1, steps: [step] }] }))
    return true
  } catch { return false }
}

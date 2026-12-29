import { createHash, randomUUID } from 'node:crypto'
import { mkdirSync, readFileSync, readdirSync, realpathSync, statSync, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { isAbsolute, join, relative, resolve } from 'node:path'
import type { ExtensionAPI } from '@oh-my-pi/pi-coding-agent'

export type Range = { file: string; first: number; last: number }
export type Step = Range & { title: string; explanation: string }
export type Route = { topic: string; steps: Step[] }
export type Fragment = Step & {
  lines: string[]; before: string[]; after: string[]
  history: { question: string; answer: string }[]
}
export type Frame = { steps: Fragment[]; index: number }
export type LessonState = { topic: string; frames: Frame[] }
type SavedStep = Pick<Fragment, 'file' | 'title' | 'explanation' | 'history'> & { marks: string[]; context: string }
type SavedLesson = { topic: string; frames: { index: number; steps: SavedStep[] }[] }

function inside(root: string, path: string) {
  const rel = relative(root, path)
  return rel !== '..' && !rel.startsWith('../') && !isAbsolute(rel)
}

export function source(root: string, file: string) {
  if (isAbsolute(file) || /[\x00-\x1f]/.test(file)) throw Error('Нужен относительный путь к файлу')
  const path = realpathSync(resolve(root, file))
  const stat = statSync(path)
  if (!inside(root, path) || !stat.isFile()) throw Error('Файл вне проекта или не обычный файл')
  if (stat.size > 2 * 1024 * 1024) throw Error('Teach: файл больше 2 МиБ')
  const text = readFileSync(path, 'utf8')
  if (text.includes('\0')) throw Error('Нужен текстовый файл')
  return text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n')
}

export function fragment(step: Step, lines: string[]): Fragment {
  const { first, last } = step
  return { ...step, lines: lines.slice(first - 1, last), history: [],
    before: lines.slice(Math.max(0, first - 4), first - 1), after: lines.slice(last, last + 3) }
}

const hash = (text: string) => createHash('sha256').update(text).digest('hex')
const context = (step: Fragment) => hash(JSON.stringify([step.before, step.after]))

function directory(root: string) {
  const state = process.env.XDG_STATE_HOME || join(homedir(), '.local', 'state')
  const dir = resolve(state, 'omp-teach', hash(root))
  if (inside(root, dir)) throw Error('Задайте XDG_STATE_HOME вне проекта')
  return dir
}

export function snapshot(state: LessonState): SavedLesson {
  const frames = state.frames.map(({ steps, index }) => ({ index, steps: steps.map(step => {
    const { file, title, explanation, history } = step
    return { file, title, explanation, history, marks: step.lines.map(hash), context: context(step) }
  }) }))
  return { topic: state.topic, frames }
}

export function save(root: string, state: LessonState) {
  const dir = directory(root)
  mkdirSync(dir, { recursive: true, mode: 0o700 })
  const id = new Date().toISOString().replace(/[-:.TZ]/g, '') + '-' + randomUUID().slice(0, 8)
  writeFileSync(join(dir, id + '.json'), JSON.stringify(snapshot(state)), { mode: 0o600, flag: 'wx' })
  return id
}

export function savedIds(root: string) {
  try {
    return readdirSync(directory(root)).filter(name => /^\d{17}-[a-f0-9]{8}\.json$/.test(name))
      .sort().reverse().map(name => name.slice(0, -5))
  } catch (error) {
    if ((error as NodeJS.ErrnoException).code === 'ENOENT') return []
    throw error
  }
}

// Only accept names from savedIds, never a path supplied to the slash command.
export function load(root: string, id: string, z: ExtensionAPI['zod']) {
  const step = z.object({ file: z.string(), title: z.string(), explanation: z.string(),
    history: z.array(z.object({ question: z.string(), answer: z.string() })),
    marks: z.array(z.string()), context: z.string() })
  const frame = z.object({ index: z.number().int().positive(), steps: z.array(step) })
  const schema = z.object({ topic: z.string(), frames: z.array(frame) })
  const saved = schema.assert(JSON.parse(readFileSync(join(directory(root), id + '.json'), 'utf8')))
  if (!saved.frames.length || saved.frames.some(f => f.index > f.steps.length || f.steps.some(s => !s.marks.length))) {
    throw Error('Некорректный снимок разбора')
  }
  return saved
}

export function restore(root: string, saved: SavedLesson): LessonState {
  const files = new Map<string, { lines: string[]; marks: string[] }>()
  const frames = saved.frames.map(({ steps, index }) => {
    return { index, steps: steps.map(({ marks, context: expected, history, ...step }) => {
      let file = files.get(step.file)
      if (!file) {
        const lines = source(root, step.file)
        file = { lines, marks: lines.map(hash) }
        files.set(step.file, file)
      }
      const { lines, marks: disk } = file
      let match: Fragment | undefined, exact: Fragment | undefined
      let count = 0
      for (let i = disk.indexOf(marks[0]); i !== -1; i = disk.indexOf(marks[0], i + 1)) {
        if (!marks.every((mark, j) => disk[i + j] === mark)) continue
        match = fragment({ ...step, first: i + 1, last: i + marks.length }, lines)
        count++
        if (context(match) === expected) {
          if (exact) throw Error(`Неоднозначный фрагмент: ${step.file}`)
          exact = match
        }
      }
      const found = count === 1 ? match : exact
      if (!found) throw Error(`Фрагмент изменён или неоднозначен: ${step.file}. Подготовьте разбор заново.`)
      found.history = history
      return found
    }) }
  })
  return { topic: saved.topic, frames }
}

import type { Review } from '../infra/git-review'

export type Range = { file: string; first: number; last: number }
export type Step = Range & { title: string; explanation: string }
export type Fragment = Step & {
  lines: string[]; before: string[]; after: string[]
  history: { question: string; answer: string }[]
}
export type Frame = { steps: Fragment[]; index: number }
export type LessonState = { topic: string; frames: Frame[]; review?: Review }
export type RouteNode = Frame & { id: number; parent?: RouteNode; call?: number }

export function fragment(step: Step, lines: string[]): Fragment {
  const { first, last } = step
  return { ...step, lines: lines.slice(first - 1, last), history: [],
    before: lines.slice(Math.max(0, first - 4), first - 1), after: lines.slice(last, last + 3) }
}

export function sameStep(previous: Fragment, next: Fragment) {
  return previous.file === next.file && previous.explanation === next.explanation &&
    previous.lines.length === next.lines.length && previous.lines.every((line, i) => line === next.lines[i])
}

export const panelFrame = (node: RouteNode) => ({ frame: node.id, index: node.index, steps: node.steps })

export class RouteState {
  readonly #nodes = new Map<number, RouteNode>()
  readonly #main: RouteNode
  #current: RouteNode

  constructor(readonly state: LessonState) {
    this.#main = this.#current = this.add(state.frames[0])
    for (let i = 1; i < state.frames.length; i++) {
      this.#current = this.add(state.frames[i], this.#current, this.#current.index)
    }
    this.select(this.#current, this.#current.index)
  }

  get file() { return this.#current.steps[this.#current.index - 1].file }

  add(frame: Frame, parent?: RouteNode, call?: number) {
    const node = { id: this.#nodes.size + 1, steps: frame.steps, index: frame.index, parent, call }
    this.#nodes.set(node.id, node)
    return node
  }

  node(id: number) { return this.#nodes.get(id) }

  capture() { return [...this.#nodes.values()] }

  select(node: RouteNode, index: number) {
    node.index = index
    this.#current = node
    const active = [node]
    for (let child = node; child.parent; child = child.parent) {
      child.parent.index = child.call!
      active.unshift(child.parent)
    }
    this.state.frames = active
  }

  panelPosition() {
    const parents = (this.state.frames as RouteNode[]).slice(0, -1).map(panelFrame)
    return { ...panelFrame(this.#current), parents }
  }

  append(steps: Fragment[]) {
    this.#main.steps.push(...steps)
    return this.#main.id
  }

  apply(frames: RouteNode[], updated: Fragment[][]) {
    updated.forEach((steps, i) => {
      const frame = frames[i]
      steps.forEach((next, j) => {
        const previous = frame.steps[j]
        if (sameStep(previous, next)) next.history = previous.history
      })
      frame.steps = steps
    })
  }
}

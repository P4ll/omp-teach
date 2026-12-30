import { execFile } from 'node:child_process'
import { lstat } from 'node:fs/promises'
import { join } from 'node:path'
import { promisify } from 'node:util'

const exec = promisify(execFile)
const oid = /^[a-f0-9]{40}(?:[a-f0-9]{24})?$/
const max = 2 * 1024 * 1024

export type Review = { base: string; head: string; fork: string; dirty: boolean }

export function reviewBase(topic: string) {
  const text = topic.trim().replace(/^\/skill:teach(?:\s+|$)/, '')
  const match = text.match(/^(.+?)\s+(?:относительно|по сравнению с|against|relative to|compared (?:with|to)|vs\.?|с|to|with)(?:\s+|$)(.*)$/is)
  if (!match) return
  const [, subject, target] = match
  const russian = /^(?:(?:объясни|покажи|разбери|сравни|расскажи),?\s+)?(?:(?:изменения|коммиты|разницу|что изменилось)\s+(?:(?:в|на)\s+)?)?(?:(?:текущ|эт|наш|мо)[а-я]+\s+)?ветк[а-я]+$/iu
  const english = /^(?:please\s+)?(?:(?:explain|show(?: me)?|review|compare|summari[sz]e)\s+)?(?:the\s+)?(?:(?:changes|commits|diff|what changed)\s+(?:in|on|of|for)\s+)?(?:(?:the current|current|this|my|our|feature|git)\s+)?branch(?:\s+(?:changes|commits|diff))?$/i
  if (!russian.test(subject) && !english.test(subject)) return
  return checkBase(target.trim().replace(/[.?]$/, '').replace(/^`([^`]+)`$/, '$1'))
}

function checkBase(base: string) {
  if (!/^[a-zA-Z0-9_][a-zA-Z0-9._/-]*$/.test(base) || base.endsWith('.') || base.includes('..') ||
      base.split('/').some(p => !p || p.startsWith('.') || p.toLowerCase().endsWith('.lock'))) {
    throw Error('Укажите одну базовую ветку, например: Объясни изменения текущей ветки относительно master')
  }
  return base
}

async function git(root: string, args: string[], limit = max) {
  // Do not inherit alternate repositories, config injection or external diff settings from the shell.
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('GIT_')))
  Object.assign(env, { LC_ALL: 'C', GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null', GIT_ATTR_NOSYSTEM: '1',
    GIT_NO_REPLACE_OBJECTS: '1', GIT_GRAFT_FILE: '/dev/null', GIT_NO_LAZY_FETCH: '1', GIT_ALLOW_PROTOCOL: '', GIT_OPTIONAL_LOCKS: '0' })
  return (await exec('/usr/bin/git', ['--no-pager', '--literal-pathspecs', '-c', 'core.fsmonitor=false', '-c', 'core.untrackedCache=false',
    '-c', 'core.hooksPath=/dev/null', '-c', 'core.attributesFile=/dev/null', '-c', 'diff.autoRefreshIndex=false', ...args],
    { cwd: root, env, timeout: 5000, maxBuffer: limit })).stdout
}

async function revision(root: string, ref: string) {
  const value = (await git(root, ['show-ref', '--verify', '--hash', '--', ref], 4096).catch(() => '')).trim()
  if (oid.test(value)) return value
}

async function worktreeChanged(root: string, head: string) {
  if (await git(root, ['diff', '--cached', '--no-ext-diff', '--no-textconv', '--no-renames',
    '--ignore-submodules=none', '-O/dev/null', '--name-only', head, '--'])) return true
  if (await git(root, ['ls-files', '--others', '--exclude-standard', '--directory', '--no-empty-directory', '-z'])) return true
  // shortcut: mismatched/racy metadata and submodules mean “possibly dirty”; don't refresh the index, which can run clean filters.
  const index = (await git(root, ['rev-parse', '--path-format=absolute', '--git-path', 'index'])).replace(/\n$/, '')
  const { mtimeNs: indexMtime } = await lstat(index, { bigint: true })
  const entries = await git(root, ['ls-files', '--stage', '--debug', '-z'], 32 * max)
  const row = /(100644|100755|120000) [a-f0-9]+ 0\t([^\0]+)\0  ctime: (\d+):(\d+)\n  mtime: (\d+):(\d+)\n  dev: \d+\tino: (\d+)\n  uid: \d+\tgid: \d+\n  size: (\d+)\tflags: [a-f0-9]+\n/y
  const checks: Promise<boolean>[] = []
  while (row.lastIndex < entries.length) {
    const match = row.exec(entries)
    if (!match) return true
    const [, mode, path, cs, cn, ms, mn, inode, size] = match
    if (path.includes('\uFFFD')) return true
    checkPath(path)
    checks.push(lstat(join(root, path), { bigint: true }).then(stat =>
      stat.mtimeNs < indexMtime &&
      stat.mtimeNs === BigInt(ms) * 1_000_000_000n + BigInt(mn) &&
      stat.ctimeNs === BigInt(cs) * 1_000_000_000n + BigInt(cn) &&
      (stat.ino & 0xffffffffn) === BigInt(inode) &&
      stat.size === BigInt(size) &&
      (mode === '120000' ? stat.isSymbolicLink() : stat.isFile() && Boolean(stat.mode & 0o100n) === (mode === '100755')),
    () => false))
    if (checks.length === 64) {
      if ((await Promise.all(checks)).includes(false)) return true
      checks.length = 0
    }
  }
  return (await Promise.all(checks)).includes(false)
}

export async function prepareReview(root: string, base: string): Promise<Review> {
  checkBase(base)
  if ((await git(root, ['rev-parse', '--show-prefix', '--is-inside-work-tree']).catch(() => '')).trim() !== 'true') {
    throw Error('Откройте OMP в корне Git-репозитория.')
  }
  const [head, local] = await Promise.all([revision(root, 'HEAD'), revision(root, `refs/heads/${base}`)])
  if (!head) throw Error('В проекте нет коммита HEAD.')
  const branch = local ?? (base.includes('/') ? await revision(root, `refs/remotes/${base}`) : undefined)
  if (!branch) throw Error(`Базовая ветка «${base}» не найдена.`)
  const fork = (await git(root, ['merge-base', branch, head], 4096).catch(() => '')).trim()
  if (!oid.test(fork)) throw Error(`У HEAD и «${base}» нет общего предка.`)
  const summary = await reviewDiff(root, { base, head, fork, dirty: false }, undefined, true)
  if (!summary) throw Error(`Нет изменений ветки относительно «${base}».`)
  return { base, head, fork, dirty: await worktreeChanged(root, head).catch(() => true) }
}

export async function reviewDiff(root: string, { head, fork }: Review, file?: string, summary = false) {
  if (!oid.test(head) || !oid.test(fork)) throw Error('Некорректный снимок Git')
  if (file !== undefined) checkPath(file)
  try {
    return await git(root, [`--attr-source=${head}`, 'diff', '--no-ext-diff', '--no-textconv', '--no-color', '--no-relative',
      '--submodule=short', '-O/dev/null', '--find-renames', ...(summary ? ['--name-status'] : ['--unified=3']),
      fork, head, '--', ...(file ? [file] : [])], 256 * 1024)
  } catch (error) {
    if (String(error).includes('unknown option: --attr-source=')) throw Error('Для разбора ветки нужен Git 2.43 или новее.')
    throw Error('Не удалось прочитать diff (до 256 КиБ за запрос). Уточните путь к одному файлу.')
  }
}

function checkPath(file: string) {
  if (!file || /[\x00-\x1f\x7f\\]|^[a-z]:|(?:^|\/)\.{0,2}(?:\/|$)/i.test(file)) throw Error('Нужен относительный путь в Git')
}

export async function reviewSource(root: string, review: Review, file: string) {
  checkPath(file)
  if (!oid.test(review.head)) throw Error('Некорректный снимок Git')
  const text = await git(root, ['cat-file', 'blob', `${review.head}:${file}`]).catch(() => { throw Error('Нет текстового файла в HEAD (до 2 МиБ)') })
  if (text.includes('\0')) throw Error('Нужен текстовый файл')
  return text.replace(/^\uFEFF/, '').replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n')
}

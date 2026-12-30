import { readFileSync, realpathSync, statSync } from 'node:fs'
import { isAbsolute, relative, resolve } from 'node:path'

export function inside(root: string, path: string) {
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

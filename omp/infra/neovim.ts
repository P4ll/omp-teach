import { execFile } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { promisify } from 'node:util'

const exec = promisify(execFile)

async function findEditor(root: string) {
  const uid = process.getuid?.()
  if (uid === undefined) return
  const { stdout } = await exec('/usr/sbin/lsof', ['-a', '-u', String(uid), '-c', 'nvim', '-U', '-Fn0'],
    { timeout: 1500 }).catch(() => ({ stdout: '' }))
  const paths = new Set(Array.from(stdout.matchAll(/\0n(\/[^\0]+)\0/g), match => match[1]))
  const probe = `luaeval("#vim.api.nvim_list_uis() > 0 and vim.json.encode({vim.fn.getpid(), vim.uv.fs_realpath(vim.fn.getcwd()) or ''}) or ''")`
  const candidates = await Promise.all(Array.from(paths, async path => {
    try {
      const { stdout } = await exec('nvim', ['--server', path, '--remote-expr', probe], { timeout: 1500 })
      if (!stdout) return
      const [pid, cwd]: [number, string] = JSON.parse(stdout)
      return { pid, cwd, path }
    } catch { /* Socket closed, unresponsive, or not a Neovim RPC server. */ }
  }))

  const editors = [...new Map(candidates.flatMap(editor => editor ? [[editor.pid, editor] as const] : [])).values()]
  if (editors.length === 1) return editors[0].path
  const matches = editors.filter(editor => editor.cwd === root)
  if (matches.length === 1) return matches[0].path
}

export const editorCommand = (socket: string) =>
  `env OMP_TEACH_SOCKET=${socket} nvim -c "lua require('omp_teach').connect(vim.env.OMP_TEACH_SOCKET,true)"`

export async function launchEditor(root: string, socket: string, stopped: () => boolean, fail: () => void) {
  const linked = process.env.NVIM || await findEditor(root)
  if (stopped()) return
  if (linked) {
    // socket comes exclusively from mkdtemp, never from the project or model.
    const expr = `luaeval("require('omp_teach').connect(_A)", '${socket}')`
    execFile('nvim', ['--server', linked, '--remote-expr', expr], { timeout: 5000 }, err => { if (err) fail() })
  } else if (process.env.ORCA_TERMINAL_HANDLE) {
    execFile(process.env.ORCA_CLI_COMMAND || 'orca', [
      'terminal', 'create', '--environment', 'local', '--worktree', 'current', '--title', 'Teach — Neovim',
      '--command', editorCommand(socket), '--focus',
    ], { timeout: 5000 }, err => { if (err) fail() })
  } else {
    // macOS uses separate associations for .command and public.unix-executable.
    const script = socket + '-launch'
    writeFileSync(script, `#!/bin/sh\nexport PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"\nexec ${editorCommand(socket)}\n`, { mode: 0o700 })
    execFile('/usr/bin/open', [script], err => { if (err) fail() })
  }
}

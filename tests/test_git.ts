import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'bun:test'
import { prepareReview, reviewBase, reviewDiff, reviewSource } from '../omp/infra/git-review'

async function fixture(run: (root: string, git: (...args: string[]) => string) => Promise<void>) {
  const root = mkdtempSync(join(tmpdir(), 'teach-git-'))
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith('GIT_')))
  Object.assign(env, { GIT_CONFIG_NOSYSTEM: '1', GIT_CONFIG_GLOBAL: '/dev/null' })
  const git = (...args: string[]) => execFileSync('/usr/bin/git', ['-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
    '-c', 'commit.gpgsign=false', ...args], { cwd: root, env, encoding: 'utf8', stdio: ['ignore', 'pipe', 'pipe'] }).trim()
  try {
    git('init', '-q', '-b', 'master', '--template=')
    await run(root, git)
  } finally {
    rmSync(root, { recursive: true, force: true })
  }
}

test('recognizes branch requests, not unrelated comparisons', () => {
  for (const [request, base] of [
    ['/skill:teach Объясни изменения текущей ветки относительно master', 'master'],
    ['Расскажи, что изменилось в этой ветке по сравнению с `origin/main`.', 'origin/main'],
    ['Сравни текущую ветку с master', 'master'],
    ['Please explain the changes on this branch relative to `origin/main`.', 'origin/main'],
    ['Compare this branch to master', 'master'],
    ['What changed on this branch vs. master?', 'master'],
  ]) assert.equal(reviewBase(request), base, request)
  for (const request of [
    'Объясни ветки условного оператора относительно потока данных',
    'Compare branch prediction with pipeline stalls',
    'Show changes in the database schema compared to the diagram',
    'See changes to the current branch against main in the appendix',
  ]) assert.equal(reviewBase(request), undefined, request)
  for (const target of ['', 'main and dev', 'main~1', 'origin//main', '--all']) {
    assert.throws(() => reviewBase(`Compare this branch to ${target}`), /одну базовую ветку/)
  }
})

test('compares the divergent branch from its real fork and never runs Git extensions', async () => {
  await fixture(async (root, git) => {
    const path = '[feature].txt'
    const write = (name: string, data: string) => writeFileSync(join(root, name), data)
    write(path, 'base\n')
    write('.gitignore', 'ignored\n')
    git('add', '.')
    git('commit', '-qm', 'fork')
    const fork = git('rev-parse', 'HEAD')
    git('switch', '-qc', 'topic')
    write(path, 'head\n')
    write('.gitattributes', '*.txt diff=marker filter=marker\n')
    mkdirSync(join(root, 'cache'))
    for (let i = 0; i < 65; i++) write(`cache/${i}`, 'cached\n')
    symlinkSync(path, join(root, 'link'))
    git('add', '.')
    git('commit', '-qm', 'topic changes')
    const head = git('rev-parse', 'HEAD')
    git('switch', '-q', 'master')
    write('base-only.txt', 'base branch change\n')
    git('add', '.')
    git('commit', '-qm', 'base branch changes')
    git('update-ref', 'refs/remotes/origin/main', 'HEAD')
    git('switch', '-q', 'topic')
    write('ignored', 'ignore me\n')

    const trap = join(root, '.git', 'tripwire')
    writeFileSync(trap, '#!/bin/sh\nprintf invoked > "$0.invoked"\nexit 1\n', { mode: 0o755 })
    git('config', 'core.fsmonitor', trap)
    const command = `'${trap.replaceAll("'", "'\\''")}'`
    for (const option of ['diff.external', 'diff.marker.command', 'diff.marker.textconv',
      'filter.marker.clean', 'filter.marker.smudge', 'filter.marker.process']) git('config', option, command)
    git('config', 'filter.marker.required', 'true')
    mkdirSync(join(root, '.git', 'hooks'))
    const hook = join(root, '.git', 'hooks', 'post-index-change')
    writeFileSync(hook, '#!/bin/sh\nprintf invoked > "$0.invoked"\n', { mode: 0o755 })

    const indexPath = join(root, '.git', 'index')
    const before = readFileSync(indexPath)
    const indexTime = statSync(indexPath, { bigint: true }).mtimeNs
    const clean = await prepareReview(root, 'master')
    assert.deepEqual(clean, { base: 'master', head, fork, dirty: false })
    assert.equal((await prepareReview(root, 'origin/main')).fork, fork)
    assert.deepEqual(await reviewSource(root, clean, path), ['head'])
    const summary = await reviewDiff(root, clean, undefined, true)
    assert.match(summary, /M\t\[feature\]\.txt/)
    assert.doesNotMatch(summary, /base-only/)
    const patch = await reviewDiff(root, clean, path)
    assert.match(patch, /-base\n\+head/)
    assert.equal(await reviewDiff(root, clean, '*.txt'), '')

    write(path, 'edit\n')
    assert.equal((await prepareReview(root, 'master')).dirty, true)
    write('.gitattributes', '*.txt -diff\n')
    const dirty = await prepareReview(root, 'master')
    assert.equal(dirty.dirty, true)
    assert.equal(await reviewDiff(root, dirty, path), patch)
    assert.deepEqual(await reviewSource(root, dirty, path), ['head'])
    assert.deepEqual(readFileSync(indexPath), before)
    assert.equal(statSync(indexPath, { bigint: true }).mtimeNs, indexTime)
    assert.equal(existsSync(`${trap}.invoked`), false)
    assert.equal(existsSync(`${hook}.invoked`), false)
  })
})

test('warns for staged, unstaged, and untracked changes independently', async () => {
  await fixture(async (root, git) => {
    writeFileSync(join(root, 'file'), 'base\n')
    git('add', '.')
    git('commit', '-qm', 'base')
    git('switch', '-qc', 'topic')
    writeFileSync(join(root, 'file'), 'head\n')
    git('commit', '-qam', 'head')
    assert.equal((await prepareReview(root, 'master')).dirty, false)
    writeFileSync(join(root, 'file'), 'edit\n')
    assert.equal((await prepareReview(root, 'master')).dirty, true)
    git('add', 'file')
    assert.equal((await prepareReview(root, 'master')).dirty, true)
    git('reset', '--hard', '-q', 'HEAD')
    writeFileSync(join(root, 'extra'), 'new\n')
    assert.equal((await prepareReview(root, 'master')).dirty, true)
  })
})

test('rejects empty comparisons, wrong branches, and non-relative paths', async () => {
  await fixture(async (root, git) => {
    await assert.rejects(prepareReview(root, 'master'), /нет коммита HEAD/)
    git('commit', '--allow-empty', '-qm', 'base')
    await assert.rejects(prepareReview(root, 'master'), /Нет изменений ветки/)
    git('update-ref', 'refs/tags/refs/heads/absent', 'HEAD')
    await assert.rejects(prepareReview(root, 'absent'), /не найдена/)
    await assert.rejects(prepareReview(root, 'master~1'), /одну базовую ветку/)
    git('update-ref', 'refs/heads/unrelated', git('commit-tree', 'HEAD^{tree}', '-m', 'unrelated'))
    await assert.rejects(prepareReview(root, 'unrelated'), /нет общего предка/)
    git('switch', '-qc', 'topic')
    mkdirSync(join(root, 'nested'))
    writeFileSync(join(root, 'nested', 'file'), 'content\n')
    git('add', '.')
    git('commit', '-qm', 'topic')
    await assert.rejects(prepareReview(join(root, 'nested'), 'master'), /в корне Git/)
    const review = await prepareReview(root, 'master')
    for (const path of ['', '../nested/file', 'nested/../nested/file', 'nested//file', '/nested/file', 'C:\\nested\\file', 'file\0']) {
      await assert.rejects(reviewDiff(root, review, path), /относительный путь/)
      await assert.rejects(reviewSource(root, review, path), /относительный путь/)
    }
  })
})

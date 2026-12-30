"""Exercise installer migration and the installed plugin with real Neovim and private Unix peers."""
import contextlib
import hashlib
import json
import os
from pathlib import Path
import socket
import socketserver
import subprocess
import tempfile
import threading

BASE = Path(__file__).resolve().parents[1]
PID = os.getpid()
SETUP = r'''
local notes = {}
vim.notify = function(message) notes[#notes + 1] = message end
local function expect(fragment)
  assert(vim.wait(4000, function()
    for i, text in ipairs(notes) do
      if text:find(fragment, 1, true) then table.remove(notes, i); return true end
    end
  end), fragment .. ': ' .. vim.inspect(notes))
end
local function edit(path) vim.cmd.edit(vim.fn.fnameescape(path)) end
local function keys(sequence) vim.api.nvim_feedkeys(vim.keycode(sequence), 'mx', false) end
local function line(n) vim.api.nvim_win_set_cursor(0, { n, 0 }) end
edit(vim.env.TEACH_TEST_FILE)
'''


class Profile:
    def __init__(self, tmp):
        self.env = dict(os.environ, HOME=str(tmp), XDG_CONFIG_HOME=str(tmp / 'config'),
                        XDG_DATA_HOME=str(tmp / 'data'), XDG_STATE_HOME=str(tmp / 'state'),
                        XDG_CACHE_HOME=str(tmp / 'cache'), PI_CODING_AGENT_DIR=str(tmp / 'agent'), NVIM_APPNAME='nvim-test')
        self.config = tmp / 'config/nvim-test'
        agent = tmp / 'agent'
        self.module = self.config / 'lua/omp_teach'
        self.plugin = self.config / 'plugin/omp_teach.lua'
        self.extension = agent / 'extensions/teach.ts'
        skill = {agent / 'skills/teach/SKILL.md': BASE / 'teach/SKILL.md'}
        self.targets = {**skill, self.module: BASE / 'nvim/lua/omp_teach',
                        self.plugin: BASE / 'nvim/plugin/omp_teach.lua', self.extension: BASE / 'omp/index.ts'}
        self.old_module = self.config / 'lua/omp_teach.lua'
        self.legacy = {**skill, self.old_module: BASE / 'omp_teach.lua',
                       self.plugin: BASE / 'omp_teach_plugin.lua', self.extension: BASE / 'index.ts'}

    def install(self, *args, check=True):
        return subprocess.run(['sh', str(BASE / 'install.sh'), *args], env=self.env, check=check,
                              capture_output=True, text=True, timeout=5)

    def refused(self, path):
        result = self.install(check=False)
        assert result.returncode and str(path) in result.stderr, result

    def installed(self):
        assert all(path.readlink() == source and path.exists() for path, source in self.targets.items()), self.targets
        assert self.module.is_dir() and (self.module / 'init.lua').is_file()
        assert not self.old_module.exists() and not self.old_module.is_symlink()

    def removed(self):
        assert all(not path.exists() and not path.is_symlink() for path in self.targets.keys() | self.legacy.keys())


def installer(profile):
    for conflict in (profile.old_module, profile.plugin, profile.extension):
        conflict.parent.mkdir(parents=True, exist_ok=True)
        conflict.write_text('foreign')
        profile.refused(conflict)
        assert not any(p.is_symlink() for p in profile.targets), profile.targets
        profile.install('remove')
        assert conflict.read_text() == 'foreign'
        conflict.unlink()

    profile.module.mkdir()
    sentinel = profile.module / 'init.lua'
    sentinel.write_text('foreign module')
    profile.refused(profile.module)
    profile.install('remove')
    assert sentinel.read_text() == 'foreign module'
    sentinel.unlink()
    profile.module.rmdir()

    profile.plugin.parent.rmdir()
    profile.plugin.parent.symlink_to(profile.module.parent)
    profile.refused(profile.old_module)
    assert not any(p.is_symlink() for p in profile.targets), profile.targets
    profile.plugin.parent.unlink()

    profile.install()
    profile.installed()
    inodes = {path: path.lstat().st_ino for path in profile.targets}
    profile.install('install')
    profile.installed()
    assert all(path.lstat().st_ino == inode for path, inode in inodes.items())
    for _ in range(2):
        profile.install('remove')
        profile.removed()


def upgrade(profile):
    for path, source in profile.legacy.items():
        path.symlink_to(source)
    profile.extension.unlink()
    foreign = profile.extension.parent / 'missing'
    profile.extension.symlink_to(foreign)
    profile.refused(profile.extension)
    assert profile.extension.readlink() == foreign
    assert all(path.readlink() == source for path, source in profile.legacy.items() if path != profile.extension)
    assert not profile.module.exists() and not profile.module.is_symlink()
    profile.extension.unlink()
    profile.extension.symlink_to(profile.legacy[profile.extension])
    profile.install()
    profile.installed()
    profile.install('remove')
    profile.removed()

    for path, source in profile.legacy.items():
        path.symlink_to(source)
    profile.install('remove')
    profile.removed()


def wire(message):
    return (json.dumps(message, ensure_ascii=False) + '\n').encode()


@contextlib.contextmanager
def peer(path, reply):
    messages, errors = [], []

    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(5)
            try:
                message = json.loads(self.rfile.readline(8193))
                messages.append(message)
                reply(self, message)
            except Exception as error:
                errors.append(error)

    with socketserver.ThreadingUnixStreamServer(str(path), Handler) as server:
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02})
        thread.start()
        try:
            yield messages
        finally:
            server.shutdown()
            thread.join()
            server.server_close()
            path.unlink()
        assert not errors, errors


def dispatcher(handler, message):
    if message['type'] == 'probe':
        handler.request.sendall(wire({'pid': PID}))
    else:
        handler.request.sendall(wire({'error': 'Тестовый ответ OMP'}))
    assert handler.rfile.read(1) == b'', 'Neovim did not close the request'


class Launcher:
    def __init__(self, tmp, profile):
        self.tmp, self.profile = tmp, profile
        self.root, self.other, self.runtime = tmp / 'project one', tmp / 'project one-other', tmp / 'sock dir'
        self.root.mkdir()
        self.other.mkdir()
        self.runtime.mkdir(mode=0o700)
        self.file, outside = self.root / 'source code.txt', self.other / 'outside.txt'
        self.file.write_text('first\nsecond\nthird\nfourth\nfifth\n')
        outside.write_text('outside\n')
        (self.root / 'symlink.txt').symlink_to(outside)
        self.probe = {'type': 'probe', 'root': str(self.root)}
        self.env = dict(profile.env, OMP_TEACH_RUNTIME=str(self.runtime) + '/', TEACH_TEST_FILE=str(self.file),
                        TEACH_TEST_OUTSIDE=str(outside), TEACH_TEST_SCRIPT=str(tmp / 'test.lua'))
        self.env.pop('NVIM', None)
        self.env.pop('NVIM_LISTEN_ADDRESS', None)

    def address(self, index, root=None):
        project = hashlib.sha256(os.fsencode(root or self.root)).hexdigest()[:20]
        return self.runtime / f'{project}-{PID}-{index:06x}'

    def peer(self, reply=dispatcher, *, index=1, root=None):
        return peer(self.address(index, root), reply)

    def launch(self, first=1, last=1, visual=False):
        return dict(self.probe, type='launch', file=str(self.file), first=first, last=last, visual=visual)

    def nvim(self, code, init=''):
        init_path = self.profile.config / 'init.lua'
        init_path.write_text("vim.g.mapleader = ','\n" + init)
        Path(self.env['TEACH_TEST_SCRIPT']).write_text(SETUP + code)
        result = subprocess.run(['nvim', '--headless', '-n', '-i', 'NONE', '-u', str(init_path), '-c',
                                 'lua local ok, err = pcall(dofile, vim.env.TEACH_TEST_SCRIPT); '
                                 'if not ok then io.stderr:write(tostring(err), "\\n"); vim.cmd.cquit() end',
                                 '-c', 'qa!'], cwd=self.root, env=self.env, capture_output=True, text=True, timeout=12)
        assert result.returncode == 0 and not result.stderr, result


def selection(editor):
    stale = editor.address(2)
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(stale))

    with editor.peer(index=3, root=editor.other) as foreign:
        editor.nvim("vim.cmd.TeachHere(); expect('Нет активной сессии OMP')")
        with editor.peer() as seen:
            editor.nvim('''
line(3); keys(',t'); expect('Тестовый ответ OMP')
line(4); vim.cmd.TeachHere(); expect('Тестовый ответ OMP')
vim.cmd('2,5TeachHere'); expect('Тестовый ответ OMP')
line(1); keys('Vjj,t'); expect('Тестовый ответ OMP')
assert(vim.fn.mode() == 'n')
line(5); keys('Vkk,t'); expect('Тестовый ответ OMP')
assert(vim.fn.mode() == 'n')
''')
            selections = [(3, 3, False), (4, 4, False), (2, 5, True), (1, 3, True), (3, 5, True)]
            assert seen == [message for bounds in selections for message in (editor.probe, editor.launch(*bounds))], seen
        assert foreign == [], foreign
    assert stale.is_socket(), 'Neovim must not unlink sockets it does not own'

    with editor.peer() as seen, editor.peer(index=4) as second:
        editor.nvim("vim.cmd.TeachHere(); expect('Найдено несколько сессий OMP')")
        assert seen == second == [editor.probe], (seen, second)


def isolation(editor):
    with editor.peer() as seen:
        editor.nvim('''
vim.cmd.enew(); vim.cmd.TeachHere(); expect('Нужен сохранённый')
edit('not yet saved.txt'); vim.cmd.TeachHere(); expect('Нужен сохранённый')
edit(vim.env.TEACH_TEST_OUTSIDE); vim.cmd.TeachHere(); expect('вне проекта')
edit('symlink.txt'); vim.cmd.TeachHere(); expect('вне проекта')
edit(vim.env.TEACH_TEST_FILE); vim.api.nvim_buf_set_lines(0, 0, 1, false, { 'changed' })
vim.cmd.TeachHere(); expect('Нужен сохранённый')
''')
        editor.runtime.chmod(0o755)
        editor.nvim("vim.cmd.TeachHere(); expect('права 0700')")
        editor.runtime.chmod(0o700)
        alias = editor.tmp / 'alias'
        alias.symlink_to(editor.runtime, target_is_directory=True)
        editor.nvim(f"vim.env.OMP_TEACH_RUNTIME = '{alias}/'; vim.cmd.TeachHere(); expect('права 0700')")
        assert seen == [], seen

    def wrong_project(handler, _message):
        handler.request.sendall(wire({'error': 'Сессия OMP относится к другому проекту.'}))
        assert handler.rfile.read(1) == b''

    with editor.peer(wrong_project) as seen:
        editor.nvim("vim.cmd.TeachHere(); expect('Нет активной сессии OMP')")
        assert seen == [editor.probe], seen


def connection_failures(editor):
    def stall(handler, _message):
        assert handler.rfile.read(1) == b'', 'Neovim did not close the timed-out probe'

    with editor.peer(stall) as seen:
        editor.nvim('''
vim.cmd.TeachHere()
vim.schedule(function() vim.notify('Редактор отвечает') end)
expect('Редактор отвечает'); expect('Соединение с OMP прервано')
''')
        assert seen == [editor.probe], seen

    def disconnect(handler, message):
        if message['type'] == 'probe':
            return dispatcher(handler, message)
        handler.request.sendall(wire({'pending': True}))
        handler.request.shutdown(socket.SHUT_WR)
        assert handler.rfile.read(1) == b''

    with editor.peer(disconnect) as seen:
        editor.nvim('''
vim.cmd.TeachHere(); keys(',t'); expect('Запрос на разбор уже выполняется')
expect('OMP готовит разбор'); expect('Соединение с OMP прервано')
vim.cmd.TeachHere(); expect('Соединение с OMP прервано')
''')
        assert seen == [editor.probe, editor.launch()] * 2, seen


def lesson_handoff(editor):
    ui = editor.tmp / 'lesson socket'
    ready_file = editor.tmp / 'ready'
    editor.env['TEACH_TEST_READY'] = str(ready_file)

    def open_lesson(handler, message):
        if message['type'] == 'probe':
            return dispatcher(handler, message)
        handler.request.sendall(wire({'pending': True}) + wire({'socket': str(ui)}))
        assert handler.rfile.read(1) == b''

    def show_lesson(listener):
        with listener.accept()[0] as conn:
            conn.settimeout(5)
            conn.sendall(wire({'id': 'test', 'root': str(editor.root), 'frame': 1, 'index': 1, 'steps': [
                {'file': editor.file.name, 'first': 1, 'last': 1, 'lines': ['first'], 'title': 'Test', 'explanation': 'Lesson'}]}))
            with conn.makefile('rb') as reader:
                ready_file.write_bytes(reader.readline(8193))
                reader.read()

    with editor.peer(open_lesson) as seen, socket.socket(socket.AF_UNIX) as listener:
        listener.settimeout(5)
        listener.bind(str(ui))
        listener.listen()
        lesson = threading.Thread(target=show_lesson, args=(listener,))
        lesson.start()
        try:
            editor.nvim('''
vim.cmd.TeachHere(); expect('OMP готовит разбор')
assert(vim.wait(4000, function() return vim.uv.fs_stat(vim.env.TEACH_TEST_READY) end), vim.inspect(notes))
assert(#vim.api.nvim_list_tabpages() == 2)
''')
        finally:
            lesson.join()
        assert json.loads(ready_file.read_bytes()) == {'id': 'test', 'type': 'ready'}
        assert seen == [editor.probe, editor.launch()], seen


def registration(editor):
    editor.nvim("vim.cmd.TeachToggle(); keys(',T'); assert(vim.g.toggles == 2)",
                "package.loaded.omp_teach = { toggle = function() vim.g.toggles = (vim.g.toggles or 0) + 1 end }\n")
    editor.nvim('''
vim.cmd.TeachHere(); vim.cmd.TeachToggle(); keys(',t'); keys(',T'); keys('V,t')
assert(vim.g.foreign == 5, vim.inspect(vim.g.foreign))
''', '''
local function foreign() vim.g.foreign = (vim.g.foreign or 0) + 1 end
vim.api.nvim_create_user_command('TeachHere', foreign, {})
vim.api.nvim_create_user_command('TeachToggle', foreign, {})
vim.keymap.set({ 'n', 'x' }, '<leader>t', foreign)
vim.keymap.set('n', '<leader>T', foreign)
''')


def run(tmp):
    profile = Profile(tmp)
    installer(profile)
    upgrade(profile)
    profile.install()
    editor = Launcher(tmp, profile)
    selection(editor)
    isolation(editor)
    connection_failures(editor)
    lesson_handoff(editor)
    registration(editor)


if __name__ == '__main__':
    with tempfile.TemporaryDirectory(prefix='teach ', dir='/tmp') as folder:
        run(Path(folder).resolve())
    print('PASS: installer conflicts and upgrades, Neovim entrypoints, project isolation, Unix-socket cleanup and real lesson handoff')

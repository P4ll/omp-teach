"""Run a real Neovim TUI on a private PTY. --live replaces the fixture peer with OMP RPC."""
import argparse
import json
import os
from pathlib import Path
import pty
import re
import select
import shutil
import signal
import socket
import subprocess as sp
import tempfile
import termios
import threading
import time

import msgpack

parser = argparse.ArgumentParser()
parser.add_argument('--live', action='store_true')
parser.add_argument('--config', action='store_true')
parser.add_argument('--installer-only', action='store_true')
args = parser.parse_args()
base = Path(__file__).resolve().parent


def installer(tmp):
    agent, config = tmp / 'agent', tmp / 'config'
    paths = [agent / 'skills/teach/SKILL.md', config / 'nvim-test/lua/omp_teach.lua',
             agent / 'extensions/teach.ts']
    sources = [base / 'teach/SKILL.md', base / 'omp_teach.lua', base / 'index.ts']
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(agent), XDG_CONFIG_HOME=str(config), NVIM_APPNAME='nvim-test')

    def run(*options, check=True):
        return sp.run(['sh', str(base / 'install.sh'), *options], env=env,
                      capture_output=True, text=True, timeout=5, check=check)

    last = paths[-1]
    last.parent.mkdir(parents=True)
    for target in (last, last.parent):
        if target == last:
            target.write_text('not ours')
        else:
            target.rmdir()
            target.symlink_to(tmp / 'missing')
        refused = run(check=False)
        assert refused.returncode != 0 and str(target) in refused.stderr, refused
        assert all(not p.parent.exists() for p in paths[:-1]), paths
        run('remove')
        if target == last:
            assert target.read_text() == 'not ours'
        else:
            assert target.readlink() == tmp / 'missing'
        target.unlink()
    for options in ((), ('install',)):
        run(*options)
        assert [p.readlink() for p in paths] == sources
    for _ in range(2):
        run('remove')
        assert not any(p.exists() or p.is_symlink() for p in paths)
    print('PASS: installer preflights last target and its parent, preserves foreign paths, installs and removes idempotently')


class NDJSON:
    def __init__(self, fd):
        self.fd = fd
        self.buffer = bytearray()

    def read(self, timeout=4):
        deadline = time.monotonic() + timeout
        while (end := self.buffer.find(b'\n')) < 0:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.fd], [], [], remaining)[0]:
                raise TimeoutError('No complete NDJSON message before deadline')
            chunk = os.read(self.fd, 65536)
            if not chunk:
                assert not self.buffer, 'Truncated NDJSON message'
                return None
            self.buffer.extend(chunk)
        message = json.loads(self.buffer[:end])
        del self.buffer[:end+1]
        return message


def wire(message):
    return (json.dumps(message) + '\n').encode()


def stop(proc):
    if proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(5)
        except sp.TimeoutExpired:
            proc.kill()
            proc.wait(5)


def drain(fd):
    try:
        while os.read(fd, 65536):
            pass
    except OSError:
        pass


def listener(path):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(10)
    s.bind(str(path))
    s.listen()
    return s


def lua(code, *values):
    rpc.sendall(msgpack.packb([0, 1, 'nvim_exec_lua', [code, values]]))
    while True:
        for kind, _, err, result in unpacker:
            assert kind == 1 and not err, err
            return result
        data = rpc.recv(65536)
        assert data, 'Neovim closed'
        unpacker.feed(data)


def wait(expr, timeout=6):
    # Return to the TUI loop between RPCs: insert mode cannot start inside vim.wait().
    deadline = time.monotonic() + timeout
    while not lua('local a=vim.api; return ' + expr):
        if time.monotonic() >= deadline:
            raise AssertionError((expr, lua('return {vim.fn.mode(),vim.fn.getline(1,"$"),vim.fn.execute("messages")}')))
        threading.Event().wait(.01)


def key(text):
    lua('vim.api.nvim_input(...)', text)
    lua('return vim.fn.mode()')


def click(text):
    lua('''local a=vim.api
    local bar=a.nvim_eval_statusline(vim.wo.winbar,{use_winbar=true,maxwidth=vim.o.columns}).str
    local pos=assert(bar:find(...,1,true),bar)
    local col=vim.fn.strdisplaywidth(bar:sub(1,pos-1))
    local row=a.nvim_win_get_position(0)[1]
    a.nvim_input_mouse('left','press','',0,row,col)
    a.nvim_input_mouse('left','release','',0,row,col)''', text)


def screen():
    return '\n'.join(lua('''vim.cmd('redraw!'); local rows={}
    for i=1,vim.o.lines do local row=''; for j=1,vim.o.columns do row=row..vim.fn.screenstring(i,j) end
      if row:find('%S') then table.insert(rows,(row:gsub('%s+$',''))) end end; return rows'''))


def resize(rows, cols):
    termios.tcsetwinsize(master, (rows, cols))
    os.kill(editor.pid, signal.SIGWINCH)
    wait(f'vim.o.columns=={cols}')


def screen_has(needle, visible=True):
    deadline = time.monotonic() + 6
    while True:
        text = screen()
        if (needle in text) == visible:
            return text
        if time.monotonic() >= deadline:
            raise AssertionError((needle, visible, text))
        threading.Event().wait(.01)


def panel(needle):
    wait('string.find(table.concat(vim.fn.getline(1,"$")," "),' + json.dumps(needle, ensure_ascii=False) + ',1,true) ~= nil')


def home():
    wait('a.nvim_get_current_win()==vim.g.original and #a.nvim_list_tabpages()==1')
    assert lua('return {vim.fn.line("."),vim.fn.col("."),vim.bo.modified,vim.fn.getline(1),vim.fn.undotree().seq_cur}') == original
    assert lua('return #vim.api.nvim_buf_get_extmarks(0,vim.api.nvim_get_namespaces()["omp.teach"],0,-1,{})') == 0


def step(file, first, last, title):
    lines = (root / file).read_text().splitlines()
    return dict(file=file, first=first, last=last, lines=lines[first-1:last], title=title,
                explanation='Разбираем: '+title, before=lines[max(0, first-4):first-1],
                after=lines[last:last+3])


def start(server, steps, **state):
    lua('return require("omp_teach").connect(...)', server.getsockname())
    conn, _ = server.accept()
    stream = NDJSON(conn.fileno())
    conn.sendall(wire(dict(id='example', root=str(root), steps=steps, **state)))
    assert stream.read() == {'id': 'example', 'type': 'ready'}
    panel(f'Шаг {state.get("index", 1)} из {len(steps)}')
    return conn, stream.read


def position(receive, index):
    actual = receive()
    assert actual == {'id': 'example', 'type': 'position', 'index': index}, actual


def back(receive, index):
    actual = receive()
    assert actual == {'id': 'example', 'type': 'back'}, actual
    position(receive, index)


def answer(conn, q, **kwargs):
    response = {key: q[key] for key in ('id', 'index', 'request')}
    conn.sendall(wire({**response, **kwargs}))


def fixture(server, steps):
    conn, receive = start(server, steps)
    print(screen(), flush=True)
    assert lua('return vim.fn.getcurpos(vim.fn.win_getid(1))[2]') == 5
    assert lua('return vim.fn.getwinvar(1,\"&foldenable\")') == 0
    lua('vim.o.background="light"; vim.cmd("doautocmd ColorScheme")')
    assert lua('return vim.api.nvim_get_hl(0,{name="OmpTeachRange"}).bg') == 0xc6e3fa
    key('<CR><CR>')
    panel('Шаг 2 из 3')
    position(receive, 2)
    assert lua('local a=vim.api;local m=a.nvim_buf_get_extmarks(vim.g.src,a.nvim_get_namespaces()["omp.teach"],0,-1,{});return {#m,m[1][2],m[3][2]}') == [3,6,8]
    key('?не отправлять<Esc>')
    panel('Разбираем: Поиск')
    key('?   <CR>')
    panel('Шаг 2 из 3')
    for i, question in enumerate(['Почему здесь 401?', 'А где проверяется пароль?']):
        if i == 0:
            click('Задать вопрос')
            wait('vim.fn.mode()=="i"')
        else:
            key('?')
        key(question+'<CR>')
        q = receive()
        assert (q['type'], q['question'], q['index'], q['first']) == ('question', question, 2, 7), q
        assert not q.get('preset'), q
        key('<CR>?')
        panel('Агент отвечает')
        if i:
            answer(conn, q, request=1, answer='Запоздалый ответ')
        answer(conn, q, answer='Ответ '+str(i)+'\n'+'Длинная строка. '*12)
        panel('Ответ '+str(i))
    panel('Ответ 0')
    panel('Разбираем: Поиск')
    assert 'Запоздалый' not in lua('return table.concat(vim.fn.getline(1,"$"))')
    key('?Ошибка<CR>')
    answer(conn, receive(), error='Ошибка провайдера')
    panel('Ошибка провайдера')
    key('?<CR>')
    retry = receive()
    assert retry['question'] == 'Ошибка'
    answer(conn, retry, answer='Повтор успешен')
    panel('Повтор успешен')
    click('Идём дальше')
    panel('Шаг 3 из 3')
    position(receive, 3)
    assert lua('return vim.fn.fnamemodify(vim.fn.bufname(vim.fn.winbufnr(1)),":t")') == 'auth.py'
    assert lua('return #vim.api.nvim_buf_get_extmarks(vim.g.src,vim.api.nvim_get_namespaces()["omp.teach"],0,-1,{})') == 0
    resize(20, 42)
    wait('vim.wo.winbar:find("Конец")~=nil')
    print(screen(), flush=True)
    key('<BS>')
    panel('Шаг 2 из 3')
    position(receive, 2)
    key('<Tab>')
    panel('3. Проверка')
    key('G<CR>')
    panel('Шаг 3 из 3')
    position(receive, 3)
    key('<CR>')
    home()
    conn.close()
    conn, receive = start(server, steps)
    key('?Отмена<CR>')
    assert receive()['question'] == 'Отмена'
    key('q')
    home()
    assert receive() is None
    conn.close()
    conn, _ = start(server, steps)
    click('q')
    home()
    conn.close()
    conn, _ = start(server, steps)
    lua('vim.cmd.tabclose()')
    home()
    conn.close()
    conn, _ = start(server, steps)
    conn.close()
    home()

    # Keep the original dirty-buffer and path-boundary checks after other routes.
    lua('vim.api.nvim_buf_set_lines(0,4,5,false,{"изменено"})')
    conn, _ = start(server, steps)
    panel('изменён в Neovim')
    key('q')
    conn.close()
    wait('a.nvim_get_current_win()==vim.g.original')
    assert lua('return vim.fn.getline(5)') == 'изменено'
    (root / 'outside').symlink_to(base / 'test.py')
    conn, _ = start(server, [{**steps[0], 'file': 'outside'}, *steps[1:]])
    panel('вне проекта')
    key('q')
    conn.close()
    print('PASS: real TUI, mouse, keys, wrapping, resize, Q&A, retry, stale id, close, dirty buffer, path boundary')


def shortcuts_and_branches(server, steps):
    resize(32, 119)
    restored = {**steps[1], 'history': [{'question': 'Сохранённый вопрос', 'answer': 'Сохранённый ответ'}]}
    steps = [{**steps[0], 'title': 'Начальный шаг маршрута'}, restored, steps[2]]
    conn, receive = start(server, steps, index=2)
    panel('Сохранённый вопрос')
    panel('Сохранённый ответ')
    screen_has('Начальный шаг маршрута', visible=False)
    resize(32, 120)
    text = screen_has('Начальный шаг маршрута')
    assert 'Шаги 2/3' in text and 'Проверка' in text, text
    resize(32, 119)
    screen_has('Начальный шаг маршрута', visible=False)
    resize(32, 120)
    screen_has('Начальный шаг маршрута')
    key('m')
    screen_has('Начальный шаг маршрута', visible=False)
    key('m')
    screen_has('Начальный шаг маршрута')

    for shortcut, intent in [('s', r'проще|прост'), ('d', r'подроб|детал'), ('e', 'пример'),
                             ('w', r'зачем|почему'), ('b', r'убра|удал|без этого')]:
        key(shortcut)
        q = receive()
        assert (q['type'], q['id'], q['index'], q['first']) == ('question', 'example', 2, 7), q
        assert re.search(intent, q['question'].lower()), q
        assert q['preset'] is True, q
        if shortcut == 's':
            answer(conn, q, error='Ошибка провайдера')
            panel('Ошибка провайдера')
            key('?<CR>')
            retry = receive()
            assert (retry['question'], retry['preset']) == (q['question'], True), retry
            answer(conn, retry, error='Ошибка провайдера')
            panel('Ошибка провайдера')
            key('?<C-u>Could you explain?<CR>')
            q = receive()
            assert q['question'] == 'Could you explain?' and not q.get('preset'), q
        text = 'Ответ на клавишу ' + shortcut
        if shortcut == 'b':
            text += '\n' + '\n'.join(f'Строка объяснения {i}' for i in range(30)) + '\nКонец длинного ответа'
        answer(conn, q, answer=text)
        panel('Ответ на клавишу ' + shortcut)
    panel('Конец длинного ответа')
    assert 'Конец длинного ответа' not in screen_has('Ответ на клавишу b')
    panel('Сохранённый ответ')

    branch = [step('auth.py', 1, 1, 'Вложенное определение'), step('auth.py', 2, 4, 'Вложенная проверка')]
    key('g')
    dive = receive()
    assert (dive['type'], dive['id'], dive['index'], dive['first']) == ('dive', 'example', 2, 7), dive
    assert isinstance(dive['request'], int) and dive['question'].strip(), dive
    answer(conn, dive, steps=branch)
    position(receive, 1)
    panel('Шаг 1 из 2')
    panel('Вложенное определение')
    screen_has('Шаги 1/2')
    key('<BS>')
    back(receive, 2)
    panel('Сохранённый ответ')
    screen_has('Шаги 2/3')
    key('q')
    home()
    conn.close()

    levels = [{'steps': steps, 'index': 2}, {'steps': branch, 'index': 2}]
    conn, receive = start(server, [step('auth.py', 3, 3, 'Вложение второго уровня')], parents=levels)
    panel('Вложение второго уровня')
    key('<CR>')
    back(receive, 2)
    panel('Вложенная проверка')
    key('<Tab>')
    panel('1. Вложенное определение')
    key('gg<CR>')
    position(receive, 1)
    panel('Вложенное определение')
    key('<BS>')
    back(receive, 2)
    panel('Сохранённый ответ')
    key('q')
    home()
    conn.close()
    print('PASS: shortcuts, long answer viewport, sidebar threshold and toggle, dive, restored parents/index/history')


def browse_source(server):
    path = root / 'context.txt'
    path.write_text(''.join(f'CONTEXT_{row:02d}\n' for row in range(1, 81)))
    conn, receive = start(server, [step(path.name, 36, 38, 'Первый участок'), step(path.name, 60, 61, 'Второй участок')])
    screen_has('CONTEXT_30')
    screen_has('CONTEXT_44')
    key('c')
    wait('vim.fn.expand("%:t")=="context.txt" and vim.fn.line(".")==36')
    key('gg')
    screen_has('CONTEXT_01')
    key('G')
    screen_has('CONTEXT_80')
    key('<C-w>j')
    panel('Шаг 1 из 2')
    key('<CR>')
    position(receive, 2)
    panel('Шаг 2 из 2')
    click('c Код')
    wait('vim.fn.expand("%:t")=="context.txt" and vim.fn.line(".")==60')
    screen_has('Файл: context.txt')
    key('<C-w>j')
    key('q')
    home()
    conn.close()
    print('PASS: surrounding source, normal file navigation, and return to Teach')


def live_edits(server):
    project_file = root / 'fix.txt'
    project_file.write_text('PARENT_SOURCE\nBEFORE_FIX\n')
    other = root / 'other.txt'
    other.write_text('ORIGINAL\n')
    other_buf, autoread = lua('''local b=vim.fn.bufadd('other.txt'); vim.fn.bufload(b)
      local old=vim.o.autoread; vim.o.autoread=false; return {b,old}''')
    frame = {'index': 1, 'steps': [step(project_file.name, 1, 1, 'Родитель')]}
    conn, receive = start(server, [step(project_file.name, 2, 2, 'До правки')], parents=[frame], queuedEdits=True)
    screen_has('BEFORE_FIX')
    local_autoread = 'return vim.api.nvim_get_option_value("autoread",{buf=vim.fn.bufnr("fix.txt"),scope="local"})'
    before_autoread = lua(local_autoread)

    lua("local b=...; vim.api.nvim_buf_set_lines(b,0,-1,false,{'UNSAVED'})", other_buf)
    click('f Правка')
    wait('vim.fn.mode()=="i"')
    key('Исправь код<CR>')
    screen_has('f Ошибка')
    screen_has('Сначала сохраните буфер')
    assert lua('local b=...; return {vim.bo[b].modified,vim.api.nvim_buf_get_lines(b,0,1,false)[1]}', other_buf) == [True, 'UNSAVED']
    lua("local b=...; vim.api.nvim_buf_call(b,function() vim.cmd.write() end)", other_buf)
    key('f<CR>')
    q = receive()
    assert (q['type'], q['question'], q['request'], q['target']['first']) == ('edit', 'Исправь код', 1, 2), q
    screen_has('Агент выполняет правку: Исправь код')
    key('?Почему?<CR>')
    explanation = receive()
    assert (explanation['type'], explanation['request']) == ('question', 2), explanation
    answer(conn, explanation, answer='Объяснение во время правки\n' + 'Подробности\n' * 20)
    screen_has('Объяснение во время правки')
    screen_has('Агент выполняет правку', visible=False)
    screen_has('f В работе')
    screen_has('Файл: fix.txt')
    resize(20, 42)
    screen_has('f…')
    key('fВторая правка<CR>')
    screen_has('f… +1')
    resize(32, 100)
    key('<BS>')
    back(receive, 1)
    panel('Разбираем: Родитель')
    key('fТретья правка<CR>')
    screen_has('f В работе +2')
    key('?Как будет выглядеть код?<CR>')
    explanation = receive()
    answer(conn, q, type='edit_waiting')
    screen_has('f Ждёт ответа +2')
    screen_has('Агент отвечает')
    key('c')
    wait('vim.fn.expand("%:t")=="fix.txt"')
    lua("local b=...; vim.api.nvim_buf_set_lines(b,0,-1,false,{'CONCURRENT_UNSAVED'})", other_buf)
    other.write_text('DISK_FIX\n')
    project_file.write_text('PARENT_SOURCE\n\nAFTER_FIX\n')
    frame['steps'] = [step(project_file.name, 3, 3, 'Обновлённый родитель')]
    current = [step(project_file.name, 1, 1, 'Обновлённое вложение')]
    answer(conn, explanation, answer='Вот изменённый код')
    answer(conn, q, type='edit_result', reload=True, frames=[frame['steps'], current])
    screen_has('AFTER_FIX')
    screen_has('f Пауза +2')
    assert lua('return vim.fn.expand("%:t")') == 'fix.txt'
    key('<C-w>j')
    panel('Разбираем: Обновлённый родитель')
    panel('Строки 3–3')
    panel('Не перезагружен несохранённый буфер')
    panel('Очередь на паузе')
    assert lua('local b=...; return {vim.bo[b].modified,vim.api.nvim_buf_get_lines(b,0,1,false)[1]}', other_buf) == [True, 'CONCURRENT_UNSAVED']
    assert other.read_text() == 'DISK_FIX\n'
    assert not select.select([conn], [], [], 0)[0], 'Queued edit started with a dirty buffer'
    lua('local b=...; vim.api.nvim_buf_call(b,function() vim.cmd.write({bang=true}) end)', other_buf)
    second = receive()
    assert second['question'] == 'Вторая правка' and second['target'] == {
        'file': 'fix.txt', 'first': 1, 'last': 1, 'title': 'Обновлённое вложение',
    }, second
    screen_has('f В работе +1')
    answer(conn, q, type='edit_waiting')
    panel('Агент выполняет правку: Вторая правка')
    screen_has('f Ждёт ответа', visible=False)
    assert not select.select([conn], [], [], 0)[0], 'Two queued edits started together'
    lua("local b=...; vim.api.nvim_buf_set_lines(b,0,-1,false,{'DISCARDED'})", other_buf)
    answer(conn, second, type='edit_result', error='Правка отклонена')
    panel('Очередь на паузе')
    lua('local b=...; vim.api.nvim_buf_call(b,function() vim.cmd.edit({bang=true}) end)', other_buf)
    third = receive()
    assert third['question'] == 'Третья правка' and third['target']['title'] == 'Обновлённый родитель', third
    answer(conn, third, type='edit_result', reload=True, frames=[frame['steps']], answer='Очередь обработана')
    screen_has('f Готово')
    screen_has('Очередь обработана')
    assert lua(local_autoread) == before_autoread

    key('fОбнови ещё раз<CR>')
    q = receive()
    project_file.write_text('NEXT_SOURCE\n\nAFTER_FIX\n')
    answer(conn, q, type='edit_result', reload=True, error='Модель не обновила маршрут')
    screen_has('f Ошибка')
    screen_has('Правка не завершена: Модель не обновила маршрут')
    panel('Показ устарел')
    screen_has('Разбираем: Обновлённый родитель', visible=False)
    key('f<CR>')
    retry = receive()
    assert (retry['type'], retry['question']) == ('edit', q['question']), retry
    frame['steps'] = [step(project_file.name, 1, 1, 'Повторное обновление')]
    answer(conn, retry, type='edit_result', reload=True, frames=[frame['steps']], answer='')
    screen_has('Правка завершена.')
    panel('Разбираем: Повторное обновление')
    screen_has('NEXT_SOURCE')
    key('fДолгая правка<CR>')
    assert receive()['question'] == 'Долгая правка'
    key('fОтменённая правка<CR>')
    panel('Правок в очереди: 1')
    key('q')
    assert receive() is None
    wait('#a.nvim_list_tabpages()==1')
    conn.close()
    conn, receive = start(server, frame['steps'], queuedEdits=True, stale=True)
    panel('Показ устарел')
    screen_has('Разбираем: Повторное обновление', visible=False)
    key('fПроверь разбор<CR>')
    refresh = receive()
    answer(conn, refresh, type='edit_result', reload=True, frames=[frame['steps']])
    panel('Разбираем: Повторное обновление')
    key('q')
    assert receive() is None
    conn.close()
    lua('vim.o.autoread=...', autoread)
    print('PASS: background edits, FIFO targets, resume on save or discard, drop queue on close, concurrent explanation and navigation')


def file_safety(server):
    before = ['before one', 'before two', 'before three']
    after = ['after one', 'after two', 'after three']
    code = ['TARGET FRAGMENT']
    correct = before + code + after
    moved = root / 'moved.txt'

    def write(path, lines):
        path.write_text('\n'.join(lines) + '\n')

    write(moved, correct)
    target = step(moved.name, 4, 4, 'Искомый фрагмент')
    write(moved, before + code + ['wrong after'] + after[1:] +
          ['wrong before'] + before[1:] + code + after + correct)
    conn, _ = start(server, [target])
    panel('Строки 18–18')
    assert 'moved.txt' not in lua('return table.concat(vim.fn.getline(1,"$")," ")')
    screen_has('Файл: moved.txt')
    screen_has('TARGET FRAGMENT')
    key('q')
    home()
    conn.close()

    duplicate = root / 'duplicate.txt'
    target = {**target, 'file': duplicate.name}
    write(duplicate, correct * 2)
    previous = root / 'previous.txt'
    previous.write_text('VISIBLE_OLD_SOURCE\n')
    big = root / 'large.txt'
    prefix = b'LARGE_FILE_MARKER\n'
    big.write_bytes(prefix + b'#' * (2 * 1024 * 1024 + 1 - len(prefix)))
    large = dict(file=big.name, first=1, last=1, lines=[prefix.decode().strip()],
                 title='Большой файл', explanation='Не показывать объяснение большого файла')
    conn, receive = start(server, [step(previous.name, 1, 1, 'Предыдущий файл'), target, large])
    screen_has('VISIBLE_OLD_SOURCE')
    key('<CR>')
    position(receive, 2)
    panel('неоднознач')
    panel('duplicate.txt  4–4')
    screen_has('VISIBLE_OLD_SOURCE', visible=False)
    screen_has('TARGET FRAGMENT', visible=False)
    write(duplicate, correct)
    key('r')
    panel('Разбираем: Искомый фрагмент')
    panel('Строки 4–4')
    screen_has('TARGET FRAGMENT')
    key('<Tab>')
    panel('3. Большой файл')
    key('G<CR>')
    position(receive, 3)
    panel('2 МиБ')
    screen_has('TARGET FRAGMENT', visible=False)
    screen_has('LARGE_FILE_MARKER', visible=False)
    key('q')
    home()
    conn.close()
    print('PASS: unique ordered context, ambiguity at original line, stale-source hiding, recheck, >2 MiB limit')


def live():
    env = {k:v for k,v in os.environ.items() if not k.startswith(('ORCA_', 'CMUX_'))}
    env.update(NVIM=str(root / 'nvim.sock'), XDG_STATE_HOME=str(root.parent / 'state'))
    overlay = root.parent / 'omp-test.yml'
    overlay.write_text('skills:\n  enableSkillCommands: true\n')
    cmd = ['omp', '--mode', 'rpc', '--no-session', '--no-lsp', '--config', str(overlay),
           '--no-extensions', '--extension', str(base / 'index.ts'),
           '--no-skills', '--skill', str(base / 'teach/SKILL.md')]
    with sp.Popen(cmd, cwd=root, env=env, stdin=sp.PIPE, stdout=sp.PIPE) as omp:
        events = NDJSON(omp.stdout.fileno())

        def send(text):
            omp.stdin.write(wire({'type':'prompt','message':text}))
            omp.stdin.flush()

        def until(kind):
            deadline = time.monotonic() + 120
            while time.monotonic() < deadline:
                try:
                    e = events.read(deadline - time.monotonic())
                except TimeoutError as err:
                    raise TimeoutError(f'OMP timed out waiting for {kind}') from err
                if e is None:
                    raise AssertionError(f'OMP stopped while waiting for {kind}')
                if e['type']=='tool_execution_end': print(e['toolName'], str(e.get('result',{}).get('content',''))[:200],flush=True)
                if e['type']=='response' and not e.get('success'): raise AssertionError(e)
                if e['type']=='message_end' and e['message'].get('role')=='assistant':
                    m=e['message']
                    print(m.get('stopReason'),m.get('errorMessage',''), ''.join(b.get('text','') for b in m['content'])[:300],flush=True)
                if e['type']==kind and e.get('isTerminal',True): return e
            raise TimeoutError(f'OMP timed out waiting for {kind}')

        try:
            send('/skill:teach Разбери login ровно в 3 шага: чтение email, поиск и 401, verify в auth.py. Только код двух файлов.')
            until('agent_end')
            panel('Шаг 1 из 3')
            key('<CR>')
            panel('Шаг 2 из 3')
            for q in ('Почему здесь 401?', 'А где проверяется пароль?'):
                key('?'+q+'<CR>')
                panel('Агент отвечает')
                until('agent_end')
                wait('not table.concat(vim.fn.getline(1,"$")):find("Агент отвечает",1,true)')
                panel('Шаг 2 из 3')
                text=lua('return table.concat(vim.fn.getline(1,"$"))')
                assert q in text and 'Агент отвечает' not in text and 'Нет ответа' not in text, text
            print(screen(), flush=True)
            key('<CR>')
            screen_has('Файл: auth.py')
            key('q')
            home()
            send('Тема следующего разбора: только функция verify из auth.py и оба её результата. Начни с определения verify, не показывай вызывающий код. Сейчас просто запомни тему и ответь «ок».')
            until('agent_end')
            send('/skill:teach')
            until('agent_end')
            panel('Шаг 1 из')
            screen_has('Файл: auth.py')
            key('?Объясни ещё раз<CR>')
            until('agent_start')
            key('q')
            home()
            stopped = until('agent_end')
            assert not any(m.get('role') == 'assistant' and m.get('stopReason') == 'stop' for m in stopped['messages'][-1:]), 'Question was not interrupted'
            home()
            send('/skill:teach Только определение verify и проверка пароля, один шаг в auth.py.')
            until('agent_end')
            panel('Шаг 1 из 1')
            key('?Опиши проверку<CR>')
            until('agent_start')
            editor.terminate()
            editor.wait(5)
            until('agent_end')
            send('Ответь только словом ГОТОВ.')
            resumed = until('agent_end')['messages']
            reply = next(m for m in reversed(resumed) if m['role'] == 'assistant')
            assert 'ГОТОВ' in ''.join(b.get('text','') for b in reply['content']).upper(), [(m['role'],m.get('customType'),str(m.get('content'))[:90]) for m in resumed[-6:]]
            print('PASS: real OMP skill, same-session questions, history, restart, interrupt, editor exit')
        finally:
            stop(omp)


with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
    sandbox = Path(tmp).resolve()
    installer(sandbox)
    if args.installer_only:
        raise SystemExit
    root = sandbox / 'project'
    shutil.copytree(base / 'example', root, dirs_exist_ok=True)
    files = {p:p.read_bytes() for p in root.iterdir()}
    server = listener(root / 'control')
    master, slave = pty.openpty()
    termios.tcsetwinsize(master, (32, 100))
    cmd = ['nvim','-i','NONE','-n','--listen',str(root / 'nvim.sock')]
    if not args.config: cmd += ['-u','NONE']
    cmd += ['route.py', '-c', 'lua package.loaded.omp_teach = dofile(vim.env.TEST_TEACH)',
            '-c', "lua vim.fn.sockconnect('pipe',vim.env.TEST_CONTROL,{rpc=true})"]
    env = dict(os.environ, TERM='xterm-256color', TEST_CONTROL=str(root / 'control'),
               TEST_TEACH=str(base / 'omp_teach.lua'))
    with sp.Popen(cmd,cwd=root,stdin=slave,stdout=slave,stderr=slave,env=env) as editor:
        os.close(slave)
        threading.Thread(target=drain,args=(master,),daemon=True).start()
        try:
            rpc, _ = server.accept()
            rpc.settimeout(12)
            unpacker = msgpack.Unpacker(raw=False)
            if not args.live:
                with listener(root / 'edit.sock') as fixture_server:
                    live_edits(fixture_server)
            original = lua('''local a=vim.api; vim.g.original=a.nvim_get_current_win(); vim.g.src=a.nvim_get_current_buf()
              a.nvim_buf_set_lines(0,0,0,false,{'# unsaved'}); a.nvim_win_set_cursor(0,{3,2})
              return {vim.fn.line('.'),vim.fn.col('.'),vim.bo.modified,vim.fn.getline(1),vim.fn.undotree().seq_cur}''')
            if args.live:
                live()
            else:
                steps = [step('route.py', 4, 5, 'Вход'), step('route.py', 6, 8, 'Поиск'),
                         step('auth.py', 1, 4, 'Проверка')]
                with listener(root / 'блок с пробелом.sock') as fixture_server:
                    shortcuts_and_branches(fixture_server, steps)
                    file_safety(fixture_server)
                    resize(32, 100)
                    browse_source(fixture_server)
                    fixture(fixture_server, steps)
            assert all(p.read_bytes()==content for p,content in files.items())
        finally:
            stop(editor)
            os.close(master)
            server.close()

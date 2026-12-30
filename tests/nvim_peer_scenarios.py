"""Neovim behavior with a scripted Unix-socket peer, without OMP."""
import re
import select

from support import BASE, NDJSON, listener, wire


class Routes:
    def __init__(self, nvim):
        self.nvim = nvim
        self.root = nvim.root

    def run(self):
        self.nvim.lua('vim.g.homebuf = vim.api.nvim_get_current_buf()')
        with listener(self.root / 'edit.sock') as server:
            self.live_edits(server)
        self.original = self.nvim.lua('''local a=vim.api; vim.g.original=a.nvim_get_current_win(); vim.g.src=a.nvim_get_current_buf()
          a.nvim_buf_set_lines(0,0,0,false,{'# unsaved'}); a.nvim_win_set_cursor(0,{3,2})
          return {vim.fn.line('.'),vim.fn.col('.'),vim.bo.modified,vim.fn.getline(1),vim.fn.undotree().seq_cur}''')
        steps = [self.step('route.py', 4, 5, 'Вход'), self.step('route.py', 6, 8, 'Поиск'),
                 self.step('auth.py', 1, 4, 'Проверка')]
        with listener(self.root / 'блок с пробелом.sock') as server:
            conn, receive, restored = self.shortcuts(server, steps)
            branch = self.nested_steps(conn, receive)
            self.restore_parents(server, restored, branch)
            self.streaming(server, steps)
            self.file_safety(server)
            self.nvim.resize(32, 100)
            self.browse_source(server)
            self.navigate_and_answer(server, steps)
            self.close_and_check_dirty_source(server, steps)

    def home(self):
        self.nvim.wait('a.nvim_get_current_win()==vim.g.original and #a.nvim_list_tabpages()==1')
        assert self.nvim.lua('return {vim.fn.line("."),vim.fn.col("."),vim.bo.modified,vim.fn.getline(1),vim.fn.undotree().seq_cur}') == self.original
        assert self.nvim.lua('return #vim.api.nvim_buf_get_extmarks(0,vim.api.nvim_get_namespaces()["omp.teach"],0,-1,{})') == 0

    def step(self, file, first, last, title):
        lines = (self.root / file).read_text().splitlines()
        return dict(file=file, first=first, last=last, lines=lines[first-1:last], title=title,
                    explanation='Разбираем: '+title, before=lines[max(0, first-4):first-1],
                    after=lines[last:last+3])

    def start(self, server, steps, **state):
        self.nvim.lua('return require("omp_teach").connect(...)', server.getsockname())
        conn, _ = server.accept()
        stream = NDJSON(conn.fileno())
        for i, parent in enumerate(state.get('parents', []), 1):
            parent['frame'] = i
        frame = len(state.get('parents', [])) + 1
        conn.sendall(wire(dict({'id': 'example', 'root': str(self.root), 'steps': steps, 'frame': frame, 'index': 1}, **state)))
        assert stream.read() == {'id': 'example', 'type': 'ready'}
        self.nvim.panel(f'Шаг {state.get("index", 1)} из {len(steps)}')
        return conn, stream.read

    def navigate_and_answer(self, server, steps):
        conn, receive = self.start(server, steps)
        print(self.nvim.screen(), flush=True)
        assert self.nvim.lua('return vim.fn.getcurpos(vim.fn.win_getid(1))[2]') == 5
        assert self.nvim.lua('return vim.fn.getwinvar(1,\"&foldenable\")') == 0
        self.nvim.lua('vim.o.background="light"; vim.cmd("doautocmd ColorScheme")')
        assert self.nvim.lua('return vim.api.nvim_get_hl(0,{name="OmpTeachRange"}).bg') == 0xc6e3fa
        self.nvim.key('<CR><CR>')
        self.nvim.panel('Шаг 2 из 3')
        position(receive, 2)
        assert self.nvim.lua('local a=vim.api;local m=a.nvim_buf_get_extmarks(vim.g.src,a.nvim_get_namespaces()["omp.teach"],0,-1,{});return {#m,m[1][2],m[3][2]}') == [3,6,8]
        self._questions_and_retry(conn, receive)
        self.nvim.click('Далее')
        self.nvim.panel('Шаг 3 из 3')
        position(receive, 3)
        assert self.nvim.lua('return vim.fn.fnamemodify(vim.fn.bufname(vim.fn.winbufnr(1)),":t")') == 'auth.py'
        assert self.nvim.lua('return #vim.api.nvim_buf_get_extmarks(vim.g.src,vim.api.nvim_get_namespaces()["omp.teach"],0,-1,{})') == 0
        self.nvim.resize(20, 42)
        self.nvim.screen_has('3/3')
        print(self.nvim.screen(), flush=True)
        self.nvim.key('<BS>')
        self.nvim.panel('Шаг 2 из 3')
        position(receive, 2)
        self.nvim.key('t')
        self.nvim.panel('3. Проверка')
        self.nvim.key('G<CR>')
        self.nvim.panel('Шаг 3 из 3')
        position(receive, 3)
        self.nvim.key('<CR>')
        self.home()
        conn.close()

    def _questions_and_retry(self, conn, receive):
        self.nvim.key('?не отправлять<Esc>')
        self.nvim.panel('Разбираем: Поиск')
        self.nvim.key('?   <CR>')
        self.nvim.panel('Шаг 2 из 3')
        for i, question in enumerate(['Почему здесь 401?', 'А где проверяется пароль?']):
            if i == 0:
                self.nvim.click('Вопрос')
                self.nvim.wait('vim.fn.mode()=="i"')
            else:
                self.nvim.key('?')
            self.nvim.key(question+'<CR>')
            q = receive()
            assert (q['type'], q['question'], q['index'], q['first']) == ('question', question, 2, 7), q
            assert not q.get('preset'), q
            self.nvim.key('<CR>')
            position(receive, 3)
            self.nvim.panel('Шаг 3 из 3')
            view = self.nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
            if i:
                answer(conn, q, request=1, answer='Запоздалый ответ')
            answer(conn, q, answer='Ответ '+str(i)+'\n'+'Длинная строка. '*12)
            self.nvim.wait('not vim.wo.winbar:find("Ждём",1,true)')
            assert 'Ответ' not in self.nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
            assert view == self.nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
            self.nvim.key('<BS>')
            position(receive, 2)
            self.nvim.panel('Ответ '+str(i))
        self.nvim.panel('Ответ 0')
        self.nvim.panel('Разбираем: Поиск')
        assert 'Запоздалый' not in self.nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
        self.nvim.key('?Ошибка<CR>')
        answer(conn, receive(), error='Ошибка провайдера')
        self.nvim.panel('Ошибка провайдера')
        self.nvim.key('?<CR>')
        retry = receive()
        assert retry['question'] == 'Ошибка'
        answer(conn, retry, answer='Повтор успешен')
        self.nvim.panel('Повтор успешен')

    def close_and_check_dirty_source(self, server, steps):
        conn, receive = self.start(server, steps)
        self.nvim.key('?Отмена<CR>')
        assert receive()['question'] == 'Отмена'
        self.nvim.key('q')
        self.home()
        assert receive() is None
        conn.close()
        self.nvim.resize(32, 100)
        conn, _ = self.start(server, steps)
        self.nvim.click('q')
        self.home()
        conn.close()
        conn, _ = self.start(server, steps)
        self.nvim.lua('vim.cmd.tabclose()')
        self.home()
        conn.close()
        conn, _ = self.start(server, steps)
        conn.close()
        self.home()

        # Keep the original dirty-buffer and path-boundary checks after other routes.
        self.nvim.lua('vim.api.nvim_buf_set_lines(0,4,5,false,{"изменено"})')
        conn, _ = self.start(server, steps)
        self.nvim.panel('изменён в Neovim')
        self.nvim.key('q')
        conn.close()
        self.nvim.wait('a.nvim_get_current_win()==vim.g.original')
        assert self.nvim.lua('return vim.fn.getline(5)') == 'изменено'
        (self.root / 'outside').symlink_to(BASE / 'tests/test_nvim.py')
        conn, _ = self.start(server, [{**steps[0], 'file': 'outside'}, *steps[1:]])
        self.nvim.panel('вне проекта')
        self.nvim.key('q')
        conn.close()
        print('PASS: real TUI, mouse, keys, wrapping, resize, Q&A, retry, stale id, close, dirty buffer, path boundary')

    def shortcuts(self, server, steps):
        self.nvim.resize(32, 119)
        restored = {**steps[1], 'history': [{'question': 'Сохранённый вопрос', 'answer': 'Сохранённый ответ'}]}
        steps = [{**steps[0], 'title': 'Начальный шаг маршрута'}, restored, steps[2]]
        conn, receive = self.start(server, steps, index=2)
        self.nvim.panel('Сохранённый вопрос')
        self.nvim.panel('Сохранённый ответ')
        self.nvim.screen_has('Начальный шаг маршрута', visible=False)
        self.nvim.resize(32, 120)
        text = self.nvim.screen_has('Начальный шаг маршрута')
        assert 'Шаги 2/3' in text and 'Проверка' in text, text
        self.nvim.resize(32, 119)
        self.nvim.screen_has('Начальный шаг маршрута', visible=False)
        self.nvim.resize(32, 120)
        self.nvim.screen_has('Начальный шаг маршрута')
        self.nvim.key('m')
        self.nvim.screen_has('Начальный шаг маршрута', visible=False)
        self.nvim.key('m')
        self.nvim.screen_has('Начальный шаг маршрута')

        for shortcut, intent in [('s', r'проще|прост'), ('d', r'подроб|детал'), ('e', 'пример'),
                                 ('w', r'зачем|почему'), ('b', r'убра|удал|без этого')]:
            self.nvim.key(shortcut)
            q = receive()
            assert (q['type'], q['id'], q['index'], q['first']) == ('question', 'example', 2, 7), q
            assert re.search(intent, q['question'].lower()), q
            assert q['preset'] is True, q
            if shortcut == 's':
                answer(conn, q, error='Ошибка провайдера')
                self.nvim.panel('Ошибка провайдера')
                self.nvim.key('?<CR>')
                retry = receive()
                assert (retry['question'], retry['preset']) == (q['question'], True), retry
                answer(conn, retry, error='Ошибка провайдера')
                self.nvim.panel('Ошибка провайдера')
                self.nvim.key('?<C-u>Could you explain?<CR>')
                q = receive()
                assert q['question'] == 'Could you explain?' and not q.get('preset'), q
            text = 'Ответ на клавишу ' + shortcut
            if shortcut == 'b':
                text += '\n' + '\n'.join(f'Строка объяснения {i}' for i in range(30)) + '\nКонец длинного ответа'
            answer(conn, q, answer=text)
            self.nvim.panel('Ответ на клавишу ' + shortcut)
        self.nvim.panel('Конец длинного ответа')
        before = self.nvim.lua('return vim.fn.winsaveview()')
        self.nvim.key('a')
        self.nvim.screen_has('Ответ на клавишу b')
        assert 'Конец длинного ответа' not in self.nvim.screen()
        assert self.nvim.lua('return vim.fn.winsaveview().topline') > before['topline']
        self.nvim.panel('Сохранённый ответ')

        return conn, receive, steps

    def nested_steps(self, conn, receive):
        branch = [self.step('auth.py', 1, 1, 'Вложенное определение'), self.step('auth.py', 2, 4, 'Вложенная проверка')]
        self.nvim.key('g')
        dive = receive()
        assert (dive['type'], dive['id'], dive['index'], dive['first']) == ('dive', 'example', 2, 7), dive
        assert isinstance(dive['request'], int) and dive['question'].strip(), dive
        answer(conn, dive, child={'frame': 2, 'index': 1, 'steps': branch})
        position(receive, 1, 2)
        self.nvim.panel('Шаг 1 из 2')
        self.nvim.panel('Вложенное определение')
        self.nvim.screen_has('Шаги 1/2')
        self.nvim.screen_has('Поиск ›')
        self.nvim.key('s')
        nested_question = receive()
        self.nvim.key('<BS>')
        position(receive, 2)
        self.nvim.panel('Сохранённый ответ')
        self.nvim.screen_has('Шаги 2/3')
        answer(conn, nested_question, error='Вложенная ошибка только на исходном шаге')
        self.nvim.wait('not vim.wo.winbar:find("Ждём",1,true)')
        assert 'Вложенная ошибка' not in self.nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
        self.nvim.key('<C-o>')
        position(receive, 1, 2)
        self.nvim.panel('Вложенная ошибка только на исходном шаге')
        self.nvim.key('<C-i>')
        position(receive, 2)
        self.nvim.key('g')
        position(receive, 1, 2)
        self.nvim.panel('Вложенное определение')
        self.nvim.key('Bgg<CR>')
        position(receive, 2)
        self.nvim.panel('Сохранённый ответ')
        self.nvim.key('q')
        self.home()
        conn.close()
        return branch

    def restore_parents(self, server, steps, branch):
        levels = [{'steps': steps, 'index': 2}, {'steps': branch, 'index': 2}]
        conn, receive = self.start(server, [self.step('auth.py', 3, 3, 'Вложение второго уровня')], parents=levels)
        self.nvim.panel('Вложение второго уровня')
        self.nvim.key('<CR>')
        position(receive, 2, 2)
        self.nvim.panel('Вложенная проверка')
        self.nvim.key('t')
        self.nvim.panel('1. Вложенное определение')
        self.nvim.key('gg<CR>')
        position(receive, 1, 2)
        self.nvim.panel('Вложенное определение')
        self.nvim.key('<BS>')
        position(receive, 2)
        self.nvim.panel('Сохранённый ответ')
        self.nvim.key('q')
        self.home()
        conn.close()
        print('PASS: shortcuts, long answer viewport, sidebar threshold and toggle, dive, restored parents/index/history')

    def browse_source(self, server):
        path = self.root / 'context.txt'
        path.write_text(''.join(f'CONTEXT_{row:02d}\n' for row in range(1, 81)))
        conn, receive = self.start(server, [self.step(path.name, 36, 38, 'Первый участок'), self.step(path.name, 60, 61, 'Второй участок')])
        self.nvim.screen_has('CONTEXT_30')
        self.nvim.screen_has('CONTEXT_44')
        self.nvim.key('c')
        self.nvim.wait('vim.fn.expand("%:t")=="context.txt" and vim.fn.line(".")==36')
        self.nvim.key('gg')
        self.nvim.screen_has('CONTEXT_01')
        self.nvim.key('G')
        self.nvim.screen_has('CONTEXT_80')
        self.nvim.key('<C-w>j')
        self.nvim.panel('Шаг 1 из 2')
        self.nvim.key('<CR>')
        position(receive, 2)
        self.nvim.panel('Шаг 2 из 2')
        self.nvim.key('c')
        self.nvim.wait('vim.fn.expand("%:t")=="context.txt" and vim.fn.line(".")==60')
        self.nvim.screen_has('Файл: context.txt')
        self.nvim.key('<Space>T')
        self.nvim.wait('a.nvim_get_current_win()==vim.g.original')
        self.nvim.lua('vim.api.nvim_buf_set_lines(vim.fn.bufnr("context.txt"),59,60,false,{"CHANGED_WHILE_HIDDEN"})')
        self.nvim.key('<Space>T')
        self.nvim.wait('vim.bo.buftype=="nofile"')
        self.nvim.key('<C-w>j')
        self.nvim.panel('Шаг 2 из 2')
        self.nvim.panel('изменён в Neovim')
        assert self.nvim.lua('local b=vim.fn.bufnr("context.txt"); return vim.bo[b].modified and vim.api.nvim_buf_get_lines(b,59,60,false)[1]=="CHANGED_WHILE_HIDDEN"')
        self.nvim.key('q')
        self.home()
        conn.close()
        print('PASS: surrounding source, normal file navigation, and return to Teach')

    def live_edits(self, server):
        path = self.root / 'fix.txt'
        before = 'PARENT_SOURCE\nBEFORE_FIX\nEARLIER_USER_TEXT\n'
        path.write_text(before)
        other = self.root / 'other.txt'
        other.write_text('ORIGINAL\n')
        other_buf = self.nvim.lua("local b=vim.fn.bufadd('other.txt'); vim.fn.bufload(b); return b")
        frame = {'index': 1, 'steps': [self.step(path.name, 1, 1, 'Родитель')]}
        child = [self.step(path.name, 2, 2, 'До правки')]
        conn, receive = self.start(server, child, parents=[frame], queuedEdits=True)
        edit = self._start_edit_after_save(conn, receive, other_buf)
        self._queue_and_toggle(conn, receive)
        self._cancel_active_edit(conn, receive, edit['request'])
        change = dict(file=path.name, before=before, after=before.replace('BEFORE_FIX', 'AFTER_FIX'))
        self._check_cancelled_diff(conn, edit, change, other, other_buf)
        self._refresh_edit_queue(conn, receive, other_buf, frame['steps'], path.name)
        conn.close()
        print('PASS: Space leader and narrow restore, background answer, dirty pause, exact diff, remove/cancel/refresh, no parallel writes')

    def _start_edit_after_save(self, conn, receive, other_buf):
        self.nvim.lua("local b=...; vim.api.nvim_buf_set_lines(b,0,-1,false,{'UNSAVED'})", other_buf)
        self.nvim.click('Правка')
        self.nvim.wait('vim.fn.mode()=="i"')
        self.nvim.key('Исправь код<CR>')
        self.nvim.screen_has('fⅡ+1')
        self.nvim.key('F')
        self.nvim.panel('Сначала сохраните')
        self.nvim.key('<Esc>')
        assert not select.select([conn], [], [], 0)[0], 'Edit started with a dirty buffer'
        self.nvim.lua("local b=...; vim.api.nvim_buf_call(b,function() vim.cmd.write() end)", other_buf)
        edit = receive()
        assert (edit['type'], edit['question'], edit['frame'], edit['index']) == ('edit', 'Исправь код', 2, 1), edit
        return edit

    def _queue_and_toggle(self, conn, receive):
        self.nvim.key('fЛишняя правка<CR>')
        self.nvim.key('fСледующая правка<CR>')
        self.nvim.screen_has('f…+2')
        self.nvim.key('F')
        self.nvim.panel('Активная: Исправь код')
        self.nvim.panel('Ожидает: Следующая правка')
        self.nvim.key('jx')
        self.nvim.key('F')
        self.nvim.panel('Ожидает: Следующая правка')
        assert 'Лишняя' not in self.nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
        self.nvim.key('<Esc><BS>')
        position(receive, 1)
        self.nvim.panel('Разбираем: Родитель')

        self.nvim.key('?Вопрос о родителе<CR>')
        question = receive()
        self.nvim.resize(20, 42)
        self.nvim.screen_has('↵')
        self.nvim.key('<Space>T')
        self.nvim.wait('a.nvim_get_current_buf()==vim.g.homebuf and #a.nvim_list_tabpages()==2')
        self.nvim.lua('vim.api.nvim_win_set_cursor(0,{2,0})')
        answer(conn, question, answer='Фоновый ответ в свёрнутом Teach')
        self.nvim.key('<Space>T')
        self.nvim.panel('Фоновый ответ в свёрнутом Teach')
        assert not select.select([conn], [], [], 0)[0], 'Toggling or removing a request started a model turn'
        self.nvim.resize(32, 100)

    def _cancel_active_edit(self, conn, receive, request):
        self.nvim.key('F')
        self.nvim.key('x')
        cancelled = receive()
        assert cancelled == {'id': 'example', 'type': 'cancel_edit', 'request': request}, cancelled
        self.nvim.screen_has('f×+1')
        assert not select.select([conn], [], [], 0)[0], 'Queued edit started before cancellation settled'

    def _check_cancelled_diff(self, conn, edit, change, other, other_buf):
        (self.root / change['file']).write_text(change['after'])
        self.nvim.lua("local b=...; vim.api.nvim_buf_set_lines(b,0,-1,false,{'CONCURRENT_UNSAVED'})", other_buf)
        other.write_text('EXTERNAL_DISK_CHANGE\n')
        answer(conn, edit, type='edit_result', reload=True, error='Правка отменена.', changes=[change])
        self.nvim.panel('Разбор устарел')
        self.nvim.screen_has('Разбираем: Родитель', visible=False)
        self.nvim.key('D')
        self.nvim.panel('-BEFORE_FIX')
        self.nvim.panel('+AFTER_FIX')
        diff = self.nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
        assert 'EARLIER_USER_TEXT' not in diff and 'EXTERNAL_DISK_CHANGE' not in diff, diff
        self.nvim.key('<Esc>R')
        self.nvim.panel('Правка отменена')
        self.nvim.panel('Не перезагружен несохранённый буфер')
        self.nvim.key('<Esc>')
        assert self.nvim.lua('local b=...; return {vim.bo[b].modified,vim.api.nvim_buf_get_lines(b,0,1,false)[1]}', other_buf) == [True, 'CONCURRENT_UNSAVED']
        assert other.read_text() == 'EXTERNAL_DISK_CHANGE\n'
        assert not select.select([conn], [], [], 0)[0], 'Queued edit started with a stale route'

    def _refresh_edit_queue(self, conn, receive, other_buf, parent_steps, file):
        self.nvim.lua('local b=...; vim.api.nvim_buf_call(b,function() vim.cmd.edit({bang=true}) end)', other_buf)
        self.nvim.key('f<C-u>Обнови маршрут<CR>')
        refresh = receive()
        assert refresh['question'] == 'Обнови маршрут' and refresh['frame'] == 1, refresh
        updated = [self.step(file, 2, 2, 'После правки')]
        answer(conn, refresh, type='edit_result', reload=True, frames=[
            {'frame': 1, 'steps': parent_steps}, {'frame': 2, 'steps': updated}])
        second = receive()
        assert second['question'] == 'Следующая правка' and second['frame'] == 2 and second['index'] == 1, second
        answer(conn, second, type='edit_result', error='Правка отклонена')
        self.nvim.key('R')
        self.nvim.panel('Правка отклонена')
        self.nvim.key('<Esc><C-o>')
        position(receive, 1, 2)
        self.nvim.panel('Разбираем: После правки')
        self.nvim.key('q')
        assert receive() is None
        self.nvim.wait('#a.nvim_list_tabpages()==1 and vim.fn.line(".")==2')

    def streaming(self, server, steps):
        conn, receive = self.start(server, steps[:1], loading=True)
        self.nvim.screen_has('1/1…')
        self.nvim.key('<CR>')
        assert not select.select([conn], [], [], 0)[0], 'Enter at loading edge closed the lesson'
        self.nvim.key('j')
        view = self.nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
        conn.sendall(wire(dict(id='example', type='route_append', frame=1, steps=steps[1:])))
        self.nvim.screen_has('1/3…')
        assert view == self.nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
        self.nvim.key('<CR>')
        position(receive, 2)
        conn.sendall(wire(dict(id='example', type='route_end', error='Подготовка прервана')))
        self.nvim.screen_has('2/3*')
        self.nvim.key('<Space>')
        self.nvim.panel('Подготовка прервана')
        self.nvim.key('<Esc>q')
        self.home()
        assert receive() is None
        conn.close()
        print('PASS: verified-prefix protocol draws appended steps without jumping and keeps a partial route')

    def file_safety(self, server):
        before = ['before one', 'before two', 'before three']
        after = ['after one', 'after two', 'after three']
        code = ['TARGET FRAGMENT']
        correct = before + code + after
        moved = self.root / 'moved.txt'

        def write(path, lines):
            path.write_text('\n'.join(lines) + '\n')

        write(moved, correct)
        target = self.step(moved.name, 4, 4, 'Искомый фрагмент')
        write(moved, before + code + ['wrong after'] + after[1:] +
              ['wrong before'] + before[1:] + code + after + correct)
        conn, _ = self.start(server, [target])
        self.nvim.panel('Строки 18–18')
        assert 'moved.txt' not in self.nvim.lua('return table.concat(vim.fn.getline(1,"$")," ")')
        self.nvim.screen_has('Файл: moved.txt')
        self.nvim.screen_has('TARGET FRAGMENT')
        self.nvim.key('q')
        self.home()
        conn.close()

        duplicate = self.root / 'duplicate.txt'
        target = {**target, 'file': duplicate.name}
        write(duplicate, correct * 2)
        previous = self.root / 'previous.txt'
        previous.write_text('VISIBLE_OLD_SOURCE\n')
        big = self.root / 'large.txt'
        prefix = b'LARGE_FILE_MARKER\n'
        big.write_bytes(prefix + b'#' * (2 * 1024 * 1024 + 1 - len(prefix)))
        large = dict(file=big.name, first=1, last=1, lines=[prefix.decode().strip()],
                     title='Большой файл', explanation='Не показывать объяснение большого файла')
        conn, receive = self.start(server, [self.step(previous.name, 1, 1, 'Предыдущий файл'), target, large])
        self.nvim.screen_has('VISIBLE_OLD_SOURCE')
        self.nvim.key('<CR>')
        position(receive, 2)
        self.nvim.panel('неоднознач')
        self.nvim.panel('duplicate.txt:4–4')
        self.nvim.screen_has('VISIBLE_OLD_SOURCE', visible=False)
        self.nvim.screen_has('TARGET FRAGMENT', visible=False)
        write(duplicate, correct)
        self.nvim.key('r')
        self.nvim.panel('Разбираем: Искомый фрагмент')
        self.nvim.panel('Строки 4–4')
        self.nvim.screen_has('TARGET FRAGMENT')
        self.nvim.key('t')
        self.nvim.panel('3. Большой файл')
        self.nvim.key('G<CR>')
        position(receive, 3)
        self.nvim.panel('2 МиБ')
        self.nvim.screen_has('TARGET FRAGMENT', visible=False)
        self.nvim.screen_has('LARGE_FILE_MARKER', visible=False)
        self.nvim.key('q')
        self.home()
        conn.close()
        print('PASS: unique ordered context, ambiguity at original line, stale-source hiding, recheck, >2 MiB limit')


def position(receive, index, frame=1):
    actual = receive()
    assert actual == {'id': 'example', 'type': 'position', 'index': index, 'frame': frame}, actual


def answer(conn, q, **kwargs):
    response = {key: q[key] for key in ('id', 'index', 'request', 'frame')}
    conn.sendall(wire({**response, **kwargs}))



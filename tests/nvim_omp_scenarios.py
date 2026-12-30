"""Neovim through real OMP: scripted by default in --offline, opt-in model with --live."""
import json
import re
import select

from support import listener, stop, tool


DONE = {"text": "Готово"}
READ_FIRST = tool("teach_read", file="route.py", first=4, last=8)
READ_THIRD = tool("teach_read", file="auth.py", first=1, last=4)


def published(file, first, last, title):
    return dict(file=file, first=first, last=last, title=title, explanation='Объяснение: '+title)


def selection(event):
    request = [m['content'] for m in event['messages'] if m.get('customType', '').startswith('omp.teach.launch:')][-1]
    return json.loads(re.search(r'\{"file".*?\}', request)[0])


def scripted_route(nvim, omp):
    first = published('route.py', 4, 5, 'Вход')
    second = published('route.py', 6, 8, 'Запрос')
    third = published('auth.py', 1, 4, 'Проверка')
    launch_shortcuts(nvim, omp, first, second)
    stream_and_answer(nvim, omp, first, second, third)
    abort_stream(nvim, omp, first)

    file = nvim.root / 'live.txt'
    before = 'EARLIER_USER_TEXT\nBEFORE_EDIT\n'
    after = before.replace('BEFORE_EDIT', 'AFTER_EDIT')
    file.write_text(before)
    read_live = tool('teach_read', file=file.name, first=2, last=2)
    edit_step = published(file.name, 2, 2, 'Изменяемая строка')
    queued_edits(nvim, omp, first, file, before, read_live, edit_step)
    exact_diff(nvim, omp, file, before, after, read_live, edit_step)
    print('PASS: Neovim + offline OMP, normal/visual launch, streamed and aborted prefix, background answer, pre-write cancellation and queue, exact edit diff')


def launch_shortcuts(nvim, omp, first, second):
    nvim.lua('vim.api.nvim_win_set_cursor(0,{5,0})')
    omp.replies(READ_FIRST, tool('teach_start', topic='Функция под курсором', steps=[first]), DONE)
    nvim.key('<Space>t')
    assert selection(omp.until('agent_end')) == dict(file='route.py', visual=False, first=5, last=5)
    nvim.panel('Объяснение: Вход')
    nvim.key('<Space>T')
    nvim.wait('#a.nvim_list_tabpages()==2 and vim.fn.expand("%:t")=="route.py" and vim.fn.line(".")==5')
    nvim.key('<Space>T')
    nvim.panel('Объяснение: Вход')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')

    omp.replies(READ_FIRST, tool('teach_start', topic='Выделение', steps=[second]), DONE)
    nvim.lua('vim.api.nvim_win_set_cursor(0,{6,0})')
    nvim.key('Vj<Space>t')
    assert selection(omp.until('agent_end')) == dict(file='route.py', visual=True, first=6, last=7)
    nvim.panel('Объяснение: Запрос')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')


def stream_and_answer(nvim, omp, first, second, third):
    omp.replies(READ_FIRST, tool('teach_start', topic='Длинный маршрут', steps=[first, second], more=True),
                {**READ_THIRD, 'hold': True},
                tool('teach_append', steps=[third], done=True), DONE)
    omp.send('/skill:teach Разбери вход по шагам')
    omp.until('tool_execution_end', toolName='teach_start')
    nvim.screen_has('1/2…')
    nvim.key('<CR>')
    nvim.panel('Объяснение: Запрос')
    view = nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    nvim.key('t<Esc><CR>')
    assert view == nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    omp.release()
    omp.until('agent_end')
    nvim.screen_has('2/3')
    assert view == nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    omp.replies({'text': 'Ответ только у второго шага', 'hold': True})
    nvim.key('?Зачем здесь запрос?<CR>')
    omp.until('agent_start')
    nvim.key('<CR>')
    nvim.panel('Объяснение: Проверка')
    omp.release()
    omp.until('agent_end')
    nvim.screen_has('Ответ только у второго шага', visible=False)
    nvim.key('<BS>')
    nvim.panel('Ответ только у второго шага')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')


def abort_stream(nvim, omp, first):
    omp.replies(READ_FIRST, tool('teach_start', topic='Прерываемый разбор', steps=[first], more=True),
                {**READ_THIRD, 'hold': True})
    omp.send('/skill:teach Старт и отмена')
    nvim.screen_has('1/1…')
    with omp.park():
        omp.command({'type': 'abort', 'id': 'cancel-route'})
        ended = omp.until('agent_end')
        assert any(m.get('stopReason') == 'aborted' for m in ended['messages'])
    nvim.screen_has('1/1*')
    nvim.panel('Объяснение: Вход')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')


def queued_edits(nvim, omp, first, file, before, read_live, edit_step):
    refresh = tool('teach_refresh', frames=[{'steps': [first, edit_step]}])
    omp.replies(READ_FIRST, read_live, tool('teach_start', topic='Правка', steps=[first, edit_step]), DONE)
    omp.send('/skill:teach Разбери строку live.txt')
    omp.until('agent_end')
    nvim.key('<CR>')
    nvim.panel('Объяснение: Изменяемая строка')
    omp.replies({'text': 'Сохранённое объяснение ответа'})
    nvim.key('?Что здесь меняется?<CR>')
    omp.until('agent_end')
    nvim.panel('Сохранённое объяснение ответа')
    nvim.key('a')
    view = nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    with listener(str(omp.edit_plan) + '.release') as edit_gate:
        omp.background(
            {'text': 'Неизменённый файл', 'hold': True},
            {**READ_FIRST, 'hold': True, 'requireContext': 'Следующая правка'},
            read_live, refresh, DONE,
        )
        nvim.key('fОтмени до первого инструмента<CR>')
        held, _ = edit_gate.accept()
        with held:
            held.settimeout(8)
            nvim.key('fСледующая правка<CR>')
            nvim.screen_has('f…+1')
            assert not select.select([edit_gate], [], [], 0)[0], 'A queued edit started in parallel'
            omp.replies({'text': 'Ответ на ожидающий вопрос', 'hold': True})
            nvim.key('?Вопрос в фоне<CR>')
            question = omp.park()
            nvim.key('Fx')
            assert held.recv(1) == b'', 'First edit provider did not stop'
        queued, _ = edit_gate.accept()
        with queued, question:
            nvim.screen_has('f…')
            nvim.panel('Шаг 2 из 2')
            nvim.panel('Объяснение: Изменяемая строка')
            nvim.panel('Сохранённое объяснение ответа')
            nvim.screen_has('BEFORE_EDIT')
            assert file.read_text() == before
            assert view == nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
            nvim.key('R')
            nvim.panel('Правка отменена.')
            nvim.key('<Esc>')
            question.sendall(b'release\n')
            omp.until('agent_end')
            nvim.panel('Ответ на ожидающий вопрос')
            queued.sendall(b'release\n')
        nvim.screen_has('f✓')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')


def exact_diff(nvim, omp, file, before, after, read_live, edit_step):
    omp.replies(read_live, tool('teach_start', topic='Diff правки', steps=[edit_step]), DONE)
    omp.send('/skill:teach Разбери изменяемую строку')
    omp.until('agent_end')
    nvim.panel('Объяснение: Изменяемая строка')
    view = nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    omp.background(
        tool('write', i='Changing the line once', path=file.name, content=before.replace('BEFORE_EDIT', 'INTERMEDIATE')),
        tool('edit', path=file.name, old_string='INTERMEDIATE', new_string='AFTER_EDIT'),
        read_live, tool('teach_refresh', frames=[{'steps': [edit_step]}]), DONE,
    )
    nvim.key('fИзмени только вторую строку<CR>')
    nvim.screen_has('f✓')
    assert file.read_text() == after
    assert view == nvim.lua('return {vim.api.nvim_get_current_win(),vim.fn.winsaveview()}')
    nvim.key('D')
    nvim.panel('-BEFORE_EDIT')
    nvim.panel('+AFTER_EDIT')
    patch = nvim.lua('return table.concat(vim.fn.getline(1,"$"))')
    assert 'EARLIER_USER_TEXT' not in patch and 'INTERMEDIATE' not in patch, patch
    nvim.key('<Esc>q')
    nvim.wait('#a.nvim_list_tabpages()==1')


def _assistant_text(event):
    message = next(m for m in reversed(event['messages']) if m['role'] == 'assistant')
    assert message['stopReason'] == 'stop', message['stopReason']
    return ''.join(block['text'] for block in message['content'] if block['type'] == 'text').strip()


def _open_guide(nvim, omp, topic, *ranges, require=None):
    if omp.offline:
        steps = [dict(file=file, first=first, last=last, title=title, explanation=title) for file, first, last, title in ranges]
        reads = [dict(name='teach_read', arguments={key: item[key] for key in ('file', 'first', 'last')}) for item in steps]
        if require:
            reads[0]['requireContext'] = require
        omp.replies(*reads, dict(name='teach_start', arguments=dict(topic=topic or 'Verify', steps=steps)), {'text': 'Разбор открыт.'})
    omp.send('/skill:teach' + (' ' + topic if topic else ''))
    omp.until('agent_end')
    nvim.panel(f'Шаг 1 из {len(ranges)}')


def _interrupt_question(nvim, omp, question, close):
    if omp.offline:
        omp.replies({'text': 'Ответ не завершён', 'hold': True})
    nvim.key('?' + question + '<CR>')
    omp.until('agent_start')
    provider = omp.park() if omp.offline else None
    if provider:
        provider.settimeout(8)
    try:
        close()
        ended = omp.until('agent_end')
        assert ended['messages'][-1].get('stopReason') == 'aborted', 'Question was not interrupted'
        if provider:
            assert provider.recv(1) == b'', 'Provider did not stop'
    finally:
        if provider:
            provider.close()


def followups(nvim, omp):
    verify = ('auth.py', 1, 4, 'Результаты verify')
    _open_guide(nvim, omp, 'Разбери login ровно в 3 шага: чтение email, поиск и 401, verify в auth.py. Только код двух файлов.',
                ('route.py', 4, 5, 'Чтение email'), ('route.py', 6, 8, 'Поиск'), verify)
    nvim.key('<CR>')
    nvim.panel('Шаг 2 из 3')
    for question, answer in [('Почему здесь 401?', 'Пользователь не найден.'), ('А где проверяется пароль?', 'В auth.py, verify.')]:
        if omp.offline:
            omp.replies({'text': answer})
        nvim.key('?' + question + '<CR>')
        received = _assistant_text(omp.until('agent_end'))
        assert received, f'No answer to {question!r}'
        nvim.panel(received.splitlines()[0])
        nvim.panel(question)
        nvim.panel('Шаг 2 из 3')
    nvim.key('<CR>')
    nvim.screen_has('Файл: auth.py')
    nvim.key('q')
    nvim.wait('#a.nvim_list_tabpages()==1')

    topic = 'Тема следующего разбора: только функция verify из auth.py и оба её результата.'
    if omp.offline:
        omp.replies({'text': 'Ок'})
    omp.send(topic + ' Один шаг, с определения verify, без вызывающего кода. Пока ответь «ок».')
    omp.until('agent_end')
    _open_guide(nvim, omp, '', verify, require=topic)
    nvim.screen_has('Файл: auth.py')
    _interrupt_question(nvim, omp, 'Объясни ещё раз', lambda: nvim.key('q'))
    nvim.wait('#a.nvim_list_tabpages()==1')

    _open_guide(nvim, omp, 'Только определение verify и проверка пароля, один шаг в auth.py.', verify)
    _interrupt_question(nvim, omp, 'Опиши проверку', lambda: stop(nvim.editor))
    if omp.offline:
        omp.replies({'text': 'ГОТОВ'})
    omp.send('Ответь только словом ГОТОВ.')
    assert 'ГОТОВ' in _assistant_text(omp.until('agent_end')).upper()
    print('PASS: OMP same-session follow-ups and inherited topic, interrupt by q and editor exit, session still usable')


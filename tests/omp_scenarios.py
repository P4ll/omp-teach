"""Protocol scenarios exercised in order against the same OMP session."""
import shutil
import socket

from support import tool


def step(file, first, last):
    return dict(file=file, first=first, last=last, title=file, explanation='Проверка')


FIRST = step('route.py', 4, 5)
SECOND = step('route.py', 6, 8)
NESTED = step('auth.py', 1, 4)
DONE = {'text': 'Готово'}
WRITE = tool('write', i='Writing probe file', path='probe', content='normal')

QUESTIONS = [('Why?', 'answer 0', False), ('¿Por qué?', 'respuesta 1', False),
             ('Объясни проще', 'answer 2', True), ('Why again?', 'answer 3', False)]


def orca_activity(h):
    shutil.copyfile(h.root / 'auth.py', h.root / 'auth-next.py')
    moved = {**NESTED, 'file': 'auth-next.py'}
    h.replies(tool('teach_read', file='route.py', first=4, last=5),
            tool('teach_read', file='auth.py', first=1, last=4),
            tool('teach_start', topic='Login', steps=[FIRST, NESTED]), DONE)
    h.prompt('/skill:teach Login')
    peer = h.panel()
    route = peer.route
    assert route['steps'][0]['file'] == 'route.py', route
    peer.send('ready')
    opened = h.until('tool_execution_end', toolName='teach_start')
    assert 'Разбор открыт в Neovim.' in str(opened), opened
    h.until('agent_end')
    waiting, started = h.signal_pipe('orca-edit-waiting')
    h.background(tool('read', i='Reading login', path='route.py'),
               tool('bash', i='Checking missing file', command='test -f missing'),
               tool('bash', i='Checking login source', command='test -s route.py # not for display'),
               tool('teach_read', file='route.py', first=4, last=5),
               tool('teach_read', file='auth-next.py', first=1, last=4),
               tool('teach_refresh', frames=[{'steps': [FIRST, moved]}]),
               {**DONE, 'hold': True, 'waiting': waiting})
    peer.edit(1, 1, 'Check the login source')
    path = h.launched_path()
    assert started.get(timeout=8) == 'waiting'
    with socket.socket(socket.AF_UNIX) as viewer:
        viewer.settimeout(5)
        viewer.connect(path)
        with viewer.makefile(encoding='utf-8') as activity:
            output = []
            for line in activity:
                output.append(line)
                if '✓ teach_refresh' in line:
                    break
            else:
                raise AssertionError(output)
            trace = ''.join(output)
            assert '→ read · route.py' in trace and '✓ bash · Checking login source' in trace, trace
            assert '✗ bash · Checking missing file' in trace and 'not for display' not in trace, trace
            assert 'Текущий файл: route.py' in trace, trace
            peer.send('position', index=2)
            assert activity.readline().strip() == 'Текущий файл: auth.py'
            h.release(edit=True)
            refreshed = peer.read()
            assert refreshed['type'] == 'edit_result' and 'frames' in refreshed, refreshed
            assert '✓ Правка завершена. Готово' in activity.readline()
            assert activity.readline().strip() == 'Текущий файл: auth-next.py'
            peer.send('stop')
            assert activity.read() == ''
    peer.expect_closed()
    print('PASS: Orca launches a walkthrough and streams real edit activity beside OMP, without raw commands')


def open_initial_route(h):
    h.replies(WRITE, tool('teach_read', file='outside', first=1, last=1),
            tool('teach_read', file='large', first=1, last=1),
            tool('teach_read', file='route.py', first=100, last=101),
            tool('teach_read', file='route.py', first=4, last=8),
            tool('teach_start', topic='Login', steps=[FIRST, SECOND]), DONE)
    h.prompt('/skill:teach Login')
    for reason in ('вне проекта', '2 МиБ', 'Диапазон вне файла'):
        event = h.until('tool_execution_end', toolName='teach_read')
        assert reason in str(event), event
    assert not (h.root / 'probe').exists(), 'Write allowed during Teach'
    path = h.launched_path()
    stale = h.panel(path)
    stale.expect_closed('A peer that never sends ready must be evicted')
    fallback = h.until('tool_execution_end', toolName='teach_start')
    assert path in str(fallback), fallback
    h.until('agent_end')
    peer = h.panel(path)
    route = peer.route
    assert stale.route == route and route['steps'][1]['before'][-1].startswith('    email')
    peer.send('ready')
    peer.send('position', index=2)
    return peer


def ask_questions(h, peer):
    for i, (question, answer, preset) in enumerate(QUESTIONS):
        h.replies(WRITE, {'text': answer})
        peer.send('question', index=2, request=i+1, first=6, question=question, preset=preset)
        assert peer.read()['answer'] == answer
        end = h.until('agent_end')
        assert not (h.root / 'probe').exists(), 'Write allowed during question'
        last = next(m for m in reversed(end['messages']) if m['role'] == 'custom' and m['customType'].startswith('omp.teach:'))
        language_rule = 'Use the language of the current step' if preset else 'Match the language of the typed question'
        assert language_rule in last['content'], last
    assert 'answer 0' not in last['content'] and 'answer 2' in last['content']
    h.replies({'error': 'HTTP 401 invalid api key PRIVATE'})
    peer.send('question', index=2, request=5, first=6, question='error')
    error = peer.read()['error']
    assert 'авторизац' in error and 'PRIVATE' not in error, error
    h.until('agent_end')


def dive_and_disconnect(h, peer):
    h.replies(tool('teach_read', file='auth.py', first=1, last=4),
            tool('teach_start', topic='Verify', steps=[NESTED]), DONE)
    peer.send('dive', index=2, request=6, first=6, question='verify')
    branch = peer.read()
    assert branch['child']['steps'][0]['file'] == 'auth.py', branch
    peer.send('position', frame=branch['child']['frame'], index=1)
    end = h.until('agent_end')
    dive = next(m for m in reversed(end['messages']) if m['role'] == 'custom' and m['customType'].startswith('omp.teach:'))
    assert 'Use the language of the current step' in dive['content'], dive
    assert not list(h.state.rglob('*.json'))
    peer.sock.shutdown(socket.SHUT_WR)
    peer.expect_closed()


def persist_and_reopen(h, previous_id):
    auth = h.root / 'auth.py'
    original = auth.read_text()
    auth.write_text('# shifted\n' + original)
    h.prompt('/teach-resume')
    peer = h.panel()
    route = peer.route
    assert route['id'] != previous_id and route['index'] == 1 and not route['stale'], route
    assert route['steps'][0]['first'] == 2 and route['parents'][0]['index'] == 2, route
    assert [pair['answer'] for pair in route['parents'][0]['steps'][1]['history']] == [q[1] for q in QUESTIONS]
    peer.send('ready')
    h.until('extension_ui_request', method='notify')
    saved = h.notify('/teach-save').split()[-1]
    listing = h.notify('/teach-list')
    assert saved in listing and 'Login' in listing, listing
    files = list(h.state.rglob('*.json'))
    assert len(files) == 1 and 'check_password' not in files[0].read_text()
    assert files[0].stat().st_mode & 0o077 == 0
    h.prompt('/teach-stop')
    peer.expect_closed()
    h.prompt('/teach-resume ' + saved)
    peer = h.panel()
    route = peer.route
    assert route['steps'][0]['first'] == 2 and route['parents'][0]['index'] == 2, route
    assert len(route['parents'][0]['steps'][1]['history']) == 4
    peer.send('ready')
    h.until('extension_ui_request', method='notify')
    return peer, original


def verified_edit(h, peer, original):
    auth = h.root / 'auth.py'
    route = peer.route
    before = auth.read_text()
    fixed = before.replace('401', '403')
    updated = {**NESTED, 'first': 2, 'last': 5, 'explanation': 'Теперь отказ возвращает 403'}
    frames = [{'steps': [FIRST, SECOND]}, {'steps': [updated]}]
    refresh = tool('teach_refresh', frames=frames)
    waiting, started = h.signal_pipe('edit-waiting')
    h.background(tool('write', i='Changing test response', path='auth.py', content=fixed),
               tool('teach_read', file='auth.py', first=2, last=5),
               tool('teach_read', file='route.py', first=4, last=8), refresh,
               tool('write', i='Attempting write after refresh', path='late', content='late'),
               {**DONE, 'hold': True, 'waiting': waiting})

    plan = h.edit_plan.read_bytes()
    h.prompt('/plan on')
    h.until('response', id='/plan on')
    h.command({'type': 'get_state', 'id': 'plan-active'})
    assert h.until('response', id='plan-active')['data']['planModeEnabled'] is True
    peer.edit(100, 1, 'Return 403 while planning')
    denied = peer.read()
    assert (denied['type'], denied['request'], denied.get('error')) == (
        'edit_result', 100, 'Правки недоступны в режиме только чтения.'), denied
    assert h.edit_plan.read_bytes() == plan and auth.read_text() == before
    h.prompt('/plan off')
    h.until('response', id='/plan off')

    peer.edit(1, 1, 'Return 403 on invalid password')
    assert started.get(timeout=8) == 'waiting'
    while True:
        widget = h.until('extension_ui_request', method='setWidget')
        if '✓ write · auth.py' in str(widget):
            assert 'Текущий файл: auth.py' in str(widget), widget
            break
    peer.send('position', frame=route['parents'][0]['frame'], index=1)
    while True:
        widget = h.until('extension_ui_request', method='setWidget')
        if 'Текущий файл: route.py' in str(widget):
            break
    waiting, answering = h.signal_pipe('question-waiting')
    h.replies(WRITE, {'text': 'restored', 'hold': True, 'waiting': waiting})
    peer.send('question', index=1, request=2, first=4, question='Explain while the edit agent is busy')
    assert answering.get(timeout=8) == 'waiting'
    h.release(edit=True)
    waiting = peer.read()
    assert waiting == {'id': route['id'], 'type': 'edit_waiting', 'request': 1, 'check': True}, waiting
    h.release()
    assert peer.read()['answer'] == 'restored'
    h.until('agent_end')
    refreshed = peer.read()
    assert refreshed['type'] == 'edit_result' and refreshed['request'] == 1 and 'error' not in refreshed, refreshed
    parent, child = (frame['steps'] for frame in refreshed['frames'])
    assert parent[0]['history'][-1]['answer'] == 'restored', parent
    assert child[0]['explanation'] == updated['explanation'] and 'return 403' in '\n'.join(child[0]['lines'])
    assert refreshed['changes'] == [dict(file='auth.py', before='# shifted\n'+original, after=fixed)], refreshed
    assert auth.read_text() == fixed and not (h.root / 'late').exists() and not (h.root / 'probe').exists()
    return refresh


def refresh_after_shell(h, peer, refresh):
    h.background(tool('bash', i='Checking the project', command='test -f route.py'), refresh, DONE)
    peer.edit(3, 1, 'Refresh without pinning after a shell command')
    failed = peer.read()
    assert failed['type'] == 'edit_result' and failed['reload'] and 'frames' not in failed, failed
    assert 'Сначала обновите разбор' in h.notify('/teach-save')
    h.background(tool('teach_read', file='route.py', first=4, last=8),
               tool('teach_read', file='auth.py', first=2, last=5), refresh, DONE)
    peer.edit(4, 1, 'Refresh the walkthrough')
    assert 'frames' in peer.read()


def cancel_while_busy(h, peer):
    h.replies(WRITE, {'text': 'ordinary done', 'hold': True})
    h.prompt('Ordinary work')
    h.until('tool_execution_end', toolName='write')
    while h.until('message_start')['message']['role'] != 'assistant':
        pass
    assert (h.root / 'probe').read_text().strip() == 'normal'
    waiting, started = h.signal_pipe('second-edit-waiting')
    cancelled, stopped = h.signal_pipe('edit-cancelled')
    h.background({'text': 'waiting', 'hold': True, 'waiting': waiting, 'aborted': cancelled})
    peer.edit(5, 1, 'Start edit while OMP is busy')
    assert started.get(timeout=8) == 'waiting'
    peer.send('question', index=1, request=6, first=4, question='busy')
    busy = peer.read()
    assert 'занят' in busy['error'], busy
    peer.send('stop')
    assert peer.data.readline() == b''
    assert stopped.get(timeout=8) == 'cancelled'
    peer.close()
    h.release()
    end = h.until('agent_end')
    assert end['messages'][-1]['stopReason'] == 'stop', end['messages'][-1]


def restart_session(h, original):
    h.prompt('/teach-resume')
    peer = h.panel()
    route = peer.route
    assert route['stale'] and route['index'] == 1 and not route['parents'], route
    peer.send('ready')
    h.until('extension_ui_request', method='notify')
    assert 'Сначала обновите разбор' in h.notify('/teach-save')
    h.command({'type': 'new_session', 'id': 'clean-session'})
    h.until('response', id='clean-session')
    peer.expect_closed()
    auth = h.root / 'auth.py'
    auth.write_text(original + '\n' + original)
    assert 'неоднознач' in h.notify('/teach-resume').lower()
    auth.write_text(original.replace('401', '402'))
    assert 'изменён' in h.notify('/teach-resume')
    assert 'не найден' in h.notify('/teach-resume ../x')


def start_partial_route(h):
    h.replies(tool('teach_read', file='route.py', first=4, last=8),
            tool('teach_start', topic='Login', steps=[FIRST], more=True),
            tool('teach_append', steps=[SECOND, NESTED], done=False),
            tool('teach_append', steps=[SECOND], done=False),
            {'error': '503 PRIVATE_PROVIDER'})
    h.prompt('/skill:teach Login partial')
    peer = h.panel()
    route = peer.route
    assert route['loading'] and len(route['steps']) == 1
    peer.send('ready')
    rejected = h.until('tool_execution_end', toolName='teach_append')
    assert 'Сначала проверь teach_read' in str(rejected), rejected
    appended = peer.read()
    assert appended['type'] == 'route_append' and len(appended['steps']) == 1 and appended['steps'][0]['first'] == 6, appended
    peer.send('position', index=2)
    partial = peer.read()
    assert partial['type'] == 'route_end' and 'провайдер' in partial['error'].lower() and 'PRIVATE_PROVIDER' not in str(partial), partial
    h.until('agent_end')
    return peer


def cancel_partial_edits(h, peer):
    wait_flag, started = h.signal_pipe('cancel-partial-wait')
    abort_flag, aborted = h.signal_pipe('cancel-partial-ack')
    updated_route = (h.root / 'route.py').read_text().replace('401', '403')
    h.background(tool('write', i='Writing partial login fix', path='route.py', content=updated_route),
               {**DONE, 'hold': True, 'waiting': wait_flag, 'aborted': abort_flag})
    peer.edit(1, 2, 'Apply and cancel after writing')
    assert started.get(timeout=8) == 'waiting'
    peer.send('cancel_edit', request=1)
    assert aborted.get(timeout=8) == 'cancelled'
    outcome = peer.read()
    assert 'отменена' in outcome['error'] and outcome['reload'] and 'frames' not in outcome, outcome
    assert outcome['changes'][0]['after'] == updated_route
    assert (h.root / 'route.py').read_text() == updated_route
    assert 'Сначала обновите разбор' in h.notify('/teach-save')
    wait_flag, started = h.signal_pipe('cancel-refresh-wait')
    abort_flag, aborted = h.signal_pipe('cancel-refresh-ack')
    h.background({**DONE, 'hold': True, 'waiting': wait_flag, 'aborted': abort_flag})
    peer.edit(2, 2, 'Refresh an already stale route without writing')
    assert started.get(timeout=8) == 'waiting'
    peer.send('cancel_edit', request=2)
    assert aborted.get(timeout=8) == 'cancelled'
    outcome = peer.read()
    assert 'отменена' in outcome['error'] and not outcome.get('reload'), outcome
    assert 'Сначала обновите разбор' in h.notify('/teach-save')
    peer.send('stop')
    peer.expect_closed()
    return updated_route


def prepare_git(h, original, updated_route):
    # Only this disposable project gets commits and repository config.
    auth = h.root / 'auth.py'
    auth.write_text(original)
    h.git('init', '-qb', 'master')
    h.git('config', 'user.name', 'Teach test')
    h.git('config', 'user.email', 'teach@test.invalid')
    h.git('add', '--', 'auth.py', 'route.py')
    h.git('commit', '-qm', 'base')
    h.git('switch', '-qc', 'feature')
    auth.write_text(original.replace('401', '403'))
    h.git('add', '--', 'auth.py')
    h.git('commit', '-qm', 'reject with 403')
    (h.root / 'route.py').write_text(updated_route + '# WORKTREE_ONLY\n')
    h.git('config', 'diff.external', f'touch {h.root / "EXTERNAL_DIFF_RAN"}')


def git_review(h):
    assert 'не найдена' in h.notify('/skill:teach Compare this branch to absent')
    assert 'Нет изменений' in h.notify('/skill:teach Compare this branch to feature')
    assert 'одну базовую ветку' in h.notify('/skill:teach Compare this branch to --output=/tmp/unsafe')
    shell = tool('bash', i='Attempting to write', command='touch SHELL_RAN')
    h.replies(shell, tool('teach_git'), tool('teach_git', file='../outside'),
            tool('teach_git', file='auth.py'), tool('teach_read', file='auth.py', first=1, last=4),
            tool('teach_start', topic='Git: 401 → 403', steps=[NESTED]), DONE)
    h.prompt('/skill:teach Объясни изменения текущей ветки относительно master')
    summary = h.until('tool_execution_end', toolName='teach_git')
    assert 'auth.py' in str(summary) and 'WORKTREE_ONLY' not in str(summary), summary
    rejected = h.until('tool_execution_end', toolName='teach_git')
    assert 'относительный путь' in str(rejected), rejected
    patch = h.until('tool_execution_end', toolName='teach_git')
    assert 'return 401' in str(patch) and 'return 403' in str(patch) and 'WORKTREE_ONLY' not in str(patch), patch
    peer = h.panel()
    route = peer.route
    assert route['base'] == 'master' and route['dirty'] and not route['queuedEdits'], route
    peer.send('ready')
    h.until('agent_end')
    peer.edit(1, 1, 'Attempt an edit in read-only review')
    assert 'недоступна' in peer.read()['error']
    h.replies(shell, {'text': '403 отражает отказ в доступе'})
    peer.send('question', index=1, request=2, first=1, question='Что вернётся?')
    assert '403' in peer.read()['answer']
    h.until('agent_end')
    assert not (h.root / 'SHELL_RAN').exists() and not (h.root / 'EXTERNAL_DIFF_RAN').exists()
    git_id = h.notify('/teach-save').split()[-1]
    peer.send('stop')
    peer.expect_closed()
    h.prompt('/teach-resume ' + git_id)
    peer = h.panel()
    route = peer.route
    assert route['base'] == 'master' and not route['queuedEdits'], route
    peer.send('ready')
    h.until('extension_ui_request', method='notify')
    peer.send('stop')
    peer.expect_closed()



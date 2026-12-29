"""Real OMP with a local scripted provider and a Unix-socket client instead of Neovim."""
import json
import os
from pathlib import Path
import queue
import re
import shutil
import socket
import subprocess as sp
import tempfile
import threading
import time

base = Path(__file__).resolve().parent


def tool(name, **args):
    return {'name': name, 'arguments': args}


def run(tmp, in_orca=False):
    root = tmp / 'project'
    shutil.copytree(base / 'example', root)
    (root / 'outside').symlink_to(base / 'test.py')
    (root / 'large').write_bytes(b'x' * (2 * 1024 * 1024 + 1))
    state = tmp / 'state'
    plan = tmp / 'plan.json'
    edit_plan = tmp / 'plan.json.edit'
    # Capture the launch address without interacting with any desktop editor.
    launcher = tmp / 'nvim'
    launcher.write_text('#!/bin/sh\n[ -n "$NVIM" ] && printf "%s\\n" "$4" > "$TEACH_TEST_ADDRESS"\n')
    launcher.chmod(0o700)
    address = tmp / 'launch'
    os.mkfifo(address)
    launches = queue.Queue()

    def listen():
        for _ in range(2 if in_orca else 4):
            with address.open() as pipe:
                launches.put(re.search(r'/tmp/omp-teach-[^/]+/(?:ui|activity)', pipe.readline())[0])

    threading.Thread(target=listen, daemon=True).start()
    env = {k: v for k, v in os.environ.items() if not k.startswith(('ORCA_', 'CMUX_'))}
    env.update(PATH=str(tmp) + os.pathsep + env['PATH'], XDG_STATE_HOME=str(state),
               TEACH_TEST_PLAN=str(plan), TEACH_TEST_ADDRESS=str(address),
               PI_CODING_AGENT_DIR=str(tmp / 'agent'), PI_CONFIG_DIR=str(tmp / 'config'))
    if in_orca:
        env.pop('NVIM', None)
        orca = tmp / 'orca'
        orca.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$TEACH_TEST_ADDRESS"\n')
        orca.chmod(0o700)
        env.update(ORCA_TERMINAL_HANDLE='term_fixture', ORCA_CLI_COMMAND=str(orca))
    else:
        env['NVIM'] = str(address)
    cmd = ['omp', '--mode', 'rpc', '--no-lsp', '--no-session', '--no-skills', '--skill', str(base / 'teach'),
           '--trusted-extension', str(base / 'index.ts'), '--trusted-extension', str(base / 'test-provider.ts'),
           '--model', 'teach-test/fixture']
    with sp.Popen(cmd, cwd=root, env=env, stdin=sp.PIPE, stdout=sp.PIPE, text=True) as omp:
        events = queue.Queue()

        def read():
            for line in omp.stdout:
                events.put(json.loads(line))
            events.put(None)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()

        def until(kind, **fields):
            deadline = time.monotonic() + 16
            while True:
                e = events.get(timeout=max(0, deadline - time.monotonic()))
                assert e is not None, 'OMP exited'
                assert e['type'] != 'extension_error' and not (e['type'] == 'response' and not e.get('success')), e
                if e['type'] == 'agent_end' and kind == 'tool_execution_end':
                    raise AssertionError((fields, e['messages'][-1]))
                if e['type'] == kind and all(e.get(k) == v for k, v in fields.items()):
                    return e

        def prompt(text):
            omp.stdin.write(json.dumps({'type': 'prompt', 'message': text, 'id': text}) + '\n')
            omp.stdin.flush()

        def notify(text):
            prompt(text)
            return until('extension_ui_request', method='notify')['message']

        def replies(*actions):
            plan.write_text(json.dumps(actions))

        def background(*actions):
            edit_plan.write_text(json.dumps(actions))

        def signal_pipe(name):
            path = tmp / name
            os.mkfifo(path)
            received = queue.Queue()

            def read_signal():
                with path.open() as pipe:
                    received.put(pipe.readline().strip())

            threading.Thread(target=read_signal, daemon=True).start()
            return str(path), received

        def connect(path):
            sock = socket.socket(socket.AF_UNIX)
            sock.settimeout(10)
            sock.connect(path)
            data = sock.makefile('rb')
            return sock, data, json.loads(data.readline())

        def send(kind, **attrs):
            sock.sendall((json.dumps(dict(type=kind, id=route['id'], **attrs)) + '\n').encode())

        def step(file, first, last):
            return dict(file=file, first=first, last=last, title=file, explanation='Проверка')

        def edit(request, target, question):
            send('edit', index=1, request=request, question=question,
                 target={key: target[key] for key in ('file', 'first', 'last', 'title')})

        first = step('route.py', 4, 5)
        second = step('route.py', 6, 8)
        nested = step('auth.py', 1, 4)
        done = {'text': 'Готово'}
        write = tool('write', i='Writing probe file', path='probe', content='normal')
        try:
            until('ready')
            if in_orca:
                shutil.copyfile(root / 'auth.py', root / 'auth-next.py')
                moved = {**nested, 'file': 'auth-next.py'}
                replies(tool('teach_read', file='route.py', first=4, last=5),
                        tool('teach_read', file='auth.py', first=1, last=4),
                        tool('teach_start', topic='Login', steps=[first, nested]), done)
                prompt('/skill:teach Login')
                sock, data, route = connect(launches.get(timeout=8))
                with sock, data:
                    assert route['steps'][0]['file'] == 'route.py', route
                    send('ready')
                    opened = until('tool_execution_end', toolName='teach_start')
                    assert 'Разбор открыт в Neovim.' in str(opened), opened
                    until('agent_end')
                    waiting, started = signal_pipe('orca-edit-waiting')
                    background(tool('read', i='Reading login', path='route.py'),
                               tool('bash', i='Checking missing file', command='test -f missing'),
                               tool('bash', i='Checking login source', command='test -s route.py # not for display'),
                               tool('teach_read', file='route.py', first=4, last=5),
                               tool('teach_read', file='auth-next.py', first=1, last=4),
                               tool('teach_refresh', frames=[{'steps': [first, moved]}]),
                               {**done, 'hold': True, 'waiting': waiting})
                    edit(1, first, 'Check the login source')
                    path = launches.get(timeout=8)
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
                            send('position', index=2)
                            assert activity.readline().strip() == 'Текущий файл: auth.py'
                            edit_plan.write_text('release')
                            refreshed = json.loads(data.readline())
                            assert refreshed['type'] == 'edit_result' and 'frames' in refreshed, refreshed
                            assert '✓ Правка завершена. Готово' in activity.readline()
                            assert activity.readline().strip() == 'Текущий файл: auth-next.py'
                            send('stop')
                            assert activity.read() == ''
                    assert data.readline() == b''
                print('PASS: Orca launches a walkthrough and streams real edit activity beside OMP, without raw commands')
                return
            replies(write, tool('teach_read', file='outside', first=1, last=1),
                    tool('teach_read', file='large', first=1, last=1),
                    tool('teach_read', file='route.py', first=100, last=101),
                    tool('teach_read', file='route.py', first=4, last=8),
                    tool('teach_start', topic='Login', steps=[first, second]), done)
            prompt('/skill:teach Login')
            for reason in ('вне проекта', '2 МиБ', 'Диапазон вне файла'):
                event = until('tool_execution_end', toolName='teach_read')
                assert reason in str(event), event
            assert not (root / 'probe').exists(), 'Write allowed during Teach'
            path = launches.get(timeout=8)
            stale, pending, initial = connect(path)
            assert pending.readline() == b'', 'A peer that never sends ready must be evicted'
            stale.close()
            pending.close()
            fallback = until('tool_execution_end', toolName='teach_start')
            assert path in str(fallback), fallback
            until('agent_end')
            sock, data, route = connect(path)
            assert initial == route and route['steps'][1]['before'][-1].startswith('    email')
            send('ready')
            send('position', index=2)
            questions = [('Why?', 'answer 0', False), ('¿Por qué?', 'respuesta 1', False),
                         ('Объясни проще', 'answer 2', True), ('Why again?', 'answer 3', False)]
            for i, (question, answer, preset) in enumerate(questions):
                replies(write, {'text': answer})
                send('question', index=2, request=i+1, first=6, question=question, preset=preset)
                assert json.loads(data.readline())['answer'] == answer
                end = until('agent_end')
                assert not (root / 'probe').exists(), 'Write allowed during question'
                last = next(m for m in reversed(end['messages']) if m['role'] == 'custom' and m['customType'].startswith('omp.teach:'))
                language_rule = 'Use the language of the current step' if preset else 'Match the language of the typed question'
                assert language_rule in last['content'], last
            assert 'answer 0' not in last['content'] and 'answer 2' in last['content']
            replies({'error': 'HTTP 401 invalid api key PRIVATE'})
            send('question', index=2, request=5, first=6, question='error')
            error = json.loads(data.readline())['error']
            assert 'авторизац' in error and 'PRIVATE' not in error, error
            until('agent_end')
            replies(tool('teach_read', file='auth.py', first=1, last=4),
                    tool('teach_start', topic='Verify', steps=[nested]), done)
            send('dive', index=2, request=6, first=6, question='verify')
            branch = json.loads(data.readline())
            assert branch['steps'][0]['file'] == 'auth.py', branch
            end = until('agent_end')
            dive = next(m for m in reversed(end['messages']) if m['role'] == 'custom' and m['customType'].startswith('omp.teach:'))
            assert 'Use the language of the current step' in dive['content'], dive
            assert not list(state.rglob('*.json'))
            sock.shutdown(socket.SHUT_WR)
            assert data.readline() == b''
            data.close()
            sock.close()
            auth = root / 'auth.py'
            original = auth.read_text()
            auth.write_text('# shifted\n' + original)
            prompt('/teach-resume')
            sock, data, route = connect(launches.get(timeout=8))
            assert route['id'] != initial['id'] and route['index'] == 1 and not route['stale'], route
            assert route['steps'][0]['first'] == 2 and route['parents'][0]['index'] == 2, route
            assert [pair['answer'] for pair in route['parents'][0]['steps'][1]['history']] == [q[1] for q in questions]
            send('ready')
            until('extension_ui_request', method='notify')
            saved = notify('/teach-save').split()[-1]
            listing = notify('/teach-list')
            assert saved in listing and 'Login' in listing, listing
            files = list(state.rglob('*.json'))
            assert len(files) == 1 and 'check_password' not in files[0].read_text()
            assert files[0].stat().st_mode & 0o077 == 0
            prompt('/teach-stop')
            assert data.readline() == b''
            data.close()
            sock.close()
            prompt('/teach-resume ' + saved)
            sock, data, route = connect(launches.get(timeout=8))
            assert route['steps'][0]['first'] == 2 and route['parents'][0]['index'] == 2, route
            assert len(route['parents'][0]['steps'][1]['history']) == 4
            send('ready')
            until('extension_ui_request', method='notify')
            fixed = auth.read_text().replace('401', '403')
            updated = {**nested, 'first': 2, 'last': 5, 'explanation': 'Теперь отказ возвращает 403'}
            frames = [{'steps': [first, second]}, {'steps': [updated]}]
            refresh = tool('teach_refresh', frames=frames)
            waiting, started = signal_pipe('edit-waiting')
            background(tool('write', i='Changing test response', path='auth.py', content=fixed),
                       tool('teach_read', file='auth.py', first=2, last=5),
                       tool('teach_read', file='route.py', first=4, last=8), refresh,
                       tool('write', i='Attempting write after refresh', path='late', content='late'),
                       {**done, 'hold': True, 'waiting': waiting})
            edit(1, updated, 'Return 403 on invalid password')
            assert started.get(timeout=8) == 'waiting'
            while True:
                widget = until('extension_ui_request', method='setWidget')
                if '✓ write · auth.py' in str(widget):
                    assert 'Текущий файл: auth.py' in str(widget), widget
                    break
            send('back')
            send('position', index=1)
            while True:
                widget = until('extension_ui_request', method='setWidget')
                if 'Текущий файл: route.py' in str(widget):
                    break
            waiting, answering = signal_pipe('question-waiting')
            replies(write, {'text': 'restored', 'hold': True, 'waiting': waiting})
            send('question', index=1, request=2, first=4, question='Explain while the edit agent is busy')
            assert answering.get(timeout=8) == 'waiting'
            edit_plan.write_text('release')
            waiting = json.loads(data.readline())
            assert waiting == {'id': route['id'], 'type': 'edit_waiting', 'request': 1}, waiting
            plan.write_text('release')
            assert json.loads(data.readline())['answer'] == 'restored'
            until('agent_end')
            refreshed = json.loads(data.readline())
            assert refreshed['type'] == 'edit_result' and refreshed['request'] == 1 and 'error' not in refreshed, refreshed
            parent, child = refreshed['frames']
            assert parent[0]['history'][-1]['answer'] == 'restored', parent
            assert child[0]['explanation'] == updated['explanation'] and 'return 403' in '\n'.join(child[0]['lines'])
            assert auth.read_text() == fixed and not (root / 'late').exists() and not (root / 'probe').exists()
            root_refresh = tool('teach_refresh', frames=[frames[0]])
            background(root_refresh, done)
            edit(3, first, 'Refresh without pinning')
            failed = json.loads(data.readline())
            assert failed['type'] == 'edit_result' and failed['reload'] and 'frames' not in failed, failed
            assert 'Сначала обновите разбор' in notify('/teach-save')
            background(tool('teach_read', file='route.py', first=4, last=8), root_refresh, done)
            edit(4, first, 'Refresh the walkthrough')
            assert 'frames' in json.loads(data.readline())
            replies(write, {'text': 'ordinary done', 'hold': True})
            prompt('Ordinary work')
            until('tool_execution_end', toolName='write')
            while until('message_start')['message']['role'] != 'assistant':
                pass
            assert (root / 'probe').read_text().strip() == 'normal'
            waiting, started = signal_pipe('second-edit-waiting')
            cancelled, stopped = signal_pipe('edit-cancelled')
            background({'text': 'waiting', 'hold': True, 'waiting': waiting, 'aborted': cancelled})
            edit(5, first, 'Start edit while OMP is busy')
            assert started.get(timeout=8) == 'waiting'
            send('question', index=1, request=6, first=4, question='busy')
            busy = json.loads(data.readline())
            assert 'занят' in busy['error'], busy
            send('stop')
            assert data.readline() == b''
            assert stopped.get(timeout=8) == 'cancelled'
            data.close()
            sock.close()
            plan.write_text('release')
            end = until('agent_end')
            assert end['messages'][-1]['stopReason'] == 'stop', end['messages'][-1]
            prompt('/teach-resume')
            sock, data, route = connect(launches.get(timeout=8))
            assert route['stale'] and route['index'] == 1 and not route['parents'], route
            send('ready')
            until('extension_ui_request', method='notify')
            assert 'Сначала обновите разбор' in notify('/teach-save')
            omp.stdin.write(json.dumps({'type': 'new_session', 'id': 'clean-session'}) + '\n')
            omp.stdin.flush()
            until('response', id='clean-session')
            assert data.readline() == b''
            data.close()
            sock.close()
            auth.write_text(original + '\n' + original)
            assert 'неоднознач' in notify('/teach-resume').lower()
            auth.write_text(original.replace('401', '402'))
            assert 'изменён' in notify('/teach-resume')
            assert 'не найден' in notify('/teach-resume ../x')
            print('PASS: OMP, same-session reopen without saving, save/resume by ID, session isolation, verified edits and cancellation')
        finally:
            omp.terminate()
            reader.join(2)


for in_orca in (False, True):
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        run(Path(tmp).resolve(), in_orca)

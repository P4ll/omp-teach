"""Isolated OMP RPC process with scripted provider gates and a fake editor launcher."""
from contextlib import ExitStack, contextmanager
import json
import os
import queue
import re
import shutil
import socket
import subprocess as sp
import threading
import time

from support import BASE, listener, stop, wire


class Panel:
    def __init__(self, sock, data):
        self.sock = sock
        self.data = data
        self.route = self.read()
        self.frame = self.route['frame']

    def read(self):
        return json.loads(self.data.readline())

    def send(self, kind, **attrs):
        if kind in ('edit', 'question', 'dive', 'position'):
            attrs.setdefault('frame', self.frame)
        if kind == 'position':
            self.frame = attrs['frame']
        self.sock.sendall(wire(dict(type=kind, id=self.route['id'], **attrs)))

    def edit(self, request, index, question):
        self.send('edit', index=index, request=request, question=question)

    def expect_closed(self, message='Expected the panel connection to close'):
        assert self.data.readline() == b'', message
        self.close()

    def close(self):
        self.data.close()
        self.sock.close()


class OmpHarness:
    def __init__(self, tmp, root, env, process, stack, launches, gate, edit_gate):
        self.tmp = tmp
        self.root = root
        self.env = env
        self.process = process
        self.stack = stack
        self.launches = launches
        self.gate = gate
        self.edit_gate = edit_gate
        self.state = tmp / 'state'
        self.plan = tmp / 'plan.json'
        self.edit_plan = tmp / 'plan.json.edit'
        self.events = queue.Queue()
        self.reader = threading.Thread(target=self.read_events, daemon=True)
        self.reader.start()

    def read_events(self):
        for line in self.process.stdout:
            self.events.put(json.loads(line))
        self.events.put(None)

    def close(self):
        stop(self.process)
        self.reader.join(2)

    def until(self, kind, **fields):
        deadline = time.monotonic() + 16
        while True:
            event = self.events.get(timeout=max(0, deadline - time.monotonic()))
            assert event is not None, 'OMP exited'
            assert event['type'] != 'extension_error' and not (event['type'] == 'response' and not event.get('success')), event
            if event['type'] == 'agent_end' and kind == 'tool_execution_end':
                raise AssertionError((fields, event['messages'][-1]))
            if event['type'] == kind and all(event.get(k) == v for k, v in fields.items()):
                return event

    def command(self, message):
        self.process.stdin.write(wire(message))
        self.process.stdin.flush()

    def prompt(self, text):
        self.command({'type': 'prompt', 'message': text, 'id': text})

    def notify(self, text):
        self.prompt(text)
        return self.until('extension_ui_request', method='notify')['message']

    def replies(self, *actions):
        self.plan.write_text(json.dumps(actions))

    def background(self, *actions):
        self.edit_plan.write_text(json.dumps(actions))

    def release(self, *, edit=False):
        conn, _ = (self.edit_gate if edit else self.gate).accept()
        with conn:
            conn.sendall(b'release\n')

    def signal_pipe(self, name):
        path = self.tmp / name
        os.mkfifo(path)
        received = queue.Queue()

        def read_signal():
            with path.open() as pipe:
                received.put(pipe.readline().strip())

        threading.Thread(target=read_signal, daemon=True).start()
        return str(path), received

    def launched_path(self):
        return self.launches.get(timeout=8)

    def panel(self, path=None):
        sock = self.stack.enter_context(socket.socket(socket.AF_UNIX))
        sock.settimeout(10)
        sock.connect(self.launched_path() if path is None else path)
        return Panel(sock, self.stack.enter_context(sock.makefile('rb')))

    def git(self, *argv):
        return sp.run(['/usr/bin/git', *argv], cwd=self.root, env=self.env, text=True,
                      capture_output=True, check=True, timeout=5).stdout


def capture_launches(tmp, env, in_orca):
    # Capture the launch address without interacting with any desktop editor.
    launcher = tmp / 'nvim'
    launcher.write_text('#!/bin/sh\n[ -n "$NVIM" ] && printf "%s\\n" "$4" > "$TEACH_TEST_ADDRESS"\n')
    launcher.chmod(0o700)
    address = tmp / 'launch'
    os.mkfifo(address)
    launches = queue.Queue()

    def listen():
        for _ in range(2 if in_orca else 7):
            with address.open() as pipe:
                launches.put(re.search(r'/tmp/omp-teach-[^/]+/(?:ui|activity)', pipe.readline())[0])

    env['TEACH_TEST_ADDRESS'] = str(address)
    if in_orca:
        env.pop('NVIM', None)
        orca = tmp / 'orca'
        orca.write_text('#!/bin/sh\nprintf "%s\\n" "$*" > "$TEACH_TEST_ADDRESS"\n')
        orca.chmod(0o700)
        env.update(ORCA_TERMINAL_HANDLE='term_fixture', ORCA_CLI_COMMAND=str(orca))
    else:
        env['NVIM'] = str(address)
    threading.Thread(target=listen, daemon=True).start()
    return launches


def isolated_env(tmp):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('ORCA_', 'CMUX_', 'OMP_', 'PI_', 'GIT_'))}
    (tmp / 'home').mkdir()
    env.update(PATH=str(tmp) + os.pathsep + env['PATH'], HOME=str(tmp / 'home'), XDG_STATE_HOME=str(tmp / 'state'),
               XDG_CONFIG_HOME=str(tmp / 'config'), XDG_CACHE_HOME=str(tmp / 'cache'), XDG_DATA_HOME=str(tmp / 'data'),
               TEACH_TEST_PLAN=str(tmp / 'plan.json'), OMP_TEACH_RUNTIME=str(tmp / 'sessions'),
               PI_CODING_AGENT_DIR=str(tmp / 'agent'), PI_CONFIG_DIR=str(tmp / 'config'))
    return env


@contextmanager
def open_harness(tmp, in_orca):
    root = tmp / 'project'
    shutil.copytree(BASE / 'example', root)
    (root / 'outside').symlink_to(BASE / 'tests/test_nvim.py')
    (root / 'large').write_bytes(b'x' * (2 * 1024 * 1024 + 1))
    env = isolated_env(tmp)
    launches = capture_launches(tmp, env, in_orca)
    cmd = ['omp', '--mode', 'rpc', '--no-lsp', '--no-session', '--no-skills', '--offline', '--skill', str(BASE / 'teach'),
           '--trusted-extension', str(BASE / 'omp/index.ts'), '--trusted-extension', str(BASE / 'tests/test-provider.ts'),
           '--model', 'teach-test/fixture']
    with ExitStack() as stack:
        gate = stack.enter_context(listener(tmp / 'plan.json.release', timeout=8))
        edit_gate = stack.enter_context(listener(tmp / 'plan.json.edit.release', timeout=8))
        process = stack.enter_context(sp.Popen(cmd, cwd=root, env=env, stdin=sp.PIPE, stdout=sp.PIPE))
        harness = OmpHarness(tmp, root, env, process, stack, launches, gate, edit_gate)
        stack.callback(harness.close)
        harness.until('ready')
        yield harness

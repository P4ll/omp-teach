"""Launch OMP against the isolated Neovim profile; live credentials are opt-in."""
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess as sp
import time

from support import BASE, NDJSON, listener, stop, wire


class NvimOmp:
    def __init__(self, process, plan, gate, offline):
        self.process = process
        self.plan = plan
        self.edit_plan = Path(str(plan) + '.edit')
        self.gate = gate
        self.offline = offline
        self.events = NDJSON(process.stdout.fileno())

    def command(self, message):
        self.process.stdin.write(wire(message))
        self.process.stdin.flush()

    def send(self, text):
        self.command({'type': 'prompt', 'message': text})

    def until(self, kind, **fields):
        deadline = time.monotonic() + (12 if self.offline else 120)
        while (event := self.events.read(max(0, deadline - time.monotonic()))) is not None:
            assert event['type'] != 'extension_error' and not (event['type'] == 'response' and not event.get('success')), event
            if event['type'] == kind and event.get('isTerminal', True) and all(event.get(k) == v for k, v in fields.items()):
                return event
        raise AssertionError(f'OMP exited before {kind}')

    def replies(self, *actions):
        self.plan.write_text(json.dumps(actions))

    def background(self, *actions):
        self.edit_plan.write_text(json.dumps(actions))

    def park(self):
        return self.gate.accept()[0]

    def release(self):
        with self.park() as conn:
            conn.sendall(b'release\n')


def copy_live_agent(agent):
    source_cfg = Path(os.environ.get('PI_CONFIG_DIR') or '.omp').expanduser()
    profile = os.environ.get('OMP_PROFILE')
    source_dir = Path(os.environ.get('TEACH_LIVE_AGENT_DIR') or os.environ.get('PI_CODING_AGENT_DIR') or
                      (Path.home() / source_cfg / (f'profiles/{profile}/agent' if profile else 'agent'))).expanduser()
    # OMP opens only the sandbox copy of the live credentials and model config.
    for name in ('auth.json', 'agent.db', 'agent.db-wal', 'models.json', 'models.yml', 'models.yaml'):
        source = source_dir / name
        if source.is_file():
            shutil.copyfile(source, agent / name)


@contextmanager
def open_omp(root, sandbox, editor_env, *, offline):
    plan = sandbox / 'plan.json'
    env = dict(editor_env, NVIM=str(root / 'nvim.sock'))
    cmd = ['omp', '--mode', 'rpc', '--no-session', '--no-lsp', '--no-extensions', '--no-skills',
           '--trusted-extension', str(BASE / 'omp/index.ts'), '--skill', str(BASE / 'teach')]
    overlay = sandbox / 'omp-test.yml'
    overlay.write_text('skills:\n  enableSkillCommands: true\n')
    cmd += ['--config', str(overlay)]
    with ExitStack() as stack:
        if offline:
            env.update(TEACH_TEST_PLAN=str(plan), PI_EDIT_VARIANT='replace')
            cmd += ['--offline', '--trusted-extension', str(BASE / 'tests/test-provider.ts'), '--model', 'teach-test/fixture']
            gate = stack.enter_context(listener(str(plan) + '.release'))
        else:
            model = os.environ.get('TEACH_LIVE_MODEL')
            if model:
                cmd += ['--model', model]
            copy_live_agent(Path(env['PI_CODING_AGENT_DIR']))
            gate = None
        process = stack.enter_context(sp.Popen(cmd, cwd=root, env=env, stdin=sp.PIPE, stdout=sp.PIPE))
        stack.callback(stop, process)
        yield NvimOmp(process, plan, gate, offline)

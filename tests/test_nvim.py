"""Run a real Neovim on a private PTY: fake peer by default, real OMP with --offline or --live."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess as sp
import tempfile

from nvim_harness import open_nvim
from nvim_omp_harness import open_omp
from nvim_omp_scenarios import followups, scripted_route
from nvim_peer_scenarios import Routes
from support import BASE


def install(env, *options, check=True):
    return sp.run(['sh', str(BASE / 'install.sh'), *options], env=env,
                  capture_output=True, text=True, timeout=5, check=check)


def installer(tmp):
    agent, config = tmp / 'agent', tmp / 'config'
    paths = [agent / 'skills/teach/SKILL.md', config / 'nvim-test/lua/omp_teach',
             config / 'nvim-test/plugin/omp_teach.lua', agent / 'extensions/teach.ts']
    sources = [BASE / 'teach/SKILL.md', BASE / 'nvim/lua/omp_teach',
               BASE / 'nvim/plugin/omp_teach.lua', BASE / 'omp/index.ts']
    env = dict(os.environ, PI_CODING_AGENT_DIR=str(agent), XDG_CONFIG_HOME=str(config), NVIM_APPNAME='nvim-test')

    last = paths[-1]
    last.parent.mkdir(parents=True)
    for target in (last, last.parent):
        if target == last:
            target.write_text('not ours')
        else:
            target.rmdir()
            target.symlink_to(tmp / 'missing')
        refused = install(env, check=False)
        assert refused.returncode != 0 and str(target) in refused.stderr, refused
        assert all(not p.parent.exists() for p in paths[:-1]), paths
        install(env, 'remove')
        if target == last:
            assert target.read_text() == 'not ours'
        else:
            assert target.readlink() == tmp / 'missing'
        target.unlink()
    for options in ((), ('install',)):
        install(env, *options)
        assert [p.readlink() for p in paths] == sources
        assert paths[1].is_dir()
    for _ in range(2):
        install(env, 'remove')
        assert not any(p.exists() or p.is_symlink() for p in paths)
    print('PASS: installer preflights last target and its parent, preserves foreign paths, installs and removes idempotently')


def copy_profile(source, target):
    # Replace this checkout's Teach links instead of copying files or dereferencing the Lua directory.
    owned = {BASE / path for path in ('nvim/lua/omp_teach', 'nvim/plugin/omp_teach.lua',
                                     'omp_teach.lua', 'omp_teach_plugin.lua')}

    def skip_owned(directory, entries):
        return [name for name in entries if name == '.git' or
                ((path := Path(directory) / name).is_symlink() and path.resolve() in owned)]

    shutil.copytree(source, target, ignore=skip_owned, dirs_exist_ok=True)


def prepare_editor(sandbox, source):
    isolated = {k: v for k, v in os.environ.items() if not k.startswith(('ORCA_', 'CMUX_', 'NVIM', 'OMP_', 'PI_'))}
    config = sandbox / 'config'
    env = dict(isolated, HOME=str(sandbox / 'home'), XDG_CONFIG_HOME=str(config),
               XDG_DATA_HOME=str(sandbox / 'data'), XDG_CACHE_HOME=str(sandbox / 'cache'),
               XDG_STATE_HOME=str(sandbox / 'state'), NVIM_APPNAME='nvim-test',
               PI_CODING_AGENT_DIR=str(sandbox / 'agent'), OMP_TEACH_RUNTIME=str(sandbox / 'sessions'))
    Path(env['HOME']).mkdir()
    nvim_cfg = config / env['NVIM_APPNAME']
    if source is not None:
        copy_profile(source, nvim_cfg)
    sp.run(['sh', str(BASE / 'install.sh')], env=env, check=True, timeout=5)
    if source is None:
        (nvim_cfg / 'init.lua').write_text("vim.g.mapleader = ' '\nvim.opt.shortmess:append('I')\n")
    return env


def run(sandbox, args, parser):
    installer(sandbox)
    if args.installer_only:
        return
    root = sandbox / 'project'
    shutil.copytree(BASE / 'example', root, dirs_exist_ok=True)
    files = {p: p.read_bytes() for p in root.iterdir()}
    source = None
    if args.config is not None:
        source = Path(args.config).expanduser() if args.config else (
            Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config') / (os.environ.get('NVIM_APPNAME') or 'nvim'))
        if not source.is_dir():
            parser.error(f'Neovim config directory not found: {source}')
    env = prepare_editor(sandbox, source)
    with open_nvim(root, env) as nvim:
        if args.offline or args.live:
            with open_omp(root, sandbox, env, offline=args.offline) as omp:
                omp.until('ready')
                if args.offline:
                    scripted_route(nvim, omp)
                followups(nvim, omp)
        else:
            Routes(nvim).run()
        assert all(p.read_bytes() == content for p, content in files.items())


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--offline', action='store_true', help='real OMP with the local scripted provider')
    mode.add_argument('--live', action='store_true', help='real OMP with a real model; can use network and incur charges')
    parser.add_argument('--config', nargs='?', const='', metavar='DIR', help='use a private copy of a Neovim config (default: your config)')
    parser.add_argument('--installer-only', action='store_true')
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir='/tmp') as tmp:
        run(Path(tmp).resolve(), args, parser)


if __name__ == '__main__':
    main()

"""Real Neovim on a private PTY with a MessagePack RPC control socket."""
from contextlib import contextmanager
import json
import os
import pty
import re
import signal
import subprocess as sp
import termios
import threading
import time

import msgpack

from support import listener, stop


class Nvim:
    def __init__(self, root, editor, master, server):
        self.root = root
        self.editor = editor
        self.master = master
        self.unpacker = msgpack.Unpacker(raw=False)
        self.terminal_output = bytearray()
        threading.Thread(target=self.drain, args=(master,), daemon=True).start()
        self.rpc, _ = server.accept()
        self.rpc.settimeout(12)

    def drain(self, fd):
        try:
            while chunk := os.read(fd, 65536):
                self.terminal_output.extend(chunk)
                del self.terminal_output[:-16384]
        except OSError:
            pass


    def lua(self, code, *values):
        self.rpc.sendall(msgpack.packb([0, 1, 'nvim_exec_lua', [code, values]]))
        while True:
            for kind, _, err, result in self.unpacker:
                assert kind == 1 and not err, err
                return result
            try:
                data = self.rpc.recv(65536)
            except TimeoutError as error:
                raise AssertionError((code, bytes(self.terminal_output).decode(errors='replace'))) from error
            assert data, 'Neovim closed'
            self.unpacker.feed(data)


    def wait(self, expr, timeout=6):
        # Return to the TUI loop between RPCs: insert mode cannot start inside vim.wait().
        deadline = time.monotonic() + timeout
        while not self.lua('local a=vim.api; return ' + expr):
            if time.monotonic() >= deadline:
                raise AssertionError((expr, self.lua('return {vim.fn.mode(),vim.fn.getline(1,"$"),vim.fn.execute("messages")}')))
            threading.Event().wait(.01)


    def key(self, text):
        self.lua('vim.api.nvim_input(...)', text)
        self.lua('return vim.fn.mode()')


    def click(self, text):
        self.lua('''local a=vim.api
        local bar=a.nvim_eval_statusline(vim.wo.winbar,{use_winbar=true,maxwidth=vim.o.columns}).str
        local pos=assert(bar:find(...,1,true),bar)
        local col=vim.fn.strdisplaywidth(bar:sub(1,pos-1))
        local row=a.nvim_win_get_position(0)[1]
        a.nvim_input_mouse('left','press','',0,row,col)
        a.nvim_input_mouse('left','release','',0,row,col)''', text)


    def screen(self):
        return '\n'.join(self.lua('''vim.cmd('redraw!'); local rows={}
        for i=1,vim.o.lines do local row=''; for j=1,vim.o.columns do row=row..vim.fn.screenstring(i,j) end
          if row:find('%S') then table.insert(rows,(row:gsub('%s+$',''))) end end; return rows'''))


    def resize(self, rows, cols):
        termios.tcsetwinsize(self.master, (rows, cols))
        os.kill(self.editor.pid, signal.SIGWINCH)
        self.wait(f'vim.o.columns=={cols}')


    def screen_has(self, needle, visible=True):
        deadline = time.monotonic() + 6
        while True:
            text = self.screen()
            if (needle in text) == visible:
                return text
            if time.monotonic() >= deadline:
                raise AssertionError((needle, visible, text))
            threading.Event().wait(.01)


    def panel(self, needle):
        progress = re.fullmatch(r'Шаг (\d+) из (\d+)', needle)
        source = 'vim.wo.winbar' if progress else 'table.concat(vim.fn.getline(1,"$")," ")'
        if progress:
            needle = '/'.join(progress.groups())
        self.wait(f'string.find({source},' + json.dumps(needle, ensure_ascii=False) + ',1,true) ~= nil')


@contextmanager
def open_nvim(root, env):
    control = root / 'control'
    cmd = ['nvim', '-i', 'NONE', '-n', '--listen', str(root / 'nvim.sock'), 'route.py',
           '-c', "lua vim.fn.sockconnect('pipe',vim.env.TEST_CONTROL,{rpc=true})"]
    env = dict(env, TERM='xterm-256color', TEST_CONTROL=str(control))
    with listener(control) as server:
        master, slave = pty.openpty()
        try:
            try:
                termios.tcsetwinsize(master, (32, 100))
                editor = sp.Popen(cmd, cwd=root, stdin=slave, stdout=slave, stderr=slave, env=env)
            finally:
                os.close(slave)
            with editor:
                try:
                    nvim = Nvim(root, editor, master, server)
                    with nvim.rpc:
                        yield nvim
                finally:
                    stop(editor)
        finally:
            os.close(master)



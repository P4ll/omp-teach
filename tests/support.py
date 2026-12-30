"""Shared process and socket primitives for the integration tests."""
import json
import os
from pathlib import Path
import select
import socket
import subprocess as sp
import time

BASE = Path(__file__).resolve().parents[1]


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


def listener(path, timeout=10):
    s = socket.socket(socket.AF_UNIX)
    s.settimeout(timeout)
    s.bind(str(path))
    s.listen()
    return s


def tool(name, **arguments):
    return dict(name=name, arguments=arguments)

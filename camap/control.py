"""Coordinate CLI and Studio queue supervision without writing periodic heartbeats."""
from contextlib import contextmanager
import fcntl
from pathlib import Path
import re
import secrets

from .common import Refused


class Stop:
    def __init__(self,path,local):
        self.path=path
        self.local=local

    def is_set(self):
        return bool((self.local and self.local.is_set()) or self.path.exists())


@contextmanager
def supervise(root,local=None):
    token=secrets.token_hex(16)
    path=Path(root)/"runner.lock"
    stop=path.with_name("stop-"+token)
    with path.open("a+") as f:
        try:
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise Refused("Hàng đợi này đã chạy trong cửa sổ khác") from None
        f.truncate(0)
        f.write(token)
        f.flush()
        try:
            yield Stop(stop,local)
        finally:
            stop.unlink(missing_ok=True)
            f.truncate(0)


def active(root,halt=False):
    path=Path(root)/"runner.lock"
    try:
        f=path.open("r")
    except FileNotFoundError:
        return False
    with f:
        try:
            fcntl.flock(f,fcntl.LOCK_SH|fcntl.LOCK_NB)
            return False
        except BlockingIOError:
            token=f.read(33)
            if halt and re.fullmatch(r"[a-f0-9]{32}",token):
                path.with_name("stop-"+token).touch(mode=0o600)
            return True

"""同一数据目录的读写/恢复共用可重入的进程间锁；不增加运行依赖。"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import os
from pathlib import Path
import threading
import time


class StorageBusyError(RuntimeError):
    pass


class _DirectoryLock:
    def __init__(self, path: Path):
        self.path = path
        self.thread_lock = threading.RLock()
        self.depth = 0
        self.fd = None

    def acquire_file(self, timeout):
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            if os.fstat(fd).st_size == 0:
                os.write(fd, b'\0')
            deadline = time.monotonic() + timeout
            while True:
                try:
                    os.lseek(fd, 0, os.SEEK_SET)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    self.fd = fd
                    return
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if time.monotonic() >= deadline:
                        raise StorageBusyError('档案正在被另一个采集或工具实例使用，请稍后重试。') from exc
                    time.sleep(.025)
        except BaseException:
            os.close(fd)
            raise

    def release_file(self):
        try:
            os.lseek(self.fd, 0, os.SEEK_SET)
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(self.fd, msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fd, fcntl.LOCK_UN)
        finally:
            os.close(self.fd)
            self.fd = None


_registry = {}
_registry_guard = threading.Lock()


@contextmanager
def directory_lock(directory: Path, timeout: float = 5):
    # 锁文件必须长期保留；删除它会让等待者与新进入者锁住不同的文件。
    path = directory.resolve() / '.store.lock'
    key = os.path.normcase(str(path))
    with _registry_guard:
        lock = _registry.setdefault(key, _DirectoryLock(path))
    if not lock.thread_lock.acquire(timeout=timeout):
        raise StorageBusyError('档案正在被另一个任务使用，请稍后重试。')
    try:
        if lock.depth == 0:
            lock.acquire_file(timeout)
        lock.depth += 1
        try:
            yield
        finally:
            lock.depth -= 1
            if lock.depth == 0:
                lock.release_file()
    finally:
        lock.thread_lock.release()

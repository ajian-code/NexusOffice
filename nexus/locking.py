"""Resource locks shared by threads and local service processes."""

import fcntl
import hashlib
import threading
from contextlib import contextmanager
from pathlib import Path


class ResourceLocks:
    def __init__(self, directory: Path):
        self.directory = directory
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.guard = threading.Lock()
        self.entries = {}
        self.held = threading.local()

    @contextmanager
    def hold(self, resource: str, *, blocking: bool = True):
        held = getattr(self.held, "resources", None)
        if held is None:
            held = self.held.resources = set()
        if resource in held:
            yield True
            return
        with self.guard:
            lock, users = self.entries.get(resource, (threading.RLock(), 0))
            self.entries[resource] = (lock, users + 1)
        try:
            acquired = lock.acquire(blocking=blocking)
            if not acquired:
                yield False
                return
            try:
                name = hashlib.sha256(resource.encode()).hexdigest()
                with (self.directory / name).open("a+b") as stream:
                    try:
                        fcntl.flock(stream, fcntl.LOCK_EX | (0 if blocking else fcntl.LOCK_NB))
                    except BlockingIOError:
                        yield False
                        return
                    held.add(resource)
                    try:
                        yield True
                    finally:
                        held.remove(resource)
                        fcntl.flock(stream, fcntl.LOCK_UN)
            finally:
                lock.release()
        finally:
            with self.guard:
                lock, users = self.entries[resource]
                if users == 1:
                    del self.entries[resource]
                else:
                    self.entries[resource] = (lock, users - 1)

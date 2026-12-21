"""NFSv3 over TCP with libnfs.so.14 (Debian 13). No host mount or privileges."""

import ctypes as C
import errno
import os
import stat
from contextlib import contextmanager
from functools import cache
from urllib.parse import urlsplit

from fastapi import HTTPException


class Entry(C.Structure):
    # Prefix of struct nfsdirent in libnfs 5.
    _fields_ = [
        ("next", C.c_void_p),
        ("name", C.c_char_p),
        ("inode", C.c_uint64),
        ("type", C.c_uint32),
        ("mode", C.c_uint32),
        ("size", C.c_uint64),
    ]


@cache
def library():
    lib = C.CDLL("libnfs.so.14")
    ptr, text, num = C.c_void_p, C.c_char_p, C.c_int

    def bind(name, result, *args):
        fn = getattr(lib, "nfs_" + name)
        fn.restype = result
        fn.argtypes = args

    bind("init_context", ptr)
    bind("destroy_context", None, ptr)
    bind("set_timeout", None, ptr, num)
    bind("set_autoreconnect", None, ptr, num)
    bind("set_version", num, ptr, num)
    bind("mount", num, ptr, text, text)
    bind("access", num, ptr, text, num)
    bind("lstat64", num, ptr, text, ptr)
    bind("opendir", num, ptr, text, C.POINTER(ptr))
    bind("readdir", C.POINTER(Entry), ptr, ptr)
    bind("closedir", None, ptr, ptr)
    bind("open2", num, ptr, text, num, num, C.POINTER(ptr))
    bind("close", num, ptr, ptr)
    bind("read", num, ptr, ptr, C.c_uint64, ptr)
    bind("write", num, ptr, ptr, C.c_uint64, ptr)
    bind("fsync", num, ptr, ptr)
    bind("mkdir2", num, ptr, text, num)
    bind("rename", num, ptr, text, text)
    bind("unlink", num, ptr, text)
    return lib


def check(result):
    if result < 0:
        raise OSError(-result, os.strerror(-result))
    return result


class NFS:
    def __init__(self, config, path):
        self.host = urlsplit(config["server"]).hostname.encode()
        self.export = ("/" + config["folder"]).encode()
        self.path = "/" + path
        self.lib = library()
        self.ctx = self.lib.nfs_init_context()
        if not self.ctx:
            raise OSError(errno.ENOMEM, "NFS")
        self.mode = 0o600

    def check(self):
        self.lib.nfs_set_timeout(self.ctx, 5000)
        self.lib.nfs_set_autoreconnect(self.ctx, 0)
        check(self.lib.nfs_set_version(self.ctx, 3))
        check(self.lib.nfs_mount(self.ctx, self.host, self.export))
        current = ""
        for part in self.path.split("/"):
            if not part:
                continue
            current += "/" + part
            info = (C.c_uint64 * 17)()  # struct nfs_stat_64, mode is the third member.
            check(self.lib.nfs_lstat64(self.ctx, current.encode(), info))
            if not (stat.S_ISDIR(info[2]) or stat.S_ISREG(info[2])):
                raise HTTPException(403, "NAS_PATH")
            self.mode = info[2] & 0o777

    def close(self):
        self.lib.nfs_destroy_context(self.ctx)

    base = ""
    sep = "/"

    def mkdir(self, path):
        check(self.lib.nfs_mkdir2(self.ctx, path.encode(), 0o700))

    def revision(self):
        info = (C.c_uint64 * 17)()
        check(self.lib.nfs_lstat64(self.ctx, self.path.encode(), info))
        return (info[1], info[7], *info[11:13], *info[14:16])

    def inspect(self, path):
        info = (C.c_uint64 * 17)()
        check(self.lib.nfs_lstat64(self.ctx, path.encode(), info))
        if not (stat.S_ISDIR(info[2]) or stat.S_ISREG(info[2])):
            raise HTTPException(403, "NAS_PATH")
        return stat.S_ISDIR(info[2]), info[11]

    def entries(self, path=None):
        directory = C.c_void_p()
        check(self.lib.nfs_opendir(self.ctx, (path or self.path).encode(), C.byref(directory)))
        try:
            while item := self.lib.nfs_readdir(self.ctx, directory):
                entry = item.contents
                if entry.type in (1, 2):
                    yield entry.name.decode(), entry.type == 2, entry.size
        finally:
            self.lib.nfs_closedir(self.ctx, directory)

    @contextmanager
    def opened(self, path, flags):
        handle = C.c_void_p()
        check(self.lib.nfs_open2(self.ctx, path.encode(), flags, self.mode, C.byref(handle)))
        try:
            yield handle
        finally:
            check(self.lib.nfs_close(self.ctx, handle))

    def read(self, limit, path=None):
        data = bytearray()
        buf = C.create_string_buffer(min(limit + 1, 1024 * 1024))
        with self.opened(path or self.path, os.O_RDONLY) as handle:
            while len(data) <= limit:
                count = min(len(buf), limit + 1 - len(data))
                n = check(self.lib.nfs_read(self.ctx, handle, count, buf))
                if not n:
                    break
                data.extend(buf[:n])
        return bytes(data)

    def writable(self):
        if not self.mode & 0o222:
            return False
        parent = os.path.dirname(self.path)
        return all(
            self.lib.nfs_access(self.ctx, p.encode(), os.W_OK) == 0 for p in (self.path, parent)
        )

    def put(self, tmp, payload):
        with self.opened(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL) as handle:
            offset = 0
            while offset < len(payload):
                part = payload[offset : offset + 1024 * 1024]
                n = check(self.lib.nfs_write(self.ctx, handle, len(part), part))
                if not n:
                    raise OSError(errno.EIO, "Short NFS write")
                offset += n
            check(self.lib.nfs_fsync(self.ctx, handle))

    def commit(self, tmp, target=None, *, revision=None):
        if revision is not None and self.revision() != revision:
            raise HTTPException(409, "NAS_CONFLICT")
        check(self.lib.nfs_rename(self.ctx, tmp.encode(), (target or self.path).encode()))

    def remove(self, tmp):
        check(self.lib.nfs_unlink(self.ctx, tmp.encode()))

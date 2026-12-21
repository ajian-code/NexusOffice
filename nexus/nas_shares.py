"""Use a short-lived SMB or NFS connection per operation, never a local mount."""

import errno
import hashlib
import re
import socket
import subprocess
from contextlib import contextmanager, suppress
from urllib.parse import urlsplit

import smbclient
from fastapi import HTTPException
from smbclient._io import SMBFileTransaction, set_info
from smbprotocol.exceptions import SMBAuthenticationError, SMBException
from smbprotocol.file_info import FileRenameInformation
from smbprotocol.header import NtStatus
from smbprotocol.open import FilePipePrinterAccessMask

from nexus import nas_temp, storage_temp
from nexus.office import nas_entry, recovery_digest

smbclient.ClientConfig(skip_dfs=True)


def location(protocol, address, folder, *, discover=False):
    host = address.strip().removeprefix(protocol + "://").rstrip("/")
    if not re.fullmatch(r"[a-zA-Z0-9_.-]+(?::[0-9]{1,5})?", host):
        raise HTTPException(422, "NAS_ADDRESS")
    name, _, port = host.lower().partition(":")
    if not name.strip(".") or name.startswith("-"):
        raise HTTPException(422, "NAS_ADDRESS")
    if protocol == "smb":
        port = int(port or 445)
        if not 1 <= port <= 65535:
            raise HTTPException(422, "NAS_ADDRESS")
        host = f"{name}:{port}"
        folder = folder.replace("\\", "/")
    elif port:
        raise HTTPException(422, "NAS_ADDRESS")
    folder = folder.strip("/")
    if not folder and not (discover and protocol == "smb"):
        raise HTTPException(422, "NAS_SHARE")
    return f"{protocol}://{host.lower()}", folder


def share_names(config):
    server = urlsplit(config["server"])
    if "%" in config["username"] or any(c in config["password"] for c in "\r\n\x00"):
        raise HTTPException(422, "NAS_LOGIN")
    # Samba reads the password from stdin. Keep it out of argv, logs and files.
    try:
        result = subprocess.run(
            [
                "smbclient",
                "-g",
                "-L",
                server.hostname,
                "-p",
                str(server.port),
                "--user=" + config["username"],
                "--option=client min protocol=SMB2",
                "--option=client signing=mandatory",
                "-t",
                "5",
            ],
            env={"PASSWD_FD": "0", "LC_ALL": "C.UTF-8"},
            input=(config["password"] + "\n").encode(),
            capture_output=True,
            timeout=9,
        )
    except FileNotFoundError:
        raise HTTPException(503, "NAS_UPGRADE") from None
    except subprocess.TimeoutExpired:
        raise HTTPException(504, "NAS_TIMEOUT") from None
    output = result.stdout.decode(errors="replace")
    if result.returncode or re.search(r"^(?!Disk\|).*NT_STATUS_", output, re.MULTILINE):
        error = output + result.stderr.decode(errors="replace")
        if "NT_STATUS_UNSUCCESSFUL" in error:
            # Samba uses the same status for an unknown host and other connection errors.
            socket.getaddrinfo(server.hostname, server.port, type=socket.SOCK_STREAM)
        for reason, code in (
            ("LOGON_FAILURE", "NAS_LOGIN"),
            ("WRONG_PASSWORD", "NAS_LOGIN"),
            ("ACCESS_DENIED", "NAS_DENIED"),
            ("ACCOUNT_", "NAS_LOGIN"),
            ("CONNECTION_REFUSED", "NAS_REFUSED"),
            ("IO_TIMEOUT", "NAS_TIMEOUT"),
            ("NOT_FOUND", "NAS_DNS"),
            ("UNREACHABLE", "NAS_UNREACHABLE"),
        ):
            if "NT_STATUS_" + reason in error:
                raise HTTPException(403 if code in ("NAS_LOGIN", "NAS_DENIED") else 502, code)
        raise HTTPException(502, "NAS_ENUMERATION")
    return [line.split("|", 2)[1] for line in output.splitlines() if line.startswith("Disk|")]


def folders(config):
    with access(config, "") as share:
        if config["folder"]:
            names = (name for name, directory, _ in share.entries() if directory)
        else:
            names = share_names(config)
        allowed = []
        for name in names:
            if (
                not name
                or storage_temp.reserved(config, name)
                or name.startswith((".", "~$", "@eaDir", "#recycle"))
                or (not config["folder"] and name.endswith("$"))
                or re.search(r'[\x00-\x1f\\/:*?"<>|]|[. ]$', name)
            ):
                continue
            path = share.path.rstrip("\\") + "\\" + name
            try:
                with smbclient.open_file(
                    path, "rb", buffering=0, file_type="dir", share_access="rwd", **share.options
                ):
                    allowed.append(name)
            except (OSError, SMBException) as exc:
                status = getattr(exc, "ntstatus", getattr(exc, "status", None))
                if status not in (
                    NtStatus.STATUS_ACCESS_DENIED,
                    NtStatus.STATUS_BAD_NETWORK_NAME,
                    NtStatus.STATUS_OBJECT_NAME_NOT_FOUND,
                ) and not isinstance(exc, (PermissionError, FileNotFoundError)):
                    raise
        return sorted(allowed, key=str.casefold)


class SMB:
    def __init__(self, config, path):
        server = urlsplit(config["server"])
        self.options = dict(
            username=config["username"],
            password=config["password"],
            port=server.port,
            connection_timeout=6,
            connection_cache={},
            auth_protocol="ntlm",
        )
        parts = "/".join(filter(None, (config["folder"], path))).split("/")
        if any(re.search(r'[:*?"<>|]|[. ]$', p) for p in parts):
            raise HTTPException(422, "NAS_PATH")
        self.path = "\\\\" + server.hostname + "\\" + "\\".join(parts)
        self.base = "\\\\" + server.hostname + "\\" + config["folder"].replace("/", "\\")
        self.root = "\\\\" + server.hostname + "\\" + parts[0]

    def check(self):
        current = self.root
        for part in self.path[len(current) :].split("\\"):
            if not part:
                continue
            current += "\\" + part
            if smbclient.lstat(current, **self.options).st_file_attributes & 0x400:
                raise HTTPException(403, "NAS_PATH")

    def close(self):
        smbclient.reset_connection_cache(False, self.options["connection_cache"])

    sep = "\\"

    def mkdir(self, path):
        smbclient.mkdir(path, **self.options)

    def inspect(self, path):
        try:
            info = smbclient.lstat(path, **self.options)
        except OSError as exc:
            if exc.errno == errno.ENOENT:
                raise FileNotFoundError(path) from exc
            raise
        if info.st_file_attributes & 0x400:
            raise HTTPException(403, "NAS_PATH")
        return bool(info.st_file_attributes & 0x10), info.st_mtime

    def entries(self, path=None):
        for item in smbclient.scandir(path or self.path, **self.options):
            info = item.smb_info
            if not info.file_attributes & 0x400:
                yield item.name, bool(info.file_attributes & 0x10), info.end_of_file

    def read(self, limit, path=None):
        with smbclient.open_file(path or self.path, "rb", share_access="r", **self.options) as src:
            return src.read(limit + 1)

    def revision(self):
        info = smbclient.lstat(self.path, **self.options)
        return info.st_ino, info.st_size, info.st_mtime_ns, info.st_chgtime_ns

    def writable(self):
        try:
            with smbclient.open_file(
                self.path, "rb+", buffering=0, share_access="rwd", **self.options
            ):
                return True
        except (OSError, SMBException) as exc:
            if (
                isinstance(exc, PermissionError)
                or getattr(exc, "ntstatus", None) == NtStatus.STATUS_ACCESS_DENIED
            ):
                return False
            raise

    def put(self, tmp, payload):
        with smbclient.open_file(tmp, "xb", **self.options) as dest:
            dest.write(payload)
            dest.flush()
            dest.raw.flush()

    def commit(self, tmp, target=None, *, revision=None, overwrite=True):
        # smbclient.replace asks for EXECUTE on the destination, which ordinary
        # documents need not grant. Rename the staged file within the same tree.
        info = FileRenameInformation()
        info["replace_if_exists"] = overwrite
        info["file_name"] = (target or self.path)[len(self.root) + 1 :]
        with smbclient.open_file(
            tmp, "rb", buffering=0, desired_access=FilePipePrinterAccessMask.DELETE, **self.options
        ) as src:
            if revision is not None and self.revision() != revision:
                raise HTTPException(409, "NAS_CONFLICT")
            with SMBFileTransaction(src) as tx:
                set_info(tx, info)

    def remove(self, tmp):
        smbclient.remove(tmp, **self.options)


@contextmanager
def access(config, path):
    if storage_temp.reserved(config, path):
        raise HTTPException(403, "NAS_PATH")
    try:
        if config["protocol"] == "smb":
            share = SMB(config, path)
        else:
            from nexus.nas_nfs import NFS

            share = NFS(config, path)
        try:
            share.check()
            yield share
        finally:
            share.close()
    except SMBAuthenticationError:
        raise HTTPException(403, "NAS_LOGIN") from None
    except (OSError, SMBException, ValueError) as exc:
        if isinstance(exc, ValueError):
            if not isinstance(exc.__cause__, OSError):
                raise
            exc = exc.__cause__
        if isinstance(exc, socket.gaierror):
            raise HTTPException(502, "NAS_DNS") from None
        if isinstance(exc, ConnectionRefusedError):
            raise HTTPException(502, "NAS_REFUSED") from None
        if isinstance(exc, TimeoutError):
            raise HTTPException(504, "NAS_TIMEOUT") from None
        status = getattr(exc, "ntstatus", getattr(exc, "status", None))
        if status == NtStatus.STATUS_OBJECT_NAME_COLLISION or isinstance(exc, FileExistsError):
            raise HTTPException(409, "NAS_EXISTS") from None
        if status == NtStatus.STATUS_BAD_NETWORK_NAME:
            raise HTTPException(404, "NAS_MISSING") from None
        if status == NtStatus.STATUS_LOGON_FAILURE:
            raise HTTPException(403, "NAS_LOGIN") from None
        if status == NtStatus.STATUS_ACCESS_DENIED:
            raise HTTPException(403, "NAS_DENIED") from None
        code = getattr(exc, "errno", None)
        if code in (errno.EACCES, errno.EROFS):
            raise HTTPException(403, "NAS_DENIED") from None
        if code in (errno.ENOENT, errno.ENOTDIR):
            raise HTTPException(404, "NAS_MISSING") from None
        if code in (errno.EBUSY, errno.EPERM):
            raise HTTPException(409, "NAS_CONFLICT") from None
        raise HTTPException(502, "NAS_UNAVAILABLE") from None


def setup_temp(config, probe=False):
    with access(config, "") as share:
        nas_temp.prepare(share, config, probe)


def clean_temp(config):
    with access(config, "") as share:
        nas_temp.collect(share, config)


def listing(config, path):
    items = []
    with access(config, path) as share:
        for name, folder, size in share.entries():
            if (not path and storage_temp.reserved(config, name)) or name.startswith(
                (".", "~$", "@eaDir", "#recycle")
            ):
                continue
            items.append(nas_entry(name, folder, size))
    return sorted(items, key=lambda item: (not item["folder"], item["name"].casefold()))


def fetch(config, path, limit):
    with access(config, path) as share:
        data = share.read(limit)
        if len(data) > limit:
            raise HTTPException(413, "FILE_TOO_LARGE")
        return data, share.writable()


def save(config, path, expected, payload, limit):
    # The caller holds the per-document lock. Never truncate a live document.
    updated = hashlib.sha256(payload).hexdigest()
    with access(config, path) as share:
        separator = "\\" if config["protocol"] == "smb" else "/"
        folder = share.path.rpartition(separator)[0]
        backup = None
        if config.get("tempFolder"):
            folder, backup = nas_temp.paths(
                share, config, path, config.get("recoveryDigest") or recovery_digest(payload)
            )
        tmp = folder + separator + storage_temp.temporary()
        verified = False
        try:
            if updated != expected:
                if not share.writable():
                    raise HTTPException(403, "NAS_DENIED")
                share.put(tmp, payload)
                if share.read(limit, tmp) != payload:
                    raise HTTPException(502, "NAS_VERIFY_FAILED")
                verified = True
            revision = share.revision()
            current = hashlib.sha256(share.read(limit)).hexdigest()
            if current != updated:
                if current != expected:
                    raise HTTPException(409, "NAS_CONFLICT")
                share.commit(tmp, revision=revision)
                tmp = None
                if share.read(limit) != payload:
                    raise HTTPException(409, "NAS_CONFLICT")
            if backup and config.get("retry"):
                with suppress(OSError, SMBException):
                    share.remove(backup)
        except (OSError, SMBException, HTTPException):
            if backup and verified and tmp:
                with suppress(OSError, SMBException):
                    share.commit(tmp, backup)
                    tmp = None
            raise
        finally:
            if tmp and updated != expected:
                with suppress(OSError, SMBException):
                    share.remove(tmp)
    return updated

"""NAS identities are bound to one browser session, never to a shared document."""

import hashlib
import json
import time
from contextlib import closing

from defusedxml import ElementTree
from defusedxml.common import DefusedXmlException
from fastapi import HTTPException

from nexus import limits, nas
from nexus.office import nas_entry


def account(runtime, key, db=None):
    if db is None:
        with closing(runtime.database()) as connection:
            return account(runtime, key, connection)
    row = db.execute(
        "SELECT tenant, expires, nas_credentials FROM workspaces "
        "WHERE token_hash=? AND expires>? AND nas_credentials IS NOT NULL",
        (key, time.time()),
    ).fetchone()
    if not row:
        raise HTTPException(401, "AUTH_REQUIRED")
    config = json.loads(runtime.storage.profiles.decrypt(row["nas_credentials"]))
    return {**config, "expires": row["expires"], "tenant": row["tenant"]}


def credentials(root, username, password):
    if not root:
        raise HTTPException(409, "NAS_SETUP")
    protocol = root.get("protocol", "webdav")
    if protocol not in {"smb", "webdav"}:
        raise HTTPException(403, "NAS_AUTH_UNSUPPORTED")
    if not username.strip() or not password or (protocol == "smb" and "%" in username):
        raise HTTPException(422, "NAS_LOGIN")
    return {
        "protocol": protocol,
        "server": root["server"],
        "folder": root["folder"],
        "username": username.strip(),
        "password": password,
        "scope": nas.identity(root),
        "tempFolder": root.get("tempFolder", ""),
        "tempOwner": root.get("tempOwner", ""),
        "previousTemp": root.get("previousTemp", []),
    }


def server_root(config):
    if not config["folder"]:
        return config
    root = {**config, "folder": "", "tempFolder": "", "tempOwner": "", "previousTemp": []}
    root["scope"] = nas.identity({**root, "username": ""})
    return root


def location(config, path):
    # Keep the existing document IDs and temporary folder inside the admin's
    # directory. Other shares use the signed-in user's server root.
    root = server_root(config)
    validate_path(root, path)
    folder = config["folder"]
    if folder:
        parts = path.split("/")
        count = folder.count("/") + 1
        prefix = "/".join(parts[:count])
        if config["protocol"] == "smb":
            prefix, folder = prefix.casefold(), folder.casefold()
        if prefix == folder:
            return config, "/".join(parts[count:])
    return root, path


def address_only(body):
    if body.protocol == "smb":
        server, _ = nas.shares().location("smb", body.server, "", discover=True)
    elif body.protocol == "webdav":
        server = nas.endpoint(body.server)
    else:
        raise HTTPException(422, "NAS_AUTH_UNSUPPORTED")
    return dict(
        server=server,
        protocol=body.protocol,
        username="",
        password="",
        folder="",
        tempFolder="",
        personalOnly=True,
    )


def validate_path(config, path):
    nas.clean(path)
    if any(part.startswith((".", "~$", "@eaDir", "#recycle")) for part in path.split("/")):
        raise HTTPException(403, "NAS_PATH")
    if config["protocol"] == "smb" and not config["folder"] and path:
        first = path.split("/")[0]
        if first.endswith("$") or first.startswith((".", "@", "#")):
            raise HTTPException(403, "NAS_PATH")


def browse(config, path):
    validate_path(config, path)
    if config["protocol"] == "smb" and not config["folder"] and not path:
        return [dict(name=name, folder=True, size=None) for name in nas.shares().folders(config)]
    if config["protocol"] == "smb":
        return visible_entries(config, path)
    return nas.listing(config, path)


def visible_entries(config, path):
    # Some SMB servers list names without checking each child ACL.
    import smbclient
    from smbprotocol.exceptions import SMBException

    from nexus import storage_temp

    result = []
    with nas.shares().access(config, path) as share:
        for item in smbclient.scandir(share.path, **share.options):
            name, info = item.name, item.smb_info
            if info.file_attributes & 0x400:
                continue
            folder = bool(info.file_attributes & 0x10)
            if (not path and storage_temp.reserved(config, name)) or name.startswith(
                (".", "~$", "@eaDir", "#recycle")
            ):
                continue
            try:
                with smbclient.open_file(
                    share.path.rstrip("\\") + "\\" + name,
                    "rb",
                    buffering=0,
                    file_type="dir" if folder else "file",
                    share_access="rwd",
                    **share.options,
                ):
                    result.append(
                        nas_entry(name, folder, info.end_of_file, info.last_write_time.isoformat())
                    )
            except (PermissionError, FileNotFoundError, SMBException):
                continue
    return sorted(result, key=lambda item: (not item["folder"], item["name"].casefold()))


def dav_writable(config, path):
    try:
        data, _ = nas.request(
            config,
            "PROPFIND",
            path,
            128 * 1024,
            headers={"Depth": "0", "Content-Type": "application/xml"},
            content=b'<propfind xmlns="DAV:"><prop><current-user-privilege-set/></prop></propfind>',
        )
        tree = ElementTree.fromstring(data, forbid_dtd=True)
        for prop in tree.findall(".//{DAV:}propstat"):
            if " 200 " not in prop.findtext("{DAV:}status", "") + " ":
                continue
            for node in prop.findall(
                "{DAV:}prop/{DAV:}current-user-privilege-set/{DAV:}privilege/*"
            ):
                if node.tag in ("{DAV:}write", "{DAV:}write-content", "{DAV:}all"):
                    return True
    except (HTTPException, ElementTree.ParseError, DefusedXmlException):
        return False
    return False


def scope(config, path):
    # Synology's virtual home is a different tree for each signed-in principal.
    root = (config["folder"] or path).split("/")[0].casefold()
    if root == "home":
        return nas.identity(config)
    return config["scope"] if "scope" in config else nas.identity(config)


def file_config(runtime, row, db=None, *, session=None):
    if session is None and "nas_session" in row.keys():
        session = row["nas_session"]
    if not session:
        return nas.file_config(runtime, row, db)
    config = account(runtime, session, db)
    link = json.loads(runtime.storage.profiles.decrypt(row["external_config"]))
    if scope(config, link["path"]) != link["share"]:
        config = server_root(config)
    if scope(config, link["path"]) != link["share"] or config["tenant"] != row["tenant"]:
        raise HTTPException(409, "NAS_CHANGED")
    return {**config, "path": link["path"], "retry": bool(row["save_error"])}


def recovery_id(row):
    file_id = row["file_id"] if "file_id" in row.keys() else row["id"]
    if "nas_session" not in row.keys() or not row["nas_session"]:
        return file_id
    return hashlib.sha256(f"nas:{file_id}:{row['user_id']}".encode()).hexdigest()[:32]


def clear_sessions(db):
    db.execute(
        "DELETE FROM share_links WHERE audience='nas' OR file_id IN "
        "(SELECT id FROM files WHERE kind='nas')"
    )
    db.execute("UPDATE grants SET revoked=1,browser_hash=NULL WHERE nas_session IS NOT NULL")
    db.execute("DELETE FROM workspaces WHERE nas_credentials IS NOT NULL")


def check_writers(runtime, row):
    # Docs uploads one merged file using one participant's token. Another
    # participant must not be able to write for someone whose ACL was revoked.
    now = time.time()
    with closing(runtime.database()) as db:
        writers = db.execute(
            "SELECT DISTINCT g.nas_session FROM grants g JOIN sessions s ON s.grant_id=g.id "
            "WHERE g.file_id=? AND g.nas_session IS NOT NULL AND g.mode='edit' AND g.revoked=0 "
            "AND g.expires>? AND s.expires>? AND s.last_seen>?",
            (row["id"], now, now, now - limits.SESSION_IDLE_SECONDS),
        ).fetchall()
        peers = [
            file_config(runtime, row, db, session=writer[0])
            for writer in writers
            if writer[0] != row["nas_session"]
        ]
    for config in peers:
        if config["protocol"] == "smb":
            with nas.shares().access(config, config["path"]) as share:
                allowed = share.writable()
        else:
            allowed = dav_writable(config, config["path"])
        if not allowed:
            raise HTTPException(403, "NAS_DENIED")

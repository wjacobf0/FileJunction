"""Parse things people paste: sftp://user@host:2222/path, smb://host/share, \\\\host\\share, user@host ..."""
from __future__ import annotations

import re
from urllib.parse import unquote, urlparse

from .models import Auth, Connection, Protocol

SCHEMES = {"sftp": Protocol.SFTP, "ssh": Protocol.SSH, "smb": Protocol.SMB, "cifs": Protocol.SMB,
           "ftp": Protocol.FTP, "ftps": Protocol.FTPS, "http": Protocol.WEBDAV, "https": Protocol.WEBDAV,
           "dav": Protocol.WEBDAV, "davs": Protocol.WEBDAV, "webdav": Protocol.WEBDAV, "s3": Protocol.S3,
           "rdp": Protocol.RDP, "vnc": Protocol.VNC}


def parse_target(text: str) -> Connection | None:
    text = text.strip()
    if not text:
        return None
    m = re.match(r"^\\\\([^\\]+)(?:\\([^\\]+))?(?:\\(.*))?$", text)           # \\host\share\dir
    if m:
        host, share, rest = m.groups()
        return Connection(name=host, protocol="smb", host=host, share=share or "",
                          path="/" + (rest or "").replace("\\", "/"), auth=Auth.PASSWORD.value)
    if "://" not in text:
        if re.match(r"^[\w.\-]+@[\w.\-]+(:\d+)?$", text) or re.match(r"^[\w.\-]+\.[a-z]{2,}$", text, re.I):
            text = "sftp://" + text                                             # bare user@host => SFTP
        else:
            return None
    u = urlparse(text)
    proto = SCHEMES.get(u.scheme.lower())
    if proto is None or not u.hostname and proto != Protocol.S3:
        return None
    c = Connection(protocol=proto.value, host=u.hostname or "", port=u.port or 0,
                   username=unquote(u.username or ""), name=u.hostname or u.netloc)
    path = unquote(u.path) or "/"
    if proto == Protocol.SMB:
        parts = [p for p in path.split("/") if p]
        c.share = parts[0] if parts else ""
        c.path = "/" + "/".join(parts[1:])
        c.auth = Auth.PASSWORD.value if c.username else Auth.NONE.value
    elif proto == Protocol.WEBDAV:
        c.options = {"tls": u.scheme.lower() in ("https", "davs", "webdav"), "base_path": path}
        c.port = u.port or 0
    elif proto == Protocol.S3:
        c.share = (u.netloc or "").split("@")[-1]
        c.path = path
    elif proto in (Protocol.SFTP, Protocol.SSH):
        c.path = path
        c.auth = Auth.KEY.value
    else:
        c.path = path
        c.auth = Auth.PASSWORD.value if c.username else Auth.NONE.value
    return c

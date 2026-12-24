from __future__ import annotations

from ..models import Connection, Protocol
from .base import BackendError, FileBackend
from .local import LocalBackend


def open_backend(conn: Connection, secrets: dict) -> FileBackend:
    """Create (but don't connect) the right backend for a saved connection."""
    p = conn.proto
    if p == Protocol.SFTP:
        from .sftp import SFTPBackend as B
    elif p == Protocol.SMB:
        from .smb import SMBBackend as B
    elif p in (Protocol.FTP, Protocol.FTPS):
        from .ftp import FTPBackend as B
    elif p == Protocol.WEBDAV:
        from .webdav import WebDAVBackend as B
    elif p == Protocol.S3:
        from .s3 import S3Backend as B
    else:
        raise BackendError(f"{p.label} sessions open in an external viewer, not the file browser.")
    return B(conn, secrets)


__all__ = ["open_backend", "LocalBackend", "FileBackend", "BackendError"]

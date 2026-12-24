from __future__ import annotations

import posixpath
import stat as stmod
import uuid
from typing import Callable, Iterable

from ..models import Entry

Progress = Callable[[int, int], None]     # (bytes_done, bytes_total); may raise TransferCancelled


class TransferCancelled(Exception):
    pass


class UnknownHostKey(Exception):
    """Raised by SFTP when the server key isn't trusted yet. The UI asks the user, then retries."""
    def __init__(self, host: str, key_type: str, fingerprint: str):
        super().__init__(f"Unknown host key for {host}: {key_type} {fingerprint}")
        self.host, self.key_type, self.fingerprint = host, key_type, fingerprint


class HostKeyChanged(Exception):
    def __init__(self, host: str, fingerprint: str):
        super().__init__(f"HOST KEY FOR {host} HAS CHANGED ({fingerprint}). Possible man-in-the-middle attack.")
        self.host, self.fingerprint = host, fingerprint


class BackendError(Exception):
    """User-presentable error."""


class FileBackend:
    """Uniform remote filesystem. All remote paths use '/' and are absolute ('/' = root)."""
    is_local = False

    def connect(self) -> None: ...
    def close(self) -> None: ...
    def home(self) -> str: return "/"
    def listdir(self, path: str) -> list[Entry]: raise NotImplementedError
    def mkdir(self, path: str) -> None: raise NotImplementedError
    def remove_file(self, path: str) -> None: raise NotImplementedError
    def remove_dir(self, path: str) -> None: raise NotImplementedError
    def rename(self, src: str, dst: str) -> None: raise NotImplementedError
    def download(self, remote: str, local: str, progress: Progress | None = None) -> None: raise NotImplementedError
    def upload(self, local: str, remote: str, progress: Progress | None = None) -> None: raise NotImplementedError

    # permissions -------------------------------------------------------------
    def properties(self, path: str, is_dir: bool) -> list[tuple[str, str]]:
        """Extra backend-specific details for the Properties dialog."""
        return []

    def probe_access(self, path: str, is_dir: bool) -> tuple[bool | None, bool | None]:
        """Ask the server what the signed-in user can really do: (can_read, can_write).
        Files are tested by opening them without changing them. Folders are tested for writing by
        creating and deleting a temporary file."""
        return None, None

    @staticmethod
    def temp_name() -> str:
        return f".filejunction-probe-{uuid.uuid4().hex[:8]}"

    # helpers
    @staticmethod
    def join(a: str, b: str) -> str:
        return posixpath.normpath(posixpath.join(a or "/", b))

    @staticmethod
    def parent(p: str) -> str:
        return posixpath.dirname(p.rstrip("/")) or "/"

    def remove_tree(self, path: str) -> None:
        for e in self.listdir(path):
            full = self.join(path, e.name)
            if e.is_dir:
                self.remove_tree(full)
            else:
                self.remove_file(full)
        self.remove_dir(path)

    def __enter__(self): self.connect(); return self
    def __exit__(self, *a): self.close()


def chunked_copy(src, dst, total: int, progress: Progress | None, bufsize: int = 256 * 1024) -> None:
    done = 0
    while True:
        buf = src.read(bufsize)
        if not buf:
            break
        dst.write(buf)
        done += len(buf)
        if progress:
            progress(done, total)
    if progress and total == 0:
        progress(0, 0)


def sort_entries(entries: Iterable[Entry]) -> list[Entry]:
    return sorted(entries, key=lambda e: (not e.is_dir, e.name.lower()))


def unix_access(mode: int, uid: int | None, gid: int | None, my_uid: int | None, my_gids: set[int] | None,
                is_dir: bool) -> tuple[bool | None, bool | None]:
    """Effective (read, write) from Unix permission bits for a known user. Ignores POSIX ACLs.
    Folders: 'write' means you can add/remove items, which also needs the execute bit."""
    if my_uid is None or uid is None:
        return None, None
    if my_uid == 0:
        return True, True
    if uid == my_uid:
        shift = 6
    elif gid is not None and my_gids and gid in my_gids:
        shift = 3
    else:
        shift = 0
    bits = (mode >> shift) & 7
    r, w, x = bool(bits & 4), bool(bits & 2), bool(bits & 1)
    return (r, (w and x) if is_dir else w)


def filemode(mode: int) -> str:
    return stmod.filemode(mode)

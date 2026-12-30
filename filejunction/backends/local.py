from __future__ import annotations

import functools
import os
import shutil
import stat

try:                                  # POSIX-only; absent on Windows
    import grp
    import pwd
except ImportError:                   # pragma: no cover - exercised only on Windows
    grp = pwd = None

from ..models import Entry
from .base import FileBackend, chunked_copy, sort_entries


@functools.lru_cache(maxsize=256)
def _user(uid):
    if pwd is None:                   # Windows: no user database, uid is always 0
        return ""
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


@functools.lru_cache(maxsize=256)
def _group(gid):
    if grp is None:
        return ""
    try:
        return grp.getgrgid(gid).gr_name
    except KeyError:
        return str(gid)


class LocalBackend(FileBackend):
    is_local = True

    def home(self) -> str:
        return os.path.expanduser("~")

    def listdir(self, path):
        out = []
        with os.scandir(path) as it:
            for de in it:
                try:
                    st = de.stat()
                    d = de.is_dir()
                    r = os.access(de.path, os.R_OK)
                    w = os.access(de.path, os.W_OK | (os.X_OK if d else 0))
                    out.append(Entry(de.name, d, 0 if d else st.st_size, st.st_mtime, stat.filemode(st.st_mode),
                                     _user(st.st_uid), _group(st.st_gid), r, w))
                except OSError:
                    out.append(Entry(de.name, False))
        return sort_entries(out)

    def mkdir(self, path): os.mkdir(path)
    def remove_file(self, path): os.remove(path)
    def remove_dir(self, path): os.rmdir(path)
    def rename(self, src, dst): os.rename(src, dst)
    def remove_tree(self, path): shutil.rmtree(path)

    def download(self, remote, local, progress=None):
        with open(remote, "rb") as s, open(local, "wb") as d:
            chunked_copy(s, d, os.path.getsize(remote), progress)

    def upload(self, local, remote, progress=None):
        self.download(local, remote, progress)

    def properties(self, path, is_dir):
        st = os.stat(path)
        return [("Octal mode", f"{stat.S_IMODE(st.st_mode):04o}")]

    def probe_access(self, path, is_dir):
        return os.access(path, os.R_OK), os.access(path, os.W_OK | (os.X_OK if is_dir else 0))

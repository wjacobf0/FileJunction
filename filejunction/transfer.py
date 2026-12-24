"""Copy files/folders between any two backends (local<->remote or remote<->remote)."""
from __future__ import annotations

import os
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable

from .backends.base import FileBackend, TransferCancelled


@dataclass
class Plan:
    dirs: list[str] = field(default_factory=list)                    # destination dirs to create, parents first
    files: list[tuple[str, str, int]] = field(default_factory=list)  # (src, dst, size)

    @property
    def total(self) -> int:
        return sum(s for _, _, s in self.files)


def build_plan(src: FileBackend, src_dir: str, names: list[tuple[str, bool, int]],
               dst: FileBackend, dst_dir: str, cancel: threading.Event | None = None) -> Plan:
    plan = Plan()

    def walk(spath: str, dpath: str):
        if cancel and cancel.is_set():
            raise TransferCancelled()
        plan.dirs.append(dpath)
        for e in src.listdir(spath):
            s, d = src.join(spath, e.name), dst.join(dpath, e.name)
            if e.is_dir:
                walk(s, d)
            else:
                plan.files.append((s, d, e.size))

    for name, is_dir, size in names:
        s, d = src.join(src_dir, name), dst.join(dst_dir, name)
        if is_dir:
            walk(s, d)
        else:
            plan.files.append((s, d, size))
    return plan


def execute_plan(plan: Plan, src: FileBackend, dst: FileBackend,
                 on_progress: Callable[[int, int, str], None], cancel: threading.Event) -> None:
    total, base = plan.total, 0

    for d in plan.dirs:
        try:
            dst.mkdir(d)
        except Exception:
            pass          # already exists (or will fail loudly when a file is written into it)

    for s, d, size in plan.files:
        name = os.path.basename(s)

        def prog(done, _total, base=base, name=name):
            if cancel.is_set():
                raise TransferCancelled()
            on_progress(base + done, total, name)

        if src.is_local:
            dst.upload(s, d, prog)
        elif dst.is_local:
            src.download(s, d, prog)
        else:
            fd, tmp = tempfile.mkstemp(prefix="filejunction-")
            os.close(fd)
            try:
                src.download(s, tmp, lambda done, t, base=base, name=name: prog(done // 2, t))
                dst.upload(tmp, d, lambda done, t, base=base, name=name: prog(size // 2 + done // 2, t))
            finally:
                os.unlink(tmp)
        base += size
    on_progress(total, total, "")

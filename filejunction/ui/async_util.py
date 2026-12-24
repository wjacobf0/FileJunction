"""Run blocking network calls off the GUI thread and deliver results back on it."""
from __future__ import annotations

import traceback

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal, Slot

_bridge = None


class _Bridge(QObject):
    call = Signal(object, object)

    def __init__(self):
        super().__init__()
        self.call.connect(self._run)

    @Slot(object, object)
    def _run(self, cb, arg):
        try:
            cb(arg)
        except RuntimeError:
            pass          # the target widget (e.g. a dialog) was closed before this result arrived


def bridge() -> _Bridge:
    global _bridge
    if _bridge is None:
        _bridge = _Bridge()      # must be first created on the GUI thread
    return _bridge


class _Task(QRunnable):
    def __init__(self, fn, on_done, on_error):
        super().__init__()
        self.fn, self.on_done, self.on_error = fn, on_done, on_error

    def run(self):
        try:
            res = self.fn()
        except Exception as e:                   # noqa: BLE001 - surfaced to the UI
            e.__traceback_str__ = traceback.format_exc()
            if self.on_error:
                bridge().call.emit(self.on_error, e)
            return
        if self.on_done:
            bridge().call.emit(self.on_done, res)


def run_async(fn, on_done=None, on_error=None):
    bridge()
    QThreadPool.globalInstance().start(_Task(fn, on_done, on_error))

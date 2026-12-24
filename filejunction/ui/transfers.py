from __future__ import annotations

import threading
import time

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QHeaderView, QProgressBar, QPushButton, QTableWidget, QTableWidgetItem

from ..backends.base import TransferCancelled
from ..transfer import build_plan, execute_plan
from .async_util import bridge, run_async


class TransferQueue(QTableWidget):
    finished = Signal()      # any job finished (so panes can refresh)

    def __init__(self):
        super().__init__(0, 4)
        self.setHorizontalHeaderLabels(["Transfer", "Progress", "Status", ""])
        h = self.horizontalHeader()
        h.setSectionResizeMode(0, QHeaderView.Stretch)
        h.setSectionResizeMode(1, QHeaderView.Fixed)
        self.setColumnWidth(1, 220)
        h.setSectionResizeMode(2, QHeaderView.ResizeToContents)
        h.setSectionResizeMode(3, QHeaderView.ResizeToContents)
        self.verticalHeader().hide()
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setSelectionMode(QTableWidget.NoSelection)
        self.setShowGrid(False)

    def start(self, label: str, src_factory, src_dir, items, dst_factory, dst_dir):
        row = self.rowCount()
        self.insertRow(row)
        self.setItem(row, 0, QTableWidgetItem(label))
        bar = QProgressBar()
        bar.setRange(0, 1000)
        self.setCellWidget(row, 1, bar)
        status = QTableWidgetItem("Preparing…")
        self.setItem(row, 2, status)
        cancel = threading.Event()
        btn = QPushButton("Cancel")
        btn.clicked.connect(cancel.set)
        self.setCellWidget(row, 3, btn)
        last = [0.0]

        def on_progress(done, total, name):
            now = time.monotonic()
            if now - last[0] < 0.1 and done < total:
                return
            last[0] = now
            bridge().call.emit(lambda _: self._progress(bar, status, done, total, name), None)

        def work():
            src, dst = src_factory(), dst_factory()
            try:
                plan = build_plan(src, src_dir, items, dst, dst_dir, cancel)
                execute_plan(plan, src, dst, on_progress, cancel)
                return len(plan.files)
            finally:
                src.close()
                dst.close()

        def done(n):
            bar.setValue(1000)
            status.setText(f"Done ({n} file{'s' if n != 1 else ''})")
            btn.setEnabled(False)
            self.finished.emit()

        def fail(e):
            btn.setEnabled(False)
            status.setText("Cancelled" if isinstance(e, TransferCancelled) else f"Failed: {e}")
            self.finished.emit()

        run_async(work, done, fail)

    @staticmethod
    def _progress(bar, status, done, total, name):
        bar.setValue(int(1000 * done / total) if total else 0)
        status.setText(name or "Finishing…")

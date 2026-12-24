from __future__ import annotations

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout

from ..fuzzy import rank
from .icons import proto_icon


class CommandPalette(QDialog):
    """Ctrl+K: type to jump to any saved connection or run an action."""

    def __init__(self, parent, connections, actions):
        super().__init__(parent, Qt.Popup | Qt.FramelessWindowHint)
        self.setMinimumWidth(520)
        self.items = [("conn", c, f"{c.name}  {c.host} {c.protocol} {' '.join(c.tags)}") for c in connections]
        self.items += [("act", fn, label) for label, fn in actions]
        self.edit = QLineEdit()
        self.edit.setPlaceholderText("Connect to…  or type a command")
        self.edit.textChanged.connect(self._filter)
        self.edit.installEventFilter(self)
        self.list = QListWidget()
        self.list.itemActivated.connect(self._run)
        self.list.itemClicked.connect(self._run)
        self.choice = None
        lay = QVBoxLayout(self)
        lay.addWidget(self.edit)
        lay.addWidget(self.list)
        self._filter("")

    def _filter(self, q):
        self.list.clear()
        for kind, obj, text in rank(q, self.items, lambda t: t[2])[:12]:
            if kind == "conn":
                it = QListWidgetItem(proto_icon(obj.protocol), f"{obj.name}   —   {obj.display_target()}")
                it.setData(Qt.UserRole, ("conn", obj))
            else:
                it = QListWidgetItem(text)
                it.setData(Qt.UserRole, ("act", obj))
            self.list.addItem(it)
        if self.list.count():
            self.list.setCurrentRow(0)

    def eventFilter(self, obj, ev):
        if obj is self.edit and ev.type() == QEvent.KeyPress:
            k = ev.key()
            if k in (Qt.Key_Down, Qt.Key_Up):
                r = self.list.currentRow() + (1 if k == Qt.Key_Down else -1)
                self.list.setCurrentRow(max(0, min(self.list.count() - 1, r)))
                return True
            if k in (Qt.Key_Return, Qt.Key_Enter):
                self._run(self.list.currentItem())
                return True
        return super().eventFilter(obj, ev)

    def _run(self, item):
        if item:
            self.choice = item.data(Qt.UserRole)
            self.accept()

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (QLineEdit, QMenu, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
                               QWidget)

from ..models import Connection
from ..store import ConnectionStore
from ..urls import parse_target
from .icons import proto_icon


class Sidebar(QWidget):
    open_in_pane = Signal(object, int)        # connection, pane index (-1 = active)
    edit = Signal(object)
    new = Signal(object)                      # optional prefilled Connection
    remove = Signal(object)
    duplicate = Signal(object)
    toggle_fav = Signal(object)

    def __init__(self, store: ConnectionStore):
        super().__init__()
        self.store = store
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search connections, or paste an address…")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.rebuild)
        self.search.returnPressed.connect(self._enter)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.tree.setIndentation(12)
        self.tree.setIconSize(self.tree.iconSize() * 1.2)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self._menu)
        self.tree.itemActivated.connect(self._activate)
        self.tree.itemDoubleClicked.connect(self._activate)
        add = QPushButton("＋ New connection")
        add.clicked.connect(lambda: self.new.emit(None))
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.addWidget(self.search)
        lay.addWidget(self.tree, 1)
        lay.addWidget(add)
        self.rebuild()

    def _item(self, c: Connection) -> QTreeWidgetItem:
        it = QTreeWidgetItem([c.name])
        it.setIcon(0, proto_icon(c.protocol))
        it.setToolTip(0, f"{c.proto.label}\n{c.display_target()}" + (f"\n{', '.join(c.tags)}" if c.tags else ""))
        it.setData(0, Qt.UserRole, c.id)
        return it

    def rebuild(self, *_):
        self.tree.clear()
        q = self.search.text().strip()
        if q:
            for c in self.store.search(q):
                self.tree.addTopLevelItem(self._item(c))
            if parse_target(q) and not self.store.search(q):
                it = QTreeWidgetItem([f"Connect to “{q}”…"])
                it.setData(0, Qt.UserRole, "__new__")
                self.tree.addTopLevelItem(it)
        else:
            groups: dict[str, list[Connection]] = {}
            favs = [c for c in self.store.connections if c.favorite]
            if favs:
                groups["★ Favorites"] = favs
            tagged = {}
            for c in self.store.connections:
                tagged.setdefault(c.tags[0].title() if c.tags else "All connections", []).append(c)
            groups.update(dict(sorted(tagged.items(), key=lambda kv: (kv[0] != "All connections", kv[0]))))
            for g, items in groups.items():
                top = QTreeWidgetItem([g])
                f = top.font(0)
                f.setBold(True)
                top.setFont(0, f)
                top.setFlags(Qt.ItemIsEnabled)
                self.tree.addTopLevelItem(top)
                for c in sorted(items, key=lambda c: c.name.lower()):
                    top.addChild(self._item(c))
                top.setExpanded(True)
        if self.tree.topLevelItemCount() == 0 and not q:
            hint = QTreeWidgetItem(["No connections yet.\nClick “New connection” or paste an address above."])
            hint.setFlags(Qt.NoItemFlags)
            self.tree.addTopLevelItem(hint)
        self._select_first()

    def _select_first(self):
        it = self._first_conn_item()
        if it:
            self.tree.setCurrentItem(it)

    def _first_conn_item(self):
        for i in range(self.tree.topLevelItemCount()):
            t = self.tree.topLevelItem(i)
            if t.data(0, Qt.UserRole):
                return t
            for j in range(t.childCount()):
                if t.child(j).data(0, Qt.UserRole):
                    return t.child(j)

    def _conn(self, item) -> Connection | None:
        cid = item.data(0, Qt.UserRole) if item else None
        return self.store.get(cid) if cid else None

    def _enter(self):
        self._activate(self.tree.currentItem())

    def _activate(self, item, *_):
        if item is None:
            return
        if item.data(0, Qt.UserRole) == "__new__":
            self.new.emit(parse_target(self.search.text()))
            return
        c = self._conn(item)
        if c:
            self.open_in_pane.emit(c, -1)

    def _menu(self, pos):
        c = self._conn(self.tree.itemAt(pos))
        if not c:
            return
        m = QMenu(self)
        if c.proto.browsable:
            m.addAction("Open in left pane", lambda: self.open_in_pane.emit(c, 0))
            m.addAction("Open in right pane", lambda: self.open_in_pane.emit(c, 1))
        else:
            m.addAction("Launch", lambda: self.open_in_pane.emit(c, -1))
        m.addSeparator()
        m.addAction("Remove from favorites" if c.favorite else "Add to favorites", lambda: self.toggle_fav.emit(c))
        m.addAction("Edit…", lambda: self.edit.emit(c))
        m.addAction("Duplicate", lambda: self.duplicate.emit(c))
        m.addAction("Delete…", lambda: self.remove.emit(c))
        m.exec(self.tree.viewport().mapToGlobal(pos))

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import QMainWindow, QMessageBox, QSplitter, QStatusBar, QToolBar

from ..launchers import LaunchError, launch
from ..models import Connection
from ..store import ConnectionStore
from .editor import ConnectionEditor
from .file_pane import FilePane
from .palette import CommandPalette
from .sidebar import Sidebar
from .transfers import TransferQueue


class MainWindow(QMainWindow):
    def __init__(self, store: ConnectionStore):
        super().__init__()
        self.store = store
        self.setWindowTitle("FileJunction")
        self.resize(1360, 820)

        self.sidebar = Sidebar(store)
        self.panes = [FilePane(), FilePane()]
        self.active = self.panes[0]
        for p in self.panes:
            p.focused.connect(self._set_active)
            p.transfer_requested.connect(self._drop_transfer)
        self.queue = TransferQueue()
        self.queue.finished.connect(lambda: [p.refresh() for p in self.panes])

        panes = QSplitter(Qt.Horizontal)
        panes.addWidget(self.panes[0])
        panes.addWidget(self.panes[1])
        right = QSplitter(Qt.Vertical)
        right.addWidget(panes)
        right.addWidget(self.queue)
        right.setStretchFactor(0, 4)
        right.setStretchFactor(1, 1)
        main = QSplitter(Qt.Horizontal)
        main.addWidget(self.sidebar)
        main.addWidget(right)
        main.setStretchFactor(1, 1)
        main.setSizes([270, 1090])
        self.setCentralWidget(main)
        self.setStatusBar(QStatusBar())
        self._build_actions()

        sb = self.sidebar
        sb.open_in_pane.connect(self.open_connection)
        sb.new.connect(self.new_connection)
        sb.edit.connect(self.edit_connection)
        sb.remove.connect(self.delete_connection)
        sb.duplicate.connect(self.duplicate_connection)
        sb.toggle_fav.connect(self.toggle_favorite)
        self._set_active(self.panes[0])

    # ---------- actions / shortcuts ----------
    def _build_actions(self):
        tb = QToolBar("Main")
        tb.setMovable(False)
        self.addToolBar(tb)
        def act(text, key, fn, tip=""):
            a = QAction(text, self)
            if key:
                a.setShortcut(QKeySequence(key))
            a.setToolTip(f"{tip or text}  ({key})" if key else tip or text)
            a.triggered.connect(lambda *_: fn())
            self.addAction(a)
            return a
        self.act_palette = act("Quick connect", "Ctrl+K", self.palette)
        self.act_new = act("New connection", "Ctrl+N", lambda: self.new_connection(None))
        self.act_copy = act("Copy to other pane ▶", "F5", self.copy_selection, "Copy selected items to the other pane")
        self.act_mkdir = act("New folder", "F7", lambda: self.active.new_folder())
        self.act_refresh = act("Refresh", "Ctrl+R", lambda: self.active.refresh())
        self.act_hidden = act("Hidden files", "Ctrl+H", self.toggle_hidden)
        self.act_switch = act("Switch pane", "Tab", self.switch_pane)
        self.act_focus_path = act("Edit path", "Ctrl+L", lambda: self.active.path.setFocus())
        self.act_search = act("Search connections", "Ctrl+F", lambda: self.sidebar.search.setFocus())
        for a in (self.act_palette, self.act_new, self.act_copy, self.act_mkdir, self.act_refresh, self.act_hidden):
            tb.addAction(a)
        # Tab inside the table would otherwise move focus; handle it at window level
        self.act_switch.setShortcutContext(Qt.WindowShortcut)

    def _set_active(self, pane):
        self.active = pane
        for p in self.panes:
            p.setStyleSheet("FilePane{border:2px solid palette(highlight);}" if p is pane else
                            "FilePane{border:2px solid transparent;}")

    def other(self, pane=None):
        pane = pane or self.active
        return self.panes[1] if pane is self.panes[0] else self.panes[0]

    def switch_pane(self):
        p = self.other()
        p.view.setFocus()
        self._set_active(p)

    def toggle_hidden(self):
        for p in self.panes:
            p.model.set_hidden(not p.model.show_hidden)

    # ---------- palette ----------
    def palette(self):
        actions = [("New connection…", lambda: self.new_connection(None)),
                   ("Copy selection to other pane", self.copy_selection),
                   ("Show this computer in active pane", lambda: self.active.show_local()),
                   ("Toggle hidden files", self.toggle_hidden)]
        dlg = CommandPalette(self, self.store.connections, actions)
        geo = self.geometry()
        dlg.move(geo.center().x() - 260, geo.top() + 90)
        if dlg.exec() and dlg.choice:
            kind, obj = dlg.choice
            self.open_connection(obj, -1) if kind == "conn" else obj()
        dlg.deleteLater()

    # ---------- connections ----------
    def open_connection(self, conn: Connection, pane_index: int = -1):
        if not conn.proto.browsable:
            try:
                launch(conn)
                self.statusBar().showMessage(f"Launched {conn.proto.label} session for {conn.name}", 5000)
            except LaunchError as e:
                QMessageBox.information(self, "Can't launch", str(e))
            return
        pane = self.active if pane_index < 0 else self.panes[pane_index]
        pane.open_connection(conn, self.store.get_secrets(conn.id))
        pane.view.setFocus()

    def new_connection(self, prefill: Connection | None):
        dlg = ConnectionEditor(self, prefill)
        dlg.setWindowTitle("New connection")
        if dlg.exec():
            c, s = dlg.value()
            self.store.upsert(c)
            self.store.set_secrets(c.id, s)
            self.sidebar.search.clear()
            self.sidebar.rebuild()
            self.open_connection(c, -1)

    def edit_connection(self, conn: Connection):
        dlg = ConnectionEditor(self, conn, self.store.get_secrets(conn.id))
        if dlg.exec():
            c, s = dlg.value()
            self.store.upsert(c)
            self.store.set_secrets(c.id, s)
            self.sidebar.rebuild()

    def delete_connection(self, conn: Connection):
        if QMessageBox.question(self, "Delete connection", f"Delete “{conn.name}” and its saved password?") == QMessageBox.Yes:
            self.store.delete(conn.id)
            self.sidebar.rebuild()

    def duplicate_connection(self, conn: Connection):
        import dataclasses, uuid
        c = dataclasses.replace(conn, id=uuid.uuid4().hex, name=conn.name + " copy")
        self.store.upsert(c)
        self.store.set_secrets(c.id, self.store.get_secrets(conn.id))
        self.sidebar.rebuild()

    def toggle_favorite(self, conn: Connection):
        conn.favorite = not conn.favorite
        self.store.upsert(conn)
        self.sidebar.rebuild()

    # ---------- transfers ----------
    def copy_selection(self):
        payload = self.active.payload_for_selection()
        if not payload:
            self.statusBar().showMessage("Select something to copy first.", 3000)
            return
        dst = self.other()
        self._drop_transfer(payload, dst, dst.cwd)

    def _drop_transfer(self, payload: dict, dst_pane: FilePane, dst_dir: str):
        src_pane = next((p for p in self.panes if id(p) == payload["pane"]), None)
        if src_pane is None:
            return
        if src_pane is dst_pane and dst_dir == payload["dir"]:
            self.statusBar().showMessage("Source and destination are the same folder.", 3000)
            return
        items = [tuple(i) for i in payload["items"]]
        existing = {e.name for e in dst_pane.model._all} if dst_dir == dst_pane.cwd else set()
        clash = [n for n, _, _ in items if n in existing]
        if clash:
            m = QMessageBox(QMessageBox.Question, "Replace existing items?",
                            f"{len(clash)} item(s) already exist in the destination:\n" + "\n".join(clash[:5]),
                            QMessageBox.NoButton, self)
            rep = m.addButton("Replace", QMessageBox.AcceptRole)
            skip = m.addButton("Skip existing", QMessageBox.ActionRole)
            m.addButton(QMessageBox.Cancel)
            m.exec()
            if m.clickedButton() is skip:
                items = [i for i in items if i[0] not in existing]
            elif m.clickedButton() is not rep:
                return
        if not items:
            return
        label = (f"{items[0][0]}" + (f" +{len(items) - 1} more" if len(items) > 1 else "") +
                 f"  →  {dst_pane.title.text()}:{dst_dir}")
        self.queue.start(label, src_pane.factory(), payload["dir"], items, dst_pane.factory(), dst_dir)

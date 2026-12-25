from __future__ import annotations

import json
import threading
from datetime import datetime

from PySide6.QtCore import QAbstractTableModel, QByteArray, QMimeData, QModelIndex, Qt, Signal
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QInputDialog, QLabel,
                               QPushButton,
                               QLineEdit, QMenu, QMessageBox, QStackedLayout, QStyle, QTableView, QToolButton,
                               QVBoxLayout, QWidget)

from ..backends import LocalBackend, open_backend
from ..backends.base import HostKeyChanged, UnknownHostKey
from ..models import Connection, Entry
from .async_util import run_async
from .icons import proto_icon

MIME = "application/x-filejunction-items"


def human_size(n: int) -> str:
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024


class EntryModel(QAbstractTableModel):
    HEAD = ("Name", "Size", "Modified", "Permissions", "Owner", "Access")

    def __init__(self, pane):
        super().__init__()
        self.pane, self.entries, self.show_hidden = pane, [], False
        self._all: list[Entry] = []

    def set_entries(self, entries):
        self.beginResetModel()
        self._all = list(entries)
        self._filter()
        self.endResetModel()

    def _filter(self):
        self.entries = [e for e in self._all if self.show_hidden or not (e.name.startswith(".") or e.hidden)]

    def set_hidden(self, show):
        self.beginResetModel()
        self.show_hidden = show
        self._filter()
        self.endResetModel()

    def rowCount(self, p=QModelIndex()): return 0 if p.isValid() else len(self.entries)
    def columnCount(self, p=QModelIndex()): return 6

    def headerData(self, s, o, role=Qt.DisplayRole):
        if o == Qt.Horizontal and role == Qt.DisplayRole:
            return self.HEAD[s]

    def data(self, idx, role=Qt.DisplayRole):
        e = self.entries[idx.row()]
        c = idx.column()
        if role == Qt.DisplayRole:
            if c == 0: return e.name
            if c == 1: return "" if e.is_dir else human_size(e.size)
            if c == 2: return datetime.fromtimestamp(e.mtime).strftime("%Y-%m-%d %H:%M") if e.mtime else ""
            if c == 3: return e.perms
            if c == 4: return f"{e.owner}:{e.group}" if e.owner and e.group else e.owner
            if c == 5: return e.access_text
        elif role == Qt.ForegroundRole and c == 5:
            from PySide6.QtGui import QColor
            if e.can_read is False or e.can_write is False:
                return QColor("#c62828")
            if e.can_write:
                return QColor("#2e7d32")
        elif role == Qt.ToolTipRole and c in (3, 5):
            return ("Linux: type and owner/group/other read-write-execute bits.\n"
                    "Windows: R read-only, H hidden, S system, A archive.\n"
                    "Select the item and press Alt+Enter for details and a live access check.") if c == 3 else (
                    "What you can do with this item. Blank means the server doesn't say; "
                    "open Properties (Alt+Enter) and press “Check my access”.")
        elif role == Qt.DecorationRole and c == 0:
            st = QApplication.style()
            return st.standardIcon(QStyle.SP_DirIcon if e.is_dir else QStyle.SP_FileIcon)
        elif role == Qt.TextAlignmentRole and c == 1:
            return int(Qt.AlignRight | Qt.AlignVCenter)

    def flags(self, idx):
        f = Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsDragEnabled
        return f | Qt.ItemIsDropEnabled if idx.isValid() and self.entries[idx.row()].is_dir else f

    def mimeTypes(self): return [MIME]

    def mimeData(self, idxs):
        rows = sorted({i.row() for i in idxs})
        payload = {"pane": id(self.pane), "dir": self.pane.cwd,
                   "items": [[self.entries[r].name, self.entries[r].is_dir, self.entries[r].size] for r in rows]}
        md = QMimeData()
        md.setData(MIME, QByteArray(json.dumps(payload).encode()))
        return md


class DropTable(QTableView):
    dropped = Signal(dict, str)      # payload, target subfolder name ("" = current dir)

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self.setDragEnabled(True)
        self.setDragDropMode(QAbstractItemView.DragDrop)
        self.setDefaultDropAction(Qt.CopyAction)
        self.setDropIndicatorShown(True)

    def dragEnterEvent(self, e):
        if e.mimeData().hasFormat(MIME): e.acceptProposedAction()

    def dragMoveEvent(self, e):
        if e.mimeData().hasFormat(MIME): e.acceptProposedAction()

    def dropEvent(self, e):
        if not e.mimeData().hasFormat(MIME):
            return
        payload = json.loads(bytes(e.mimeData().data(MIME)).decode())
        idx = self.indexAt(e.position().toPoint())
        sub = ""
        if idx.isValid() and self.model().entries[idx.row()].is_dir:
            sub = self.model().entries[idx.row()].name
        e.acceptProposedAction()
        self.dropped.emit(payload, sub)


class FilePane(QWidget):
    focused = Signal(object)
    transfer_requested = Signal(dict, object, str)    # payload, dest pane, dest dir
    listing_changed = Signal(object)

    def __init__(self, title: str = ""):
        super().__init__()
        self.backend = None
        self.conn: Connection | None = None
        self.secrets: dict = {}
        self.cwd = "/"
        self.lock = threading.RLock()
        self.history: list[str] = []
        self._gen = 0          # bumps on every connect attempt
        self._nav = 0          # bumps on every navigation
        self._connecting = False

        self.badge = QLabel()
        self.title = QLabel(title)
        self.title.setStyleSheet("font-weight:600")
        self.state = QLabel()
        self.state.setStyleSheet("color:palette(placeholder-text)")
        head = QHBoxLayout()
        head.addWidget(self.badge)
        head.addWidget(self.title, 1)
        head.addWidget(self.state)

        st = self.style()
        def btn(icon, tip, fn):
            b = QToolButton()
            b.setIcon(st.standardIcon(icon))
            b.setToolTip(tip)
            b.clicked.connect(fn)
            return b
        self.b_back = btn(QStyle.SP_ArrowBack, "Back (Alt+Left)", self.go_back)
        self.b_up = btn(QStyle.SP_ArrowUp, "Parent folder (Backspace)", self.go_up)
        self.b_ref = btn(QStyle.SP_BrowserReload, "Refresh (Ctrl+R)", self.refresh)
        self.b_local = btn(QStyle.SP_ComputerIcon, "Switch this pane to your computer", self.show_local)
        self.path = QLineEdit()
        self.path.setPlaceholderText("Path")
        self.path.returnPressed.connect(lambda: self.navigate(self.path.text()))
        bar = QHBoxLayout()
        for w in (self.b_back, self.b_up, self.b_ref, self.path, self.b_local):
            bar.addWidget(w, 1 if w is self.path else 0)

        self.model = EntryModel(self)
        self.view = DropTable()
        self.view.setModel(self.model)
        self.view.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.view.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.view.setShowGrid(False)
        self.view.verticalHeader().hide()
        self.view.verticalHeader().setDefaultSectionSize(24)
        h = self.view.horizontalHeader()
        # Every column is draggable; drag a divider to resize, or double-click a divider to fit contents.
        h.setSectionResizeMode(QHeaderView.Interactive)
        h.setStretchLastSection(False)
        h.setMinimumSectionSize(40)
        h.setCascadingSectionResizes(False)
        h.setTextElideMode(Qt.ElideRight)      # long names show a trailing ellipsis rather than being clipped
        self._columns_filled = False
        self.view.doubleClicked.connect(self._open_row)
        self.view.dropped.connect(self._on_drop)
        self.view.setContextMenuPolicy(Qt.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.installEventFilter(self)

        self.message = QLabel()
        self.message.setAlignment(Qt.AlignCenter)
        self.message.setWordWrap(True)
        self.message.setStyleSheet("color:palette(placeholder-text);padding:24px")
        self.stack_host = QWidget()
        self.stack = QStackedLayout(self.stack_host)
        self.stack.addWidget(self.view)
        self.stack.addWidget(self.message)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.addLayout(head)
        lay.addLayout(bar)
        lay.addWidget(self.stack_host, 1)
        self._set_badge("local")
        self.show_local()

    # ---------- columns ----------
    def resizeEvent(self, e):
        super().resizeEvent(e)
        # Once, when the pane first has a real width, lay the columns out to fit: size the detail
        # columns to their contents and give Name the rest. After that, the user's own drags stand.
        if not self._columns_filled and self.view.viewport().width() > 80:
            self._fit_columns()
            self._columns_filled = True

    def _fit_columns(self):
        h = self.view.horizontalHeader()
        self.view.resizeColumnsToContents()
        others = sum(h.sectionSize(c) for c in range(1, self.model.columnCount()))
        avail = self.view.viewport().width() - others - 2
        h.resizeSection(0, max(120, avail))       # Name fills the remaining width (floor so it stays usable)

    def autofit_columns(self):
        """Re-fit every column (also reachable by double-clicking a header divider)."""
        self._fit_columns()

    # ---------- focus tracking ----------
    def eventFilter(self, obj, ev):
        if ev.type() == ev.Type.FocusIn:
            self.focused.emit(self)
        elif ev.type() == ev.Type.KeyPress and obj is self.view:
            k = ev.key()
            if k in (Qt.Key_Return, Qt.Key_Enter) and not ev.modifiers() & Qt.AltModifier:
                self._open_row(self.view.currentIndex()); return True
            if k == Qt.Key_Backspace:
                self.go_up(); return True
            if k == Qt.Key_Delete:
                self.delete_selected(); return True
            if k in (Qt.Key_Return, Qt.Key_Enter) and ev.modifiers() & Qt.AltModifier:
                self.show_properties(); return True
            if k == Qt.Key_F2:
                self.rename_selected(); return True
            if k == Qt.Key_Left and ev.modifiers() & Qt.AltModifier:
                self.go_back(); return True
        return super().eventFilter(obj, ev)

    def mousePressEvent(self, e):
        self.focused.emit(self)
        super().mousePressEvent(e)

    # ---------- state ----------
    def _set_badge(self, proto):
        self.badge.setPixmap(proto_icon(proto, 18).pixmap(36, 18))

    def _show_message(self, text):
        self.message.setText(text)
        self.stack.setCurrentWidget(self.message)

    def _show_list(self):
        self.stack.setCurrentWidget(self.view)

    def show_local(self):
        self._gen += 1
        self._connecting = False
        self._swap_backend(LocalBackend(), None, {})
        self.title.setText("This computer")
        self._set_badge("local")
        self.navigate(self.backend.home(), push=False)

    def _swap_backend(self, backend, conn, secrets):
        old, self.backend = self.backend, backend
        self.conn, self.secrets = conn, secrets
        self.history.clear()
        if old is not None and old is not backend:
            run_async(old.close)

    def factory(self):
        """Returns a callable that produces a fresh, connected backend (used by transfers)."""
        if self.conn is None:
            return lambda: LocalBackend()
        conn, secrets = self.conn, dict(self.secrets)
        def make():
            b = open_backend(conn, secrets)
            b.connect()
            return b
        return make

    # ---------- connecting ----------
    def open_connection(self, conn: Connection, secrets: dict, host_key_ok: bool = True):
        self._gen += 1
        gen = self._gen
        self._connecting = True
        self.title.setText(f"{conn.name}")
        self._set_badge(conn.protocol)
        self.state.setText("Connecting…")
        self._show_message(f"Connecting to {conn.display_target()}…")

        def work():
            b = open_backend(conn, secrets)
            b.connect()
            home = b.home()
            return b, home, b.listdir(home)

        def done(res):
            if gen != self._gen:
                run_async(res[0].close)
                return
            self._connecting = False
            self._nav += 1
            b, home, entries = res
            self._swap_backend(b, conn, secrets)
            self.cwd = home
            self.path.setText(home)
            self.history = [home]
            self.model.set_entries(entries)
            self._show_list()
            self.state.setText("Connected")
            self.listing_changed.emit(self)

        def fail(e):
            if gen != self._gen:
                return
            self._connecting = False
            if isinstance(e, UnknownHostKey):
                ans = QMessageBox.question(
                    self, "Trust this server?",
                    f"First time connecting to {e.host}.\n\nThe server's {e.key_type} key fingerprint is:\n"
                    f"{e.fingerprint}\n\nOnly continue if this matches what your server administrator gave you.\n"
                    "Trust it and connect?")
                if ans == QMessageBox.Yes:
                    from ..backends.sftp import trust_host_key
                    trust_host_key(e.host, e.port, e.key_type, e.key_b64)
                    self.open_connection(conn, secrets)
                    return
                self._show_message("Connection cancelled.")
            elif isinstance(e, HostKeyChanged):
                QMessageBox.critical(self, "Host key changed", str(e))
                self._show_message("Connection blocked: the server's identity changed.")
            else:
                self._show_message(f"Couldn't connect to {conn.display_target()}\n\n{e}")
            self.state.setText("Not connected")

        run_async(work, done, fail)

    # ---------- navigation ----------
    def navigate(self, path: str, push: bool = True):
        if not path or self._connecting:
            return                      # a connect is in flight; its result will populate the pane
        self._nav += 1
        gen = self._nav
        backend = self.backend
        self.state.setText("Loading…")

        def work():
            with self.lock:
                return backend.listdir(path)

        def done(entries):
            if gen != self._nav or backend is not self.backend:
                return
            if push and self.cwd != path and self.history[-1:] != [path]:
                self.history.append(path)
            self.cwd = path
            self.path.setText(path)
            self.model.set_entries(entries)
            self._show_list()
            self.state.setText(f"{len(entries)} items")
            self.listing_changed.emit(self)

        def fail(e):
            if gen != self._nav:
                return
            self.state.setText("Error")
            self.path.setText(self.cwd)
            QMessageBox.warning(self, "Can't open folder", str(e))

        run_async(work, done, fail)

    def refresh(self): self.navigate(self.cwd, push=False)
    def go_up(self): self.navigate(self.backend.parent(self.cwd))

    def go_back(self):
        if len(self.history) > 1:
            self.history.pop()
            self.navigate(self.history[-1], push=False)

    def _open_row(self, idx):
        if not idx.isValid():
            return
        e = self.model.entries[idx.row()]
        if e.is_dir:
            self.navigate(self.backend.join(self.cwd, e.name))

    # ---------- actions ----------
    def selected(self) -> list[Entry]:
        rows = sorted({i.row() for i in self.view.selectionModel().selectedRows()})
        return [self.model.entries[r] for r in rows]

    def _run_op(self, label, fn, then=None):
        backend = self.backend
        def work():
            with self.lock:
                return fn(backend)
        def done(_):
            self.refresh()
            then and then()
        def fail(e):
            QMessageBox.warning(self, label, str(e))
            self.refresh()
        run_async(work, done, fail)

    def new_folder(self):
        name, ok = QInputDialog.getText(self, "New folder", "Folder name:")
        if ok and name.strip():
            target = self.backend.join(self.cwd, name.strip())
            self._run_op("New folder", lambda b: b.mkdir(target))

    def rename_selected(self):
        sel = self.selected()
        if len(sel) != 1:
            return
        old = sel[0].name
        name, ok = QInputDialog.getText(self, "Rename", "New name:", text=old)
        if ok and name.strip() and name != old:
            s, d = self.backend.join(self.cwd, old), self.backend.join(self.cwd, name.strip())
            self._run_op("Rename", lambda b: b.rename(s, d))

    def delete_selected(self):
        sel = self.selected()
        if not sel:
            return
        names = ", ".join(e.name for e in sel[:4]) + ("…" if len(sel) > 4 else "")
        where = "from this computer" if self.conn is None else f"from {self.conn.name}"
        if QMessageBox.warning(self, "Delete", f"Permanently delete {len(sel)} item(s) {where}?\n\n{names}\n\n"
                               "This can't be undone.", QMessageBox.Yes | QMessageBox.Cancel,
                               QMessageBox.Cancel) != QMessageBox.Yes:
            return
        base = self.cwd
        def go(b):
            for e in sel:
                p = b.join(base, e.name)
                b.remove_tree(p) if e.is_dir else b.remove_file(p)
        self._run_op("Delete", go)

    def show_properties(self):
        sel = self.selected()
        if len(sel) != 1:
            return
        PropertiesDialog(self, sel[0], self.backend.join(self.cwd, sel[0].name)).exec()

    def payload_for_selection(self) -> dict | None:
        sel = self.selected()
        if not sel:
            return None
        return {"pane": id(self), "dir": self.cwd, "items": [[e.name, e.is_dir, e.size] for e in sel]}

    def _on_drop(self, payload, sub):
        if payload["pane"] == id(self) and not sub:
            return
        dest = self.backend.join(self.cwd, sub) if sub else self.cwd
        self.transfer_requested.emit(payload, self, dest)

    def _menu(self, pos):
        m = QMenu(self)
        sel = self.selected()
        m.addAction("Refresh", self.refresh)
        m.addAction("New folder…", self.new_folder)
        a = m.addAction("Rename…", self.rename_selected)
        a.setEnabled(len(sel) == 1)
        a = m.addAction("Delete…", self.delete_selected)
        a.setEnabled(bool(sel))
        a = m.addAction("Properties / permissions…", self.show_properties)
        a.setEnabled(len(sel) == 1)
        m.addSeparator()
        hid = m.addAction("Show hidden files")
        hid.setCheckable(True)
        hid.setChecked(self.model.show_hidden)
        hid.toggled.connect(self.model.set_hidden)
        m.addAction("Fit columns to contents", self.autofit_columns)
        m.exec(self.view.viewport().mapToGlobal(pos))


class PropertiesDialog(QDialog):
    def __init__(self, pane: "FilePane", e: Entry, path: str):
        super().__init__(pane)
        self.pane, self.e, self.path = pane, e, path
        self.setWindowTitle(f"Properties: {e.name}")
        self.setMinimumWidth(520)
        self.form = QFormLayout()
        def row(k, v):
            lab = QLabel(v)
            lab.setWordWrap(True)
            lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
            self.form.addRow(k + ":", lab)
            return lab
        self._row = row
        row("Name", e.name)
        row("Location", path)
        row("Type", "Folder" if e.is_dir else "File")
        if not e.is_dir:
            row("Size", f"{human_size(e.size)}  ({e.size:,} bytes)")
        if e.mtime:
            row("Modified", datetime.fromtimestamp(e.mtime).strftime("%Y-%m-%d %H:%M:%S"))
        if e.perms:
            row("Permissions", e.perms)
        if e.owner:
            row("Owner / group", f"{e.owner} / {e.group}" if e.group else e.owner)
        self.access = row("Your access", e.access_text or "Not reported by the server")
        self.extra_start = self.form.rowCount()
        self.check = QPushButton("Check my access")
        self.check.setToolTip("Asks the server directly. Files are opened without changing them; for folders a tiny "
                              "temporary file is created and deleted.")
        self.check.clicked.connect(self._probe)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        foot = QHBoxLayout()
        foot.addWidget(self.check)
        foot.addStretch(1)
        foot.addWidget(bb)
        lay = QVBoxLayout(self)
        lay.addLayout(self.form)
        lay.addLayout(foot)
        backend = pane.backend

        def work():
            with pane.lock:
                return backend.properties(path, e.is_dir)
        run_async(work, self._extra, lambda ex: self._row("Details", f"Unavailable ({ex})"))

    def _extra(self, rows):
        for k, v in rows:
            self._row(k, v)

    def _probe(self):
        self.check.setEnabled(False)
        self.access.setText("Checking…")
        backend, path, is_dir = self.pane.backend, self.path, self.e.is_dir

        def work():
            with self.pane.lock:
                return backend.probe_access(path, is_dir)

        def done(res):
            r, w = res
            self.check.setEnabled(True)
            noun = "add/remove items" if is_dir else "edit"
            bits = [("✓ Can read" if r else "✗ Cannot read") if r is not None else "Read: unknown",
                    (f"✓ Can {noun}" if w else f"✗ Cannot {noun}") if w is not None else f"{noun.capitalize()}: not testable here"]
            self.access.setText("   ".join(bits))

        def fail(ex):
            self.check.setEnabled(True)
            self.access.setText(f"Check failed: {ex}")
        run_async(work, done, fail)

"""Edit a connection's proxy chain: an ordered list of SSH jump hosts and SOCKS/HTTP proxies."""
from __future__ import annotations

from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QSpinBox,
                               QVBoxLayout, QWidget)

from ..models import Auth, HopType, ProxyHop


class HopDialog(QDialog):
    """Add or edit one hop, with its secret."""

    def __init__(self, parent, hop: ProxyHop | None = None, secret: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Edit hop" if hop else "Add hop")
        self.setMinimumWidth(420)
        hop = hop or ProxyHop()

        self.kind = QComboBox()
        for t in HopType:
            self.kind.addItem(t.label, t.value)
        self.kind.setCurrentIndex(self.kind.findData(hop.type))
        self.host = QLineEdit(hop.host)
        self.port = QSpinBox()
        self.port.setRange(0, 65535)
        self.port.setValue(hop.port)
        self.user = QLineEdit(hop.username)
        self.auth = QComboBox()
        for a in (Auth.KEY, Auth.PASSWORD, Auth.AGENT):
            self.auth.addItem(a.label, a.value)
        self.auth.setCurrentIndex(max(0, self.auth.findData(hop.auth)))
        self.key = QLineEdit(hop.key_file)
        kb = QPushButton("Browse…")
        kb.clicked.connect(self._pick_key)
        keyrow = QWidget()
        kl = QHBoxLayout(keyrow)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.addWidget(self.key, 1)
        kl.addWidget(kb)
        self.secret = QLineEdit(secret)
        self.secret.setEchoMode(QLineEdit.Password)
        self.secret_label = QLabel("Password")

        self.form = QFormLayout()
        self.form.addRow("Type", self.kind)
        self.form.addRow("Host", self.host)
        self.form.addRow("Port", self.port)
        self.user_label = QLabel("Username")
        self.form.addRow(self.user_label, self.user)
        self.form.addRow("SSH auth", self.auth)
        self.form.addRow("Key file", keyrow)
        self.form.addRow(self.secret_label, self.secret)
        self._keyrow = keyrow
        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:palette(placeholder-text)")

        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(self.form)
        lay.addWidget(self.hint)
        lay.addWidget(bb)

        self.kind.currentIndexChanged.connect(self._refresh)
        self.auth.currentIndexChanged.connect(self._refresh)
        self._refresh()

    def _pick_key(self):
        import pathlib
        f, _ = QFileDialog.getOpenFileName(self, "Choose private key", str(pathlib.Path.home() / ".ssh"))
        if f:
            self.key.setText(f)

    def _refresh(self):
        t = HopType(self.kind.currentData())
        is_ssh = t.is_ssh
        a = Auth(self.auth.currentData())
        self.form.setRowVisible(4, is_ssh)                 # SSH auth
        self.form.setRowVisible(5, is_ssh and a == Auth.KEY)   # key file
        if is_ssh:
            if a == Auth.PASSWORD:
                self.secret_label.setText("Password")
                self.form.setRowVisible(6, True)
            elif a == Auth.KEY:
                self.secret_label.setText("Key passphrase")
                self.form.setRowVisible(6, True)
            else:
                self.form.setRowVisible(6, False)
        else:
            self.secret_label.setText("Password")
            self.form.setRowVisible(6, True)
        self.user_label.setText("Username" if is_ssh else "Username (optional)")
        self.port.setSpecialValueText(f"Default ({t.default_port})")
        self.hint.setText({
            HopType.SSH: "Tunnels through this SSH bastion (ProxyJump). Jump hosts can be chained.",
            HopType.SOCKS5: "A SOCKS5 proxy. Must be the first hop; chain SSH jump hosts after it.",
            HopType.SOCKS4: "A SOCKS4 proxy. Must be the first hop in the chain.",
            HopType.HTTP: "An HTTP CONNECT proxy. Must be the first hop in the chain.",
        }[t])

    def _accept(self):
        if not self.host.text().strip():
            self.hint.setText("Enter the proxy or jump host address.")
            return
        self.accept()

    def value(self) -> tuple[ProxyHop, str]:
        t = HopType(self.kind.currentData())
        hop = ProxyHop(type=t.value, host=self.host.text().strip(), port=self.port.value(),
                       username=self.user.text().strip(),
                       auth=self.auth.currentData() if t.is_ssh else Auth.PASSWORD.value,
                       key_file=self.key.text().strip() if (t.is_ssh and Auth(self.auth.currentData()) == Auth.KEY) else "")
        secret = self.secret.text() if self.form.isRowVisible(6) else ""
        return hop, secret


class ProxyChainEditor(QWidget):
    """A list of hops with add/edit/remove/reorder, plus per-hop secrets."""

    def __init__(self):
        super().__init__()
        self.hops: list[ProxyHop] = []
        self.secrets: dict[int, str] = {}       # index -> password/passphrase

        self.list = QListWidget()
        self.list.setMaximumHeight(96)
        self.list.itemDoubleClicked.connect(lambda *_: self._edit())
        self.empty = QLabel("Direct connection (no proxy). Add a SOCKS5 proxy or an SSH jump host to route through it.")
        self.empty.setWordWrap(True)
        self.empty.setStyleSheet("color:palette(placeholder-text)")

        b_add = QPushButton("Add…")
        b_edit = QPushButton("Edit…")
        b_del = QPushButton("Remove")
        b_up = QPushButton("↑")
        b_down = QPushButton("↓")
        b_add.clicked.connect(self._add)
        b_edit.clicked.connect(self._edit)
        b_del.clicked.connect(self._remove)
        b_up.clicked.connect(lambda: self._move(-1))
        b_down.clicked.connect(lambda: self._move(1))
        btns = QHBoxLayout()
        for b in (b_add, b_edit, b_del, b_up, b_down):
            btns.addWidget(b)
        btns.addStretch(1)

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.empty)
        lay.addWidget(self.list)
        lay.addLayout(btns)
        self._refresh()

    def load(self, hops: list[ProxyHop], hop_secrets: dict):
        from ..proxy import hop_secret_keys
        self.hops = list(hops)
        self.secrets = {}
        for i in range(len(self.hops)):
            pw, pp = hop_secret_keys(i)
            self.secrets[i] = hop_secrets.get(pw) or hop_secrets.get(pp) or ""
        self._refresh()

    def value(self) -> tuple[list[dict], dict]:
        from ..proxy import hop_secret_keys
        chain = [h.to_dict() for h in self.hops]
        secrets = {}
        for i, h in enumerate(self.hops):
            s = self.secrets.get(i, "")
            if not s:
                continue
            pw, pp = hop_secret_keys(i)
            secrets[pp if (h.hop_type.is_ssh and h.auth == Auth.KEY.value) else pw] = s
        return chain, secrets

    def _refresh(self):
        self.list.clear()
        for i, h in enumerate(self.hops):
            QListWidgetItem(f"{i + 1}.  {h.label()}", self.list)
        self.list.setVisible(bool(self.hops))
        self.empty.setVisible(not self.hops)

    def _add(self):
        dlg = HopDialog(self)
        if dlg.exec():
            hop, secret = dlg.value()
            self.hops.append(hop)
            self.secrets[len(self.hops) - 1] = secret
            self._refresh()

    def _edit(self):
        i = self.list.currentRow()
        if i < 0:
            return
        dlg = HopDialog(self, self.hops[i], self.secrets.get(i, ""))
        if dlg.exec():
            self.hops[i], self.secrets[i] = dlg.value()
            self._refresh()

    def _remove(self):
        i = self.list.currentRow()
        if i < 0:
            return
        self.hops.pop(i)
        self.secrets = {j if j < i else j - 1: v for j, v in self.secrets.items() if j != i}
        self._refresh()

    def _move(self, delta):
        i = self.list.currentRow()
        j = i + delta
        if i < 0 or not (0 <= j < len(self.hops)):
            return
        self.hops[i], self.hops[j] = self.hops[j], self.hops[i]
        self.secrets[i], self.secrets[j] = self.secrets.get(j, ""), self.secrets.get(i, "")
        self._refresh()
        self.list.setCurrentRow(j)

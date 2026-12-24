from __future__ import annotations

from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QPushButton, QSpinBox, QVBoxLayout, QWidget)

from ..backends import open_backend
from ..launchers import LaunchError, build_command
from ..models import AUTH_BY_PROTOCOL, Auth, Connection, Protocol
from ..urls import parse_target
from .async_util import run_async
from .icons import proto_icon


def secret_field(proto: Protocol, auth: Auth) -> tuple[str, str] | None:
    """(storage key, label) for the secret that goes with this protocol/auth combo."""
    if proto == Protocol.S3:
        return "secret_key", "Secret access key"
    return {Auth.PASSWORD: ("password", "Password"), Auth.NTLM_HASH: ("ntlm_hash", "NTLM hash"),
            Auth.KEY: ("passphrase", "Key passphrase")}.get(auth)


class ConnectionEditor(QDialog):
    def __init__(self, parent, conn: Connection | None = None, secrets: dict | None = None):
        super().__init__(parent)
        self.setWindowTitle("Edit connection" if conn and conn.host else "New connection")
        self.setMinimumWidth(480)
        self.conn = conn or Connection()
        self._id = self.conn.id
        secrets = secrets or {}

        self.quick = QLineEdit()
        self.quick.setPlaceholderText("Paste an address to fill this in: sftp://me@server, smb://nas/share, \\\\nas\\share …")
        self.quick.textChanged.connect(self._quick)

        self.name = QLineEdit()
        self.proto = QComboBox()
        for p in Protocol:
            self.proto.addItem(proto_icon(p.value), p.label, p.value)
        self.host = QLineEdit()
        self.port = QSpinBox()
        self.port.setRange(0, 65535)
        self.port.setSpecialValueText("Default")
        self.auth = QComboBox()
        self.user = QLineEdit()
        self.secret = QLineEdit()
        self.secret.setEchoMode(QLineEdit.Password)
        self.domain = QLineEdit()
        self.share = QLineEdit()
        self.path = QLineEdit()
        self.key = QLineEdit()
        kb = QPushButton("Browse…")
        kb.clicked.connect(self._pick_key)
        keyrow = QWidget()
        kl = QHBoxLayout(keyrow)
        kl.setContentsMargins(0, 0, 0, 0)
        kl.addWidget(self.key, 1)
        kl.addWidget(kb)
        self.endpoint = QLineEdit()
        self.endpoint.setPlaceholderText("Blank for AWS, or https://minio.local:9000")
        self.region = QLineEdit()
        self.tls = QCheckBox("Use HTTPS")
        self.tags = QLineEdit()
        self.tags.setPlaceholderText("work, nas, … (comma separated)")
        self.fav = QCheckBox("Show in Favorites")
        from .proxy_editor import ProxyChainEditor
        self.chain = ProxyChainEditor()

        self.form = f = QFormLayout()
        self.rows = {}
        def add(key, label, w):
            f.addRow(label, w)
            self.rows[key] = (f.rowCount() - 1)
            return w
        add("name", "Name", self.name)
        add("proto", "Type", self.proto)
        add("host", "Host", self.host)
        add("port", "Port", self.port)
        add("auth", "Sign in with", self.auth)
        add("user", "Username", self.user)
        add("secret", "Password", self.secret)
        add("keyfile", "Key file", keyrow)
        add("domain", "Domain", self.domain)
        add("share", "Share", self.share)
        add("path", "Start folder", self.path)
        add("endpoint", "Endpoint", self.endpoint)
        add("region", "Region", self.region)
        add("tls", "", self.tls)
        add("chain", "Proxy chain", self.chain)
        add("tags", "Tags", self.tags)
        add("fav", "", self.fav)
        self.secret_label = f.labelForField(self.secret)

        self.hint = QLabel()
        self.hint.setWordWrap(True)
        self.hint.setStyleSheet("color:palette(placeholder-text)")
        self.result = QLabel()
        self.result.setWordWrap(True)
        self.test_btn = QPushButton("Test connection")
        self.test_btn.clicked.connect(self._test)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._accept)
        bb.rejected.connect(self.reject)
        foot = QHBoxLayout()
        foot.addWidget(self.test_btn)
        foot.addStretch(1)
        foot.addWidget(bb)

        lay = QVBoxLayout(self)
        lay.addWidget(self.quick)
        lay.addLayout(f)
        lay.addWidget(self.hint)
        lay.addWidget(self.result)
        lay.addLayout(foot)

        self._load(self.conn, secrets)
        self.proto.currentIndexChanged.connect(self._proto_changed)
        self.auth.currentIndexChanged.connect(self._update_visibility)

    # ---- fill / read ----
    def _load(self, c: Connection, secrets: dict):
        self.name.setText(c.name)
        self.proto.setCurrentIndex(self.proto.findData(c.protocol))
        self._fill_auth(c.proto, c.auth)
        self.host.setText(c.host)
        self.port.setValue(c.port)
        self.user.setText(c.username)
        self.domain.setText(c.domain)
        self.share.setText(c.share)
        self.path.setText(c.path if c.path != "/" else "")
        self.key.setText(c.key_file)
        self.endpoint.setText(c.options.get("endpoint", ""))
        self.region.setText(c.options.get("region", ""))
        self.tls.setChecked(c.options.get("tls", True))
        self.tags.setText(", ".join(c.tags))
        self.fav.setChecked(c.favorite)
        sf = secret_field(c.proto, Auth(c.auth))
        self.secret.setText(secrets.get(sf[0], "") if sf else "")
        self._secrets_all = dict(secrets)
        self.chain.load(c.hops, secrets)
        self._update_visibility()

    def _fill_auth(self, proto: Protocol, current: str | None = None):
        self.auth.blockSignals(True)
        self.auth.clear()
        for a in AUTH_BY_PROTOCOL[proto]:
            self.auth.addItem(a.label, a.value)
        i = self.auth.findData(current) if current else -1
        self.auth.setCurrentIndex(max(i, 0))
        self.auth.blockSignals(False)

    def _proto_changed(self):
        p = Protocol(self.proto.currentData())
        self._fill_auth(p)
        if not self.port.value():
            pass
        self._update_visibility()

    def _update_visibility(self):
        p = Protocol(self.proto.currentData())
        a = Auth(self.auth.currentData())
        sf = secret_field(p, a)
        show = {
            "name": True, "proto": True, "host": p != Protocol.S3, "port": p != Protocol.S3,
            "auth": p != Protocol.S3, "user": a not in (Auth.NONE, Auth.AGENT) or p == Protocol.SFTP or p == Protocol.SSH,
            "secret": sf is not None, "keyfile": a == Auth.KEY,
            "domain": p in (Protocol.SMB, Protocol.RDP), "share": p in (Protocol.SMB, Protocol.S3),
            "path": p in (Protocol.SFTP, Protocol.SMB, Protocol.FTP, Protocol.FTPS, Protocol.WEBDAV),
            "endpoint": p == Protocol.S3, "region": p == Protocol.S3, "tls": p == Protocol.WEBDAV,
            # FTP's data connections can't be tunneled; RDP/VNC launch externally. Everything else can chain.
            "chain": p in (Protocol.SFTP, Protocol.SSH, Protocol.SMB, Protocol.WEBDAV, Protocol.S3),
            "tags": True, "fav": True,
        }
        for k, row in self.rows.items():
            self.form.setRowVisible(row, show[k])
        self.form.labelForField(self.chain).setText(
            "Proxy chain" if p in (Protocol.SFTP, Protocol.SSH, Protocol.SMB) else "SOCKS/HTTP proxy")
        if sf:
            self.secret_label.setText(sf[1])
        self.share.parent()  # noqa
        self.form.labelForField(self.share).setText("Bucket (optional)" if p == Protocol.S3 else "Share (optional)")
        self.form.labelForField(self.user).setText("Access key ID" if p == Protocol.S3 else "Username")
        self.port.setSpecialValueText(f"Default ({p.default_port})")
        hints = {
            Auth.NTLM_HASH: "Signs in with an NTLM hash instead of a password (pass-the-hash). Enter the NT hash "
                            "(32 hex characters) or LM:NT. Only use it for accounts and systems you are authorized to access.",
        }
        if p == Protocol.SMB and a == Auth.NONE:
            self.hint.setText("Anonymous / guest access.")
        else:
            self.hint.setText(hints.get(a, ""))
        self.hint.setVisible(bool(self.hint.text()))
        self.test_btn.setEnabled(True)

    def _pick_key(self):
        f, _ = QFileDialog.getOpenFileName(self, "Choose private key", str(__import__("pathlib").Path.home() / ".ssh"))
        if f:
            self.key.setText(f)

    def _quick(self, text):
        c = parse_target(text)
        if not c:
            return
        self.proto.setCurrentIndex(self.proto.findData(c.protocol))
        self._fill_auth(c.proto, c.auth)
        self.host.setText(c.host)
        self.port.setValue(c.port)
        self.user.setText(c.username)
        self.share.setText(c.share)
        self.path.setText(c.path if c.path != "/" else "")
        self.tls.setChecked(c.options.get("tls", True))
        if not self.name.text():
            self.name.setText(c.host)
        self._update_visibility()

    # ---- result ----
    def value(self) -> tuple[Connection, dict]:
        p = Protocol(self.proto.currentData())
        a = Auth(self.auth.currentData())
        opts = {}
        if p == Protocol.S3:
            opts = {"endpoint": self.endpoint.text().strip(), "region": self.region.text().strip()}
        elif p == Protocol.WEBDAV:
            opts = {"tls": self.tls.isChecked(), "base_path": self.path.text().strip() or "/"}
        path = "/" if p == Protocol.WEBDAV else (self.path.text().strip() or "/")
        chain_shown = self.form.isRowVisible(self.rows["chain"])
        chain, hop_secrets = self.chain.value() if chain_shown else ([], {})
        c = Connection(
            id=self._id, name=self.name.text().strip() or self.host.text().strip() or "Untitled", protocol=p.value,
            host=self.host.text().strip(), port=self.port.value(), username=self.user.text().strip(), auth=a.value,
            domain=self.domain.text().strip(), share=self.share.text().strip().strip("/"), path=path,
            key_file=self.key.text().strip() if a == Auth.KEY else "",
            tags=[t.strip() for t in self.tags.text().split(",") if t.strip()], favorite=self.fav.isChecked(),
            options=opts, proxy_chain=chain)
        secrets = dict(self._secrets_all)
        sf = secret_field(p, a)
        if sf:
            secrets[sf[0]] = self.secret.text()
        # keep the main sign-in secret plus every per-hop secret; drop anything else stale
        keep = {sf[0]} if sf else set()
        keep |= set(hop_secrets)
        secrets = {k: v for k, v in secrets.items() if k in keep}
        secrets.update(hop_secrets)
        return c, secrets

    def _accept(self):
        c, _ = self.value()
        if not c.host and c.proto != Protocol.S3:
            self.result.setText("Enter a host name or IP address.")
            return
        self.accept()

    def _test(self):
        c, s = self.value()
        if not c.host and c.proto != Protocol.S3:
            self.result.setText("Enter a host name or IP address first.")
            return
        self.result.setStyleSheet("")
        if not c.proto.browsable:
            try:
                build_command(c)
                self.result.setText(f"✓ A viewer for {c.proto.label} is installed.")
            except LaunchError as e:
                self.result.setText(f"✗ {e}")
            return
        self.result.setText("Testing…")
        self.test_btn.setEnabled(False)

        def work():
            b = open_backend(c, s)
            b.connect()
            try:
                return len(b.listdir(b.home()))
            finally:
                b.close()

        def done(n):
            self.test_btn.setEnabled(True)
            self.result.setText(f"✓ Connected. {n} items in the start folder.")

        def fail(e):
            self.test_btn.setEnabled(True)
            from ..backends.base import UnknownHostKey
            if isinstance(e, UnknownHostKey):
                self.result.setText(f"✓ Server reachable. Its key ({e.fingerprint}) will be confirmed on first connect.")
            else:
                self.result.setText(f"✗ {e}")

        run_async(work, done, fail)

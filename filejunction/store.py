"""Persistent connection list + secret storage.

Connection metadata lives in connections.json and secrets (passwords, NTLM hashes, key
passphrases, S3 secret keys) in a separate secrets.json. On Linux/macOS they go under
$XDG_CONFIG_HOME (or ~/.config); on Windows under %APPDATA%. Both files are created with
owner-only permissions (0600 on POSIX; chmod is a no-op on Windows). Secrets are plain text.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

import re

from .models import Connection

SECRET_FIELDS = ("password", "ntlm_hash", "passphrase", "secret_key")
# Per-hop secrets are stored flat, keyed "hop0_password" / "hop0_passphrase" etc.
_HOP_SECRET = re.compile(r"^hop\d+_(password|passphrase)$")


def is_secret_key(k: str) -> bool:
    return k in SECRET_FIELDS or bool(_HOP_SECRET.match(k))


def config_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming")
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    d = base / "filejunction"
    d.mkdir(parents=True, exist_ok=True)
    return d


class ConnectionStore:
    def __init__(self, path: Path | None = None):
        self.path = Path(path) if path else config_dir() / "connections.json"
        self.secrets_path = self.path.with_name("secrets.json")
        self.connections: list[Connection] = []
        self.load()

    # ---- metadata ----
    def load(self) -> None:
        try:
            data = json.loads(self.path.read_text())
            self.connections = [Connection.from_dict(d) for d in data.get("connections", [])]
        except FileNotFoundError:
            self.connections = []
        except (json.JSONDecodeError, TypeError):
            # keep the broken file around rather than silently losing it
            self.path.rename(self.path.with_suffix(".json.bad"))
            self.connections = []

    def save(self) -> None:
        self._write_private(self.path, json.dumps({"connections": [c.to_dict() for c in self.connections]}, indent=2))

    def upsert(self, conn: Connection) -> None:
        for i, c in enumerate(self.connections):
            if c.id == conn.id:
                self.connections[i] = conn
                break
        else:
            self.connections.append(conn)
        self.save()

    def delete(self, conn_id: str) -> None:
        self.connections = [c for c in self.connections if c.id != conn_id]
        self.set_secrets(conn_id, {})
        self.save()

    def get(self, conn_id: str) -> Connection | None:
        return next((c for c in self.connections if c.id == conn_id), None)

    # ---- secrets ----
    def _read_secrets(self) -> dict:
        try:
            return json.loads(self.secrets_path.read_text())
        except (FileNotFoundError, json.JSONDecodeError):
            return {}

    def _write_private(self, path: Path, text: str) -> None:
        tmp = path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
        tmp.replace(path)

    def get_secrets(self, conn_id: str) -> dict:
        return dict(self._read_secrets().get(conn_id, {}))

    def set_secrets(self, conn_id: str, secrets: dict) -> None:
        secrets = {k: v for k, v in secrets.items() if is_secret_key(k) and v}
        allsec = self._read_secrets()
        if secrets:
            allsec[conn_id] = secrets
        else:
            allsec.pop(conn_id, None)
        self._write_private(self.secrets_path, json.dumps(allsec, indent=2))

    # ---- search ----
    def search(self, query: str) -> list[Connection]:
        from .fuzzy import rank
        return rank(query, self.connections, lambda c: f"{c.name} {c.host} {c.protocol} {' '.join(c.tags)}")

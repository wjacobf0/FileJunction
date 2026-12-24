from __future__ import annotations

import base64
import hashlib
import os
import stat as stmod
from pathlib import Path

import paramiko

from ..models import Auth, Connection, Entry
from ..store import config_dir
from .base import (BackendError, FileBackend, HostKeyChanged, UnknownHostKey, filemode, sort_entries,
                   unix_access)


def fingerprint(key: paramiko.PKey) -> str:
    return "SHA256:" + base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")


def known_hosts_path() -> Path:
    return config_dir() / "known_hosts"


def trust_host_key(host: str, port: int, key_type: str, key_b64: str) -> None:
    hk = paramiko.HostKeys()
    p = known_hosts_path()
    if p.exists():
        hk.load(str(p))
    name = host if port == 22 else f"[{host}]:{port}"
    hk.add(name, key_type, paramiko.PKey.from_type_string(key_type, base64.b64decode(key_b64)))
    hk.save(str(p))


class _Policy(paramiko.MissingHostKeyPolicy):
    def __init__(self, host, port):
        self.host, self.port = host, port

    def missing_host_key(self, client, hostname, key):
        e = UnknownHostKey(self.host, key.get_name(), fingerprint(key))
        e.key_b64 = key.get_base64()
        e.port = self.port
        raise e


def make_ssh_client(conn, secrets: dict, timeout: float = 15, sock=None) -> paramiko.SSHClient:
    """Shared by SFTP, the proxy chain and any other feature that needs an SSH transport.
    `conn` is a Connection or a ProxyHop (both expose host/effective_port/username/auth/key_file).
    `sock` is an already-open socket or channel to reach the host through (used for jump hosts)."""
    host, port = conn.host, conn.effective_port
    c = paramiko.SSHClient()
    try:
        c.load_system_host_keys()
    except OSError:
        pass
    kh = known_hosts_path()
    if kh.exists():
        c.load_host_keys(str(kh))
    c.set_missing_host_key_policy(_Policy(host, port))
    kw = dict(hostname=host, port=port, username=conn.username or None, timeout=timeout,
              banner_timeout=timeout, auth_timeout=timeout, sock=sock)
    auth = Auth(conn.auth)
    if auth == Auth.PASSWORD:
        kw.update(password=secrets.get("password", ""), look_for_keys=False, allow_agent=False)
    elif auth == Auth.KEY:
        kw.update(key_filename=os.path.expanduser(conn.key_file) if conn.key_file else None,
                  passphrase=secrets.get("passphrase") or None,
                  look_for_keys=not conn.key_file, allow_agent=False)
    else:
        kw.update(allow_agent=True, look_for_keys=False)
    try:
        c.connect(**kw)
    except paramiko.BadHostKeyException as e:
        raise HostKeyChanged(host, fingerprint(e.key)) from e
    except paramiko.AuthenticationException as e:
        raise BackendError("Authentication failed. Check the username, password or key.") from e
    except paramiko.PasswordRequiredException as e:
        raise BackendError("This key is encrypted; enter its passphrase in the connection settings.") from e
    except paramiko.SSHException as e:
        raise BackendError(f"SSH error: {e}") from e
    return c


class SFTPBackend(FileBackend):
    def __init__(self, conn: Connection, secrets: dict):
        self.conn, self.secrets = conn, secrets
        self.client = None
        self.sftp: paramiko.SFTPClient | None = None
        self.ident: tuple[int, set[int]] | None = None     # (uid, gids) of the signed-in user, if discoverable
        self._chain_close = None

    def connect(self):
        sock = None
        if self.conn.proxy_chain:
            from ..proxy import open_chain_socket
            sock, self._chain_close = open_chain_socket(
                self.conn.hops, self.secrets, self.conn.host, self.conn.effective_port)
        self.client = make_ssh_client(self.conn, self.secrets, sock=sock)
        self.sftp = self.client.open_sftp()
        self.ident = self._discover_identity()

    def _discover_identity(self):
        """Ask the server who we are so we can tell what the permission bits mean for us. Works on Linux/macOS/BSD
        servers. Windows OpenSSH has no `id`, so access there stays 'unknown' until you press Check my access."""
        try:
            _, out, _ = self.client.exec_command("id -u; id -G", timeout=5)
            lines = out.read().decode().split("\n")
            return int(lines[0]), {int(g) for g in lines[1].split()}
        except Exception:
            return None

    def close(self):
        for o in (self.sftp, self.client):
            try:
                o and o.close()
            except Exception:
                pass
        if self._chain_close:
            try:
                self._chain_close()
            except Exception:
                pass

    def home(self):
        if self.conn.path and self.conn.path != "/":
            return self.conn.path
        try:
            return self.sftp.normalize(".")
        except IOError:
            return "/"

    def listdir(self, path):
        out = []
        for a in self.sftp.listdir_attr(path):
            mode = a.st_mode or 0
            is_dir = stmod.S_ISDIR(mode)
            owner, group = a.st_uid, a.st_gid
            parts = (a.longname or "").split()
            if len(parts) > 4:                       # "-rw-r--r-- 1 alice staff 12 Jan 1 10:00 name": real names
                owner, group = parts[2], parts[3]
            my_uid, my_gids = self.ident or (None, None)
            r, w = unix_access(mode, a.st_uid, a.st_gid, my_uid, my_gids, is_dir)
            out.append(Entry(a.filename, is_dir, a.st_size or 0, a.st_mtime or 0, filemode(mode),
                             str(owner if owner is not None else ""), str(group if group is not None else ""), r, w))
        return sort_entries(out)

    def properties(self, path, is_dir):
        a = self.sftp.stat(path)
        mode = a.st_mode or 0
        rows = [("Mode", f"{filemode(mode)}  ({stmod.S_IMODE(mode):04o})"), ("uid / gid", f"{a.st_uid} / {a.st_gid}")]
        if self.ident:
            rows.append(("You are", f"uid {self.ident[0]}, groups {', '.join(map(str, sorted(self.ident[1])))}"))
        else:
            rows.append(("You are", "unknown (server doesn't answer `id`, e.g. Windows OpenSSH)"))
        rows.append(("Note", "Based on permission bits only; POSIX ACLs and Windows ACLs aren't read over SFTP. "
                             "Use Check my access for a definitive answer."))
        return rows

    def probe_access(self, path, is_dir):
        r = w = False
        try:
            if is_dir:
                self.sftp.listdir(path)
                r = True
                tmp = self.join(path, self.temp_name())
                try:
                    self.sftp.open(tmp, "wx").close()
                    self.sftp.remove(tmp)
                    w = True
                except IOError:
                    pass
            else:
                self.sftp.open(path, "rb").close()
                r = True
                try:
                    self.sftp.open(path, "r+b").close()          # opens for writing without changing anything
                    w = True
                except IOError:
                    pass
        except IOError:
            pass
        return r, w

    def mkdir(self, path): self.sftp.mkdir(path)
    def remove_file(self, path): self.sftp.remove(path)
    def remove_dir(self, path): self.sftp.rmdir(path)
    def rename(self, src, dst): self.sftp.rename(src, dst)

    def download(self, remote, local, progress=None):
        self.sftp.get(remote, local, callback=progress)

    def upload(self, local, remote, progress=None):
        self.sftp.put(local, remote, callback=progress)

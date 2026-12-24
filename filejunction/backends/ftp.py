from __future__ import annotations

import ftplib
import os
import ssl
from datetime import datetime, timezone

from ..models import Auth, Connection, Entry
from .base import BackendError, FileBackend, filemode, sort_entries


class FTPBackend(FileBackend):
    def __init__(self, conn: Connection, secrets: dict):
        self.conn, self.secrets = conn, secrets
        self.ftp: ftplib.FTP | None = None

    def connect(self):
        c = self.conn
        if c.proxy_chain:
            raise BackendError("Proxy chains aren't supported for FTP/FTPS — its separate data "
                               "connections can't be tunneled reliably. Use SFTP through the chain instead.")
        try:
            if c.protocol == "ftps":
                f = ftplib.FTP_TLS(context=ssl.create_default_context(), timeout=20)
            else:
                f = ftplib.FTP(timeout=20)
            f.connect(c.host, c.effective_port)
            if Auth(c.auth) == Auth.NONE:
                f.login()
            else:
                f.login(c.username, self.secrets.get("password", ""))
            if c.protocol == "ftps":
                f.prot_p()
        except ftplib.error_perm as e:
            raise BackendError(f"FTP login failed: {e}") from e
        except (OSError, ftplib.Error, ssl.SSLError) as e:
            raise BackendError(f"FTP connection failed: {e}") from e
        self.ftp = f

    def close(self):
        try:
            self.ftp.quit()
        except Exception:
            try:
                self.ftp.close()
            except Exception:
                pass

    def home(self):
        return self.conn.path if self.conn.path not in ("", "/") else (self.ftp.pwd() or "/")

    def listdir(self, path):
        out = []
        try:
            for name, facts in self.ftp.mlsd(path, facts=["type", "size", "modify", "perm", "unix.mode", "unix.owner",
                                                          "unix.group", "unix.uid", "unix.gid"]):
                t = facts.get("type", "")
                if t in ("cdir", "pdir") or name in (".", ".."):
                    continue
                m = facts.get("modify")
                mt = datetime.strptime(m[:14], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp() if m else 0
                d = t == "dir"
                perm = facts.get("perm", "")
                um = facts.get("unix.mode")
                mode_s = ""
                if um:
                    try:
                        mode_s = filemode(int(um, 8) | (0o040000 if d else 0o100000))
                    except ValueError:
                        pass
                # RFC 3659 'perm' facts: r=read file, l=list dir, w/a=write/append file, c/m=create files/dirs in dir
                r = w = None
                if perm:
                    r = ("l" in perm) if d else ("r" in perm)
                    w = (("c" in perm) or ("m" in perm)) if d else (("w" in perm) or ("a" in perm))
                out.append(Entry(name, d, 0 if d else int(facts.get("size", 0)), mt, mode_s or perm,
                                 facts.get("unix.owner", facts.get("unix.uid", "")),
                                 facts.get("unix.group", facts.get("unix.gid", "")), r, w))
        except ftplib.error_perm:        # server without MLSD: fall back to NLST + SIZE probing
            for name in self.ftp.nlst(path):
                name = os.path.basename(name.rstrip("/"))
                if name in (".", ".."):
                    continue
                full = self.join(path, name)
                try:
                    out.append(Entry(name, False, self.ftp.size(full) or 0))
                except ftplib.error_perm:
                    out.append(Entry(name, True))
        return sort_entries(out)

    def mkdir(self, path): self.ftp.mkd(path)
    def remove_file(self, path): self.ftp.delete(path)
    def remove_dir(self, path): self.ftp.rmd(path)
    def rename(self, src, dst): self.ftp.rename(src, dst)

    def download(self, remote, local, progress=None):
        try:
            self.ftp.voidcmd("TYPE I")
            total = self.ftp.size(remote) or 0
        except ftplib.Error:
            total = 0
        done = 0
        with open(local, "wb") as fh:
            def cb(b):
                nonlocal done
                fh.write(b)
                done += len(b)
                if progress:
                    progress(done, total)
            self.ftp.retrbinary(f"RETR {remote}", cb)

    def upload(self, local, remote, progress=None):
        total, done = os.path.getsize(local), 0
        def cb(b):
            nonlocal done
            done += len(b)
            if progress:
                progress(done, total)
        with open(local, "rb") as fh:
            self.ftp.storbinary(f"STOR {remote}", fh, callback=cb)

    def probe_access(self, path, is_dir):
        r = w = False
        try:
            if is_dir:
                self.ftp.nlst(path)
                r = True
                tmp = self.join(path, self.temp_name())
                try:
                    import io
                    self.ftp.storbinary(f"STOR {tmp}", io.BytesIO(b""))
                    self.ftp.delete(tmp)
                    w = True
                except ftplib.Error:
                    pass
            else:
                self.ftp.voidcmd("TYPE I")
                conn = self.ftp.transfercmd(f"RETR {path}")
                conn.close()
                try:
                    self.ftp.voidresp()
                except ftplib.Error:
                    pass                      # 426 "transfer aborted" is expected: we only wanted to see it start
                r = True
                w = None          # FTP can't test file writes without writing; the server's perm facts (if any) are shown
        except ftplib.Error:
            pass
        try:
            self.ftp.voidcmd("NOOP")
        except Exception:
            pass
        return r, w

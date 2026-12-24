"""In-process test servers so backends are tested against real protocol implementations."""
from __future__ import annotations

import os
import socket
import threading

import paramiko
from paramiko import SFTPAttributes, SFTPHandle, SFTPServer, SFTPServerInterface, ServerInterface
from paramiko.sftp import SFTP_OK


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


# ---------------- SFTP (paramiko) ----------------
class _Handle(SFTPHandle):
    def stat(self):
        return SFTPAttributes.from_stat(os.fstat(self.readfile.fileno() if self.readfile else self.writefile.fileno()))

    def chattr(self, attr):
        return SFTP_OK


class StubSFTP(SFTPServerInterface):
    ROOT = "/"

    def _real(self, p):
        return os.path.join(self.ROOT, p.lstrip("/"))

    def list_folder(self, path):
        out = []
        for n in os.listdir(self._real(path)):
            a = SFTPAttributes.from_stat(os.stat(os.path.join(self._real(path), n)))
            a.filename = n
            out.append(a)
        return out

    def stat(self, path): return SFTPAttributes.from_stat(os.stat(self._real(path)))
    lstat = stat
    def canonicalize(self, path): return "/" + os.path.relpath(self._real(path), self.ROOT).lstrip(".") if path not in (".", "") else "/"
    def mkdir(self, path, attr): os.mkdir(self._real(path)); return SFTP_OK
    def rmdir(self, path): os.rmdir(self._real(path)); return SFTP_OK
    def remove(self, path): os.remove(self._real(path)); return SFTP_OK
    def rename(self, o, n): os.rename(self._real(o), self._real(n)); return SFTP_OK

    def open(self, path, flags, attr):
        real = self._real(path)
        acc = flags & (os.O_RDONLY | os.O_WRONLY | os.O_RDWR)
        mode = "rb" if acc == os.O_RDONLY else ("r+b" if acc == os.O_RDWR else "wb")
        fd = os.open(real, flags | os.O_CREAT if flags & (os.O_WRONLY | os.O_RDWR) else flags, 0o644)
        f = os.fdopen(fd, mode)
        h = _Handle(flags)
        h.filename = real
        if mode == "rb":
            h.readfile = f
        elif mode == "r+b":
            h.readfile = h.writefile = f
        else:
            h.writefile = f
        return h


class _Auth(ServerInterface):
    def check_auth_password(self, u, p):
        return paramiko.AUTH_SUCCESSFUL if (u, p) == ("tester", "s3cret") else paramiko.AUTH_FAILED

    def check_auth_publickey(self, u, key):
        return paramiko.AUTH_SUCCESSFUL if u == "keyuser" else paramiko.AUTH_FAILED

    def get_allowed_auths(self, u): return "password,publickey"
    def check_channel_request(self, kind, chanid): return paramiko.OPEN_SUCCEEDED


class SFTPTestServer:
    def __init__(self, root: str):
        StubSFTP.ROOT = root
        self.host_key = paramiko.RSAKey.generate(2048)
        self.sock = socket.socket()
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(5)
        self.port = self.sock.getsockname()[1]
        self._stop = False
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while not self._stop:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            t = paramiko.Transport(c)
            t.add_server_key(self.host_key)
            t.set_subsystem_handler("sftp", SFTPServer, StubSFTP)
            t.start_server(server=_Auth())

    def stop(self):
        self._stop = True
        self.sock.close()


# ---------------- FTP ----------------
def start_ftp(root: str):
    from pyftpdlib.authorizers import DummyAuthorizer
    from pyftpdlib.handlers import FTPHandler
    from pyftpdlib.servers import ThreadedFTPServer
    a = DummyAuthorizer()
    a.add_user("tester", "s3cret", root, perm="elradfmwMT")
    h = type("H", (FTPHandler,), {"authorizer": a})
    port = free_port()
    srv = ThreadedFTPServer(("127.0.0.1", port), h)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, port


# ---------------- WebDAV ----------------
def start_webdav(root: str):
    from cheroot import wsgi
    from wsgidav.wsgidav_app import WsgiDAVApp
    cfg = {"host": "127.0.0.1", "port": 0, "provider_mapping": {"/": root},
           "simple_dc": {"user_mapping": {"*": {"tester": {"password": "s3cret"}}}},
           "http_authenticator": {"domain_controller": None, "accept_basic": True, "accept_digest": False,
                                  "default_to_digest": False},
           "verbose": 0, "logging": {"enable": False}}
    app = WsgiDAVApp(cfg)
    port = free_port()
    srv = wsgi.Server(("127.0.0.1", port), app)
    threading.Thread(target=srv.safe_start, daemon=True).start()
    return srv, port


# ---------------- SMB (impacket) ----------------
NT_HASH = "8846f7eaee8fb117ad06bdd830b7586c"      # NT hash of "password"
LM_BLANK = "aad3b435b51404eeaad3b435b51404ee"


def start_smb(share_dir: str):
    from impacket import smbserver
    port = free_port()
    srv = smbserver.SimpleSMBServer(listenAddress="127.0.0.1", listenPort=port)
    srv.addShare("DATA", share_dir, "test share")
    srv.setSMB2Support(True)
    srv.addCredential("tester", 1001, LM_BLANK, NT_HASH)
    srv.setSMBChallenge("")
    threading.Thread(target=srv.start, daemon=True).start()
    import time
    time.sleep(1.0)
    return srv, port

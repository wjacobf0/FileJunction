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


# ---------------- SSH jump host (direct-tcpip forwarding), for proxy-chain tests ----------------
def _pump(a, b):
    def copy(src, dst):
        try:
            while True:
                data = src.recv(32768)
                if not data:
                    break
                dst.sendall(data)
        except OSError:
            pass
        finally:
            for s in (a, b):
                try:
                    s.close()
                except Exception:
                    pass
    threading.Thread(target=copy, args=(a, b), daemon=True).start()
    threading.Thread(target=copy, args=(b, a), daemon=True).start()


class _ForwardAuth(ServerInterface):
    def __init__(self):
        self.dests = {}

    def check_auth_password(self, u, p):
        return paramiko.AUTH_SUCCESSFUL if (u, p) == ("jump", "jpw") else paramiko.AUTH_FAILED

    def get_allowed_auths(self, u):
        return "password"

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_direct_tcpip_request(self, chanid, origin, destination):
        self.dests[chanid] = destination
        return paramiko.OPEN_SUCCEEDED


class JumpServer:
    """An SSH server that only authenticates and forwards direct-tcpip channels to their destination,
    so it can stand in for a bastion / jump host in a proxy chain."""
    def __init__(self):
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
            auth = _ForwardAuth()
            try:
                t.start_server(server=auth)
            except Exception:
                continue
            threading.Thread(target=self._forward_loop, args=(t, auth), daemon=True).start()

    def _forward_loop(self, t, auth):
        while t.is_active():
            chan = t.accept(5)
            if chan is None:
                continue
            dest = auth.dests.get(chan.get_id())
            if not dest:
                chan.close()
                continue
            try:
                upstream = socket.create_connection(dest, timeout=10)
            except OSError:
                chan.close()
                continue
            _pump(chan, upstream)

    def stop(self):
        self._stop = True
        self.sock.close()


# ---------------- SOCKS5 proxy (CONNECT), for proxy-chain tests ----------------
class Socks5Server:
    """Minimal SOCKS5 CONNECT proxy. Supports no-auth and username/password (user 'sx' / pass 'spw')."""
    def __init__(self, require_auth: bool = False):
        self.require_auth = require_auth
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
            threading.Thread(target=self._handle, args=(c,), daemon=True).start()

    def _recvn(self, s, n):
        buf = b""
        while len(buf) < n:
            chunk = s.recv(n - len(buf))
            if not chunk:
                raise OSError("short read")
            buf += chunk
        return buf

    def _handle(self, c):
        try:
            ver, nm = self._recvn(c, 2)
            methods = self._recvn(c, nm)
            if self.require_auth:
                if 0x02 not in methods:
                    c.sendall(b"\x05\xff"); c.close(); return
                c.sendall(b"\x05\x02")
                self._recvn(c, 1)                                   # auth version
                ulen = self._recvn(c, 1)[0]; user = self._recvn(c, ulen)
                plen = self._recvn(c, 1)[0]; pwd = self._recvn(c, plen)
                ok = (user, pwd) == (b"sx", b"spw")
                c.sendall(b"\x01" + (b"\x00" if ok else b"\x01"))
                if not ok:
                    c.close(); return
            else:
                c.sendall(b"\x05\x00")
            ver, cmd, _rsv, atyp = self._recvn(c, 4)
            if atyp == 1:
                host = socket.inet_ntoa(self._recvn(c, 4))
            elif atyp == 3:
                ln = self._recvn(c, 1)[0]; host = self._recvn(c, ln).decode()
            else:
                host = socket.inet_ntop(socket.AF_INET6, self._recvn(c, 16))
            port = int.from_bytes(self._recvn(c, 2), "big")
            if cmd != 1:
                c.sendall(b"\x05\x07\x00\x01\x00\x00\x00\x00\x00\x00"); c.close(); return
            try:
                upstream = socket.create_connection((host, port), timeout=10)
            except OSError:
                c.sendall(b"\x05\x05\x00\x01\x00\x00\x00\x00\x00\x00"); c.close(); return
            bnd = upstream.getsockname()
            c.sendall(b"\x05\x00\x00\x01" + socket.inet_aton(bnd[0]) + bnd[1].to_bytes(2, "big"))
            _pump(c, upstream)
        except OSError:
            try:
                c.close()
            except Exception:
                pass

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

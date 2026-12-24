"""Proxy chains: reach a target through an ordered list of hops.

A hop is either an SSH jump host (ProxyJump — paramiko opens a direct-tcpip channel through it) or a
SOCKS5/SOCKS4/HTTP proxy (PySocks relays the TCP connection). SSH hops can be chained freely. A
SOCKS/HTTP hop can only be the first hop, because PySocks can't tunnel through a socket we already hold;
to go further, chain SSH jump hosts after it.

`open_chain_socket` returns a connected, socket-like object (a real socket or a paramiko Channel) that
speaks straight to the target. SFTP hands it to paramiko as `sock=`. Backends that need a host:port
instead of a socket (SMB) point themselves at a local `PortForwarder`.
"""
from __future__ import annotations

import socket
import threading

from .models import HopType, ProxyHop


class ProxyError(Exception):
    """A proxy hop could not be established (shown to the user)."""


def _socks_connect(hop: ProxyHop, dest: tuple[str, int], timeout: float, password: str):
    import socks
    kind = {HopType.SOCKS5.value: socks.SOCKS5, HopType.SOCKS4.value: socks.SOCKS4,
            HopType.HTTP.value: socks.HTTP}[hop.type]
    try:
        return socks.create_connection(
            dest, timeout=timeout,
            proxy_type=kind, proxy_addr=hop.host, proxy_port=hop.effective_port,
            proxy_username=hop.username or None, proxy_password=password or None, proxy_rdns=True)
    except (socks.ProxyError, OSError) as e:
        raise ProxyError(f"{hop.hop_type.label} {hop.host}:{hop.effective_port} failed: {e}") from e


def _ssh_hop_client(hop: ProxyHop, secrets: dict, sock, timeout: float):
    from .backends.base import BackendError
    from .backends.sftp import make_ssh_client      # lazy import avoids a circular import
    try:
        return make_ssh_client(hop, secrets, timeout=timeout, sock=sock)
    except BackendError as e:
        raise ProxyError(f"SSH jump host {hop.host}: {e}") from e


def hop_secret_keys(index: int) -> tuple[str, str]:
    return f"hop{index}_password", f"hop{index}_passphrase"


def open_chain_socket(hops: list[ProxyHop], secrets: dict, dest_host: str, dest_port: int,
                      timeout: float = 15):
    """Build a socket to (dest_host, dest_port) through every hop in order.
    Returns (sock, close) where close() tears down the whole chain. On any failure everything
    opened so far is closed and ProxyError is raised."""
    # nodes[i] is where hop i must deliver us (the next hop, or finally the target).
    nodes = [(h.host, h.effective_port) for h in hops[1:]] + [(dest_host, dest_port)]
    sock = None
    opened: list = []        # paramiko clients / sockets to close, newest last

    def close_all():
        for o in reversed(opened):
            try:
                o.close()
            except Exception:
                pass

    try:
        for i, hop in enumerate(hops):
            target = nodes[i]
            pw_key, pass_key = hop_secret_keys(i)
            if hop.hop_type.is_ssh:
                client = _ssh_hop_client(
                    hop, {"password": secrets.get(pw_key, ""), "passphrase": secrets.get(pass_key, "")},
                    sock, timeout)
                opened.append(client)
                try:
                    chan = client.get_transport().open_channel("direct-tcpip", target, ("127.0.0.1", 0),
                                                               timeout=timeout)
                except Exception as e:
                    raise ProxyError(f"SSH jump host {hop.host} could not reach "
                                     f"{target[0]}:{target[1]}: {e}") from e
                sock = chan
            else:
                if sock is not None:
                    raise ProxyError(f"A {hop.hop_type.label} can only be the first hop in a chain. "
                                     "Put SOCKS/HTTP proxies first and chain SSH jump hosts after them.")
                sock = _socks_connect(hop, target, timeout, secrets.get(pw_key, ""))
                opened.append(sock)
        return sock, close_all
    except Exception:
        close_all()
        raise


class PortForwarder:
    """Listens on 127.0.0.1:<random> and tunnels each accepted connection through the chain to the
    target. Lets backends that take a host:port (SMB) use a proxy chain by connecting locally."""

    def __init__(self, hops: list[ProxyHop], secrets: dict, dest_host: str, dest_port: int,
                 timeout: float = 15):
        self.hops, self.secrets = hops, secrets
        self.dest = (dest_host, dest_port)
        self.timeout = timeout
        self._srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._srv.bind(("127.0.0.1", 0))
        self._srv.listen(8)
        self.port = self._srv.getsockname()[1]
        self._stop = False
        self._closers: list = []
        self._thread = threading.Thread(target=self._serve, daemon=True)
        self._thread.start()

    def _serve(self):
        while not self._stop:
            try:
                client, _ = self._srv.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(client,), daemon=True).start()

    def _handle(self, client):
        try:
            remote, close = open_chain_socket(self.hops, self.secrets, *self.dest, self.timeout)
        except Exception:        # chain failed (unreachable, auth, untrusted key) — drop this connection
            client.close()
            return
        self._closers.append(close)
        self._pump(client, remote)

    @staticmethod
    def _pump(a, b):
        def copy(src, dst):
            try:
                while True:
                    data = src.recv(32768)
                    if not data:
                        break
                    dst.sendall(data) if hasattr(dst, "sendall") else dst.send(data)
            except (OSError, EOFError, Exception):
                pass
            finally:
                for s in (a, b):
                    try:
                        s.close()
                    except Exception:
                        pass
        t = threading.Thread(target=copy, args=(a, b), daemon=True)
        t.start()
        copy(b, a)
        t.join(timeout=1)

    def close(self):
        self._stop = True
        try:
            self._srv.close()
        except Exception:
            pass
        for c in self._closers:
            try:
                c()
            except Exception:
                pass


def socks_proxy_url(hops: list[ProxyHop], secrets: dict) -> str | None:
    """For HTTP-based backends (WebDAV, S3): if the chain is a single SOCKS/HTTP proxy, return a
    proxy URL (socks5h://user:pass@host:port). SSH jump chains aren't expressible this way."""
    if len(hops) != 1 or hops[0].hop_type.is_ssh:
        return None
    h = hops[0]
    scheme = {"socks5": "socks5h", "socks4": "socks4a", "http": "http"}[h.type]
    pw = secrets.get("hop0_password", "")
    auth = ""
    if h.username:
        auth = h.username + (f":{pw}" if pw else "") + "@"
    return f"{scheme}://{auth}{h.host}:{h.effective_port}"

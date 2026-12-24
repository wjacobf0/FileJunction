from __future__ import annotations

import os
import posixpath
from email.utils import parsedate_to_datetime
from urllib.parse import quote, unquote, urlparse
from xml.etree import ElementTree as ET

import requests

from ..models import Auth, Connection, Entry
from .base import BackendError, FileBackend, chunked_copy, sort_entries

NS = {"d": "DAV:"}


class WebDAVBackend(FileBackend):
    def __init__(self, conn: Connection, secrets: dict):
        self.conn, self.secrets = conn, secrets
        scheme = "http" if conn.options.get("tls") is False else "https"
        port = conn.effective_port
        default = 80 if scheme == "http" else 443
        hostport = conn.host if port in (default, 0) else f"{conn.host}:{port}"
        self.base = f"{scheme}://{hostport}"
        self.root = "/" + (conn.options.get("base_path") or "").strip("/")
        self.s = requests.Session()
        if Auth(conn.auth) == Auth.PASSWORD:
            self.s.auth = (conn.username, secrets.get("password", ""))
        if conn.proxy_chain:
            from ..proxy import socks_proxy_url
            url = socks_proxy_url(conn.hops, secrets)
            if not url:
                raise BackendError("WebDAV supports only a single SOCKS5/SOCKS4/HTTP proxy, not SSH jump "
                                   "chains. Put one proxy in the chain, or drop the chain.")
            self.s.proxies = {"http": url, "https": url}

    def _url(self, path):
        full = posixpath.normpath(posixpath.join(self.root, path.lstrip("/")))
        return self.base + quote(full)

    def _check(self, r):
        if r.status_code == 401:
            raise BackendError("WebDAV authentication failed.")
        if r.status_code >= 400:
            raise BackendError(f"WebDAV error {r.status_code}: {r.reason}")
        return r

    def _req(self, method, path, **kw):
        try:
            return self._check(self.s.request(method, self._url(path), timeout=30, **kw))
        except requests.RequestException as e:
            raise BackendError(f"WebDAV connection failed: {e}") from e

    def connect(self):
        self._req("PROPFIND", "/", headers={"Depth": "0"})

    def close(self): self.s.close()

    def listdir(self, path):
        r = self._req("PROPFIND", path, headers={"Depth": "1"})
        here = unquote(urlparse(self._url(path)).path).rstrip("/")
        out = []
        for resp in ET.fromstring(r.content).findall("d:response", NS):
            href = unquote(urlparse(resp.findtext("d:href", "", NS)).path)
            if href.rstrip("/") == here:
                continue
            prop = resp.find("d:propstat/d:prop", NS)
            is_dir = prop is not None and prop.find("d:resourcetype/d:collection", NS) is not None
            size = int(prop.findtext("d:getcontentlength", "0", NS) or 0) if prop is not None else 0
            lm = prop.findtext("d:getlastmodified", "", NS) if prop is not None else ""
            try:
                mt = parsedate_to_datetime(lm).timestamp() if lm else 0
            except (TypeError, ValueError):
                mt = 0
            out.append(Entry(posixpath.basename(href.rstrip("/")), is_dir, 0 if is_dir else size, mt))
        return sort_entries(out)

    def mkdir(self, path): self._req("MKCOL", path)
    def remove_file(self, path): self._req("DELETE", path)
    def remove_dir(self, path): self._req("DELETE", path)
    def remove_tree(self, path): self._req("DELETE", path)
    def rename(self, src, dst): self._req("MOVE", src, headers={"Destination": self._url(dst)})

    def download(self, remote, local, progress=None):
        with self._req("GET", remote, stream=True) as r, open(local, "wb") as fh:
            chunked_copy(r.raw, fh, int(r.headers.get("Content-Length", 0)), progress)

    def upload(self, local, remote, progress=None):
        total = os.path.getsize(local)
        with open(local, "rb") as fh:
            class Reader:
                done = 0
                def __len__(s): return total
                def read(s, n=-1):
                    b = fh.read(n)
                    s.done += len(b)
                    progress and progress(s.done, total)
                    return b
            self._req("PUT", remote, data=Reader())

    def probe_access(self, path, is_dir):
        """Files: the server's OPTIONS answer says whether PUT is allowed. Folders can't say whether you may add
        children (MKCOL/PUT apply to the new child), so create and delete a tiny temporary file."""
        try:
            if is_dir:
                self.listdir(path)
                tmp = self.join(path, self.temp_name())
                try:
                    self._req("PUT", tmp, data=b"")
                    self._req("DELETE", tmp)
                    return True, True
                except BackendError:
                    return True, False
            r = self.s.request("OPTIONS", self._url(path), timeout=30)
            if r.status_code >= 400:
                return False, False
            allow = {m.strip().upper() for m in r.headers.get("Allow", "").split(",")} - {""}
            return ("GET" in allow or not allow), ("PUT" in allow) if allow else None
        except (BackendError, requests.RequestException):
            return False, False

    def properties(self, path, is_dir):
        rows = []
        try:
            body = (b'<?xml version="1.0"?><d:propfind xmlns:d="DAV:" xmlns:oc="http://owncloud.org/ns">'
                    b'<d:prop><d:current-user-privilege-set/><oc:permissions/></d:prop></d:propfind>')
            r = self.s.request("PROPFIND", self._url(path), data=body, headers={"Depth": "0"}, timeout=30)
            root = ET.fromstring(r.content)
            privs = []
            for priv in root.iter("{DAV:}privilege"):
                privs += [c.tag.split("}")[1] for c in priv]
            if privs:
                rows.append(("Your privileges", ", ".join(sorted(set(privs)))))
            oc = next((e.text for e in root.iter("{http://owncloud.org/ns}permissions") if e.text), None)
            if oc:
                rows.append(("Nextcloud/ownCloud flags", oc + "  (W write, D delete, N rename, V move, C create files, K create folders)"))
        except Exception:
            pass
        return rows or [("Note", "This server doesn't report per-user permissions. Use Check my access.")]

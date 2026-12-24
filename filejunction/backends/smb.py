"""SMB via impacket. Supports password auth and NTLM pass-the-hash.

Paths: if the connection names a share, '/' is the root of that share. Otherwise '/' lists the
server's shares and '/<share>/<dir>' addresses into one.
"""
from __future__ import annotations

import re
import socket

from impacket.smb import SessionError as SMB1Error
from impacket.ldap.ldaptypes import SR_SECURITY_DESCRIPTOR
from impacket.smb3structs import (DACL_SECURITY_INFORMATION, FILE_ATTRIBUTE_DIRECTORY, OWNER_SECURITY_INFORMATION,
                                  READ_CONTROL, SMB2_0_INFO_SECURITY)
from impacket.smbconnection import SMBConnection, SessionError

from ..models import Auth, Connection, Entry
from .base import BackendError, FileBackend, TransferCancelled, sort_entries

_HEX32 = re.compile(r"^[0-9a-fA-F]{32}$")


def parse_ntlm_hash(value: str) -> tuple[str, str]:
    """Accepts 'NTHASH' or 'LMHASH:NTHASH' (hex). Returns (lmhash, nthash)."""
    value = (value or "").strip()
    if ":" in value:
        lm, nt = value.split(":", 1)
    else:
        lm, nt = "", value
    lm = lm.strip() or "aad3b435b51404eeaad3b435b51404ee"       # blank LM hash
    nt = nt.strip()
    if not _HEX32.match(lm) or not _HEX32.match(nt):
        raise BackendError("NTLM hash must be 32 hex characters (NT) or LM:NT.")
    return lm.lower(), nt.lower()


ATTRS = [(0x1, "R", "Read-only"), (0x2, "H", "Hidden"), (0x4, "S", "System"), (0x20, "A", "Archive")]
WELL_KNOWN = {"S-1-1-0": "Everyone", "S-1-5-18": "SYSTEM", "S-1-5-11": "Authenticated Users",
              "S-1-5-32-544": "Administrators", "S-1-5-32-545": "Users", "S-1-5-32-546": "Guests",
              "S-1-5-19": "LOCAL SERVICE", "S-1-5-20": "NETWORK SERVICE", "S-1-3-0": "CREATOR OWNER"}


def describe_mask(mask: int) -> str:
    if mask & 0x1F01FF == 0x1F01FF:
        return "Full control"
    if mask & 0x1301BF == 0x1301BF:
        return "Modify"
    if mask & 0x1200A9 == 0x1200A9 and not mask & 0x2:
        return "Read & execute"
    parts = []
    if mask & 0x1:
        parts.append("Read")
    if mask & 0x2 or mask & 0x4:
        parts.append("Write")
    if mask & 0x10000:
        parts.append("Delete")
    if mask & 0x40000:
        parts.append("Change permissions")
    return ", ".join(parts) or f"0x{mask:X}"


def _win(path: str) -> str:
    return path.replace("/", "\\")


class SMBBackend(FileBackend):
    def __init__(self, conn: Connection, secrets: dict):
        self.conn, self.secrets = conn, secrets
        self.smb: SMBConnection | None = None
        self._forward = None

    def connect(self):
        c, s = self.conn, self.secrets
        host, port = c.host, c.effective_port
        if c.proxy_chain:
            # impacket needs a host:port, so tunnel through the chain via a local forwarder.
            from ..proxy import PortForwarder, ProxyError, open_chain_socket
            # Validate the chain once up front so an untrusted host key, bad proxy auth or an
            # unreachable hop surfaces here (and host-key prompts work) instead of as a NetBIOS timeout.
            try:
                probe, probe_close = open_chain_socket(c.hops, self.secrets, c.host, c.effective_port)
                probe_close()
            except ProxyError as e:
                raise BackendError(str(e)) from e
            self._forward = PortForwarder(c.hops, self.secrets, c.host, c.effective_port)
            host, port = "127.0.0.1", self._forward.port
        try:
            # remoteName stays the real host (SMB uses it for the session), but we dial host:port.
            smb = SMBConnection(c.host, host, sess_port=port, timeout=20)
        except (OSError, socket.error) as e:
            raise BackendError(f"Could not reach {c.host}:{c.effective_port} ({e})") from e
        auth = Auth(c.auth)
        try:
            if auth == Auth.NTLM_HASH:
                lm, nt = parse_ntlm_hash(s.get("ntlm_hash", ""))
                smb.login(c.username, "", c.domain, lm, nt)
            elif auth == Auth.NONE:
                smb.login("", "")
            else:
                smb.login(c.username, s.get("password", ""), c.domain)
        except (SessionError, SMB1Error) as e:
            raise BackendError(f"SMB login failed: {e}") from e
        self.smb = smb

    def close(self):
        try:
            self.smb and self.smb.close()
        except Exception:
            pass
        if self._forward:
            self._forward.close()

    def _split(self, path: str) -> tuple[str, str]:
        parts = [p for p in path.split("/") if p]
        if self.conn.share:
            return self.conn.share, "/".join(parts)
        if not parts:
            return "", ""
        return parts[0], "/".join(parts[1:])

    def _wrap(self, fn, *a):
        try:
            return fn(*a)
        except TransferCancelled:
            raise
        except (SessionError, SMB1Error) as e:
            raise BackendError(f"SMB error: {e}") from e

    def listdir(self, path):
        share, rel = self._split(path)
        if not share:
            shares = self._wrap(self.smb.listShares)
            out = [Entry(sh["shi1_netname"][:-1], True) for sh in shares
                   if not sh["shi1_netname"].startswith("IPC") and not sh["shi1_netname"].endswith("$\x00")]
            return sort_entries(out)
        items = self._wrap(self.smb.listPath, share, _win("/" + rel + "/*" if rel else "/*"))
        out = []
        for it in items:
            n = it.get_longname()
            if n in (".", ".."):
                continue
            attrs = it.get_attributes()
            d = bool(attrs & FILE_ATTRIBUTE_DIRECTORY)
            flags = " ".join(letter for bit, letter, _ in ATTRS if attrs & bit)
            # Windows ACLs can't be evaluated from a listing; only a read-only attribute is a known "no".
            out.append(Entry(n, d, 0 if d else it.get_filesize(), it.get_mtime_epoch(), flags,
                             can_write=False if (attrs & 0x1 and not d) else None,
                             hidden=bool(attrs & 0x2 or attrs & 0x4)))
        return sort_entries(out)

    def _p(self, path):
        share, rel = self._split(path)
        if not share or not rel:
            raise BackendError("Choose a location inside a share first.")
        return share, _win(rel)

    def mkdir(self, path): self._wrap(self.smb.createDirectory, *self._p(path))
    def remove_file(self, path): self._wrap(self.smb.deleteFile, *self._p(path))
    def remove_dir(self, path): self._wrap(self.smb.deleteDirectory, *self._p(path))

    def rename(self, src, dst):
        s, a = self._p(src)
        _, b = self._p(dst)
        self._wrap(self.smb.rename, s, a, b)

    def download(self, remote, local, progress=None):
        share, rel = self._p(remote)
        total = self._wrap(self.smb.listPath, share, rel)[0].get_filesize()
        done = 0
        with open(local, "wb") as fh:
            def cb(data):
                nonlocal done
                fh.write(data)
                done += len(data)
                if progress:
                    progress(done, total)
            self._wrap(self.smb.getFile, share, rel, cb)

    def upload(self, local, remote, progress=None):
        import os
        share, rel = self._p(remote)
        total, done = os.path.getsize(local), 0
        with open(local, "rb") as fh:
            def cb(size):
                nonlocal done
                data = fh.read(size)
                done += len(data)
                if progress:
                    progress(done, total)
                return data
            self._wrap(self.smb.putFile, share, rel, cb)

    # ---- permissions ----
    def _open_tree(self, path):
        share, rel = self._split(path)
        return share, _win(rel), self.smb.connectTree(share)

    def probe_access(self, path, is_dir):
        """Ask the server directly. Files: open with read, then write access (no data is touched).
        Folders: list them, then create and delete a tiny temporary file."""
        share, rel = self._split(path)
        if not share:
            return True, False
        if is_dir:
            try:
                self._wrap(self.smb.listPath, share, _win("/" + rel + "/*" if rel else "/*"))
                r = True
            except BackendError:
                return False, False
            tmp = _win("/" + rel + "/" + self.temp_name() if rel else "/" + self.temp_name())
            try:
                self.smb.putFile(share, tmp, lambda size: b"")
                self.smb.deleteFile(share, tmp)
                return r, True
            except (SessionError, SMB1Error):
                return r, False
        tid = self.smb.connectTree(share)
        try:
            def can(access):
                try:
                    fid = self.smb.openFile(tid, _win(rel), desiredAccess=access, shareMode=7,
                                            creationOption=0x40, creationDisposition=1)
                    self.smb.closeFile(tid, fid)
                    return True
                except (SessionError, SMB1Error):
                    return False
            return can(0x1), can(0x2)         # FILE_READ_DATA, FILE_WRITE_DATA
        finally:
            try:
                self.smb.disconnectTree(tid)
            except Exception:
                pass

    def properties(self, path, is_dir):
        share, rel = self._split(path)
        rows = []
        if not share or not rel:
            return [("Note", "Share root: open the share to see item permissions.")]
        try:
            tid = self.smb.connectTree(share)
            try:
                fid = self.smb.openFile(tid, _win(rel), desiredAccess=READ_CONTROL, shareMode=7,
                                        creationOption=1 if is_dir else 0x40, creationDisposition=1)
                try:
                    raw = self.smb.getSMBServer().queryInfo(
                        tid, fid, infoType=SMB2_0_INFO_SECURITY, fileInfoClass=0,
                        additionalInformation=OWNER_SECURITY_INFORMATION | DACL_SECURITY_INFORMATION)
                finally:
                    self.smb.closeFile(tid, fid)
            finally:
                self.smb.disconnectTree(tid)
            sd = SR_SECURITY_DESCRIPTOR(data=raw)
            sid = lambda x: (lambda t: f"{WELL_KNOWN[t]} ({t})" if t in WELL_KNOWN else t)(x.formatCanonical())
            rows.append(("Owner", sid(sd["OwnerSid"]) if sd["OwnerSid"] else "unknown"))
            if sd["Dacl"] is not None:
                for ace in sd["Dacl"].aces:
                    kind = {0: "Allow", 1: "Deny"}.get(ace["AceType"], f"type {ace['AceType']}")
                    rows.append((f"{kind}", f"{sid(ace['Ace']['Sid'])}: {describe_mask(ace['Ace']['Mask']['Mask'])}"))
        except Exception as e:                                           # server may not expose ACLs
            rows.append(("ACL", f"Unavailable ({e})"))
        rows.append(("Note", "Attribute letters: R read-only, H hidden, S system, A archive. SIDs aren't translated "
                             "to account names. Use Check my access for your actual rights."))
        return rows

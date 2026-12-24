"""Data models shared by the backends, the store and the UI."""
from __future__ import annotations

import uuid
from dataclasses import asdict, dataclass, field
from enum import Enum


class Protocol(str, Enum):
    SFTP = "sftp"
    SSH = "ssh"          # terminal session (launched externally)
    SMB = "smb"
    FTP = "ftp"
    FTPS = "ftps"
    WEBDAV = "webdav"
    S3 = "s3"
    RDP = "rdp"          # launched externally
    VNC = "vnc"          # launched externally

    @property
    def label(self) -> str:
        return {
            "sftp": "SFTP", "ssh": "SSH Terminal", "smb": "SMB / Windows Share",
            "ftp": "FTP", "ftps": "FTPS", "webdav": "WebDAV", "s3": "S3 / Object Storage",
            "rdp": "Remote Desktop (RDP)", "vnc": "VNC",
        }[self.value]

    @property
    def browsable(self) -> bool:
        return self in BROWSABLE

    @property
    def default_port(self) -> int:
        return {"sftp": 22, "ssh": 22, "smb": 445, "ftp": 21, "ftps": 21,
                "webdav": 443, "s3": 443, "rdp": 3389, "vnc": 5900}[self.value]


BROWSABLE = {Protocol.SFTP, Protocol.SMB, Protocol.FTP, Protocol.FTPS, Protocol.WEBDAV, Protocol.S3}


class Auth(str, Enum):
    PASSWORD = "password"
    KEY = "key"
    AGENT = "agent"
    NTLM_HASH = "ntlm_hash"     # SMB pass-the-hash
    NONE = "none"

    @property
    def label(self) -> str:
        return {"password": "Password", "key": "SSH key file", "agent": "SSH agent",
                "ntlm_hash": "NTLM hash", "none": "Anonymous / none"}[self.value]


AUTH_BY_PROTOCOL = {
    Protocol.SFTP: [Auth.KEY, Auth.PASSWORD, Auth.AGENT],
    Protocol.SSH: [Auth.KEY, Auth.PASSWORD, Auth.AGENT],
    Protocol.SMB: [Auth.PASSWORD, Auth.NTLM_HASH, Auth.NONE],
    Protocol.FTP: [Auth.PASSWORD, Auth.NONE],
    Protocol.FTPS: [Auth.PASSWORD, Auth.NONE],
    Protocol.WEBDAV: [Auth.PASSWORD, Auth.NONE],
    Protocol.S3: [Auth.PASSWORD],          # access key id + secret key
    Protocol.RDP: [Auth.PASSWORD],
    Protocol.VNC: [Auth.PASSWORD, Auth.NONE],
}


class HopType(str, Enum):
    SSH = "ssh"            # SSH jump host (ProxyJump): tunnels via a direct-tcpip channel
    SOCKS5 = "socks5"
    SOCKS4 = "socks4"
    HTTP = "http"          # HTTP CONNECT proxy

    @property
    def label(self) -> str:
        return {"ssh": "SSH jump host", "socks5": "SOCKS5 proxy", "socks4": "SOCKS4 proxy",
                "http": "HTTP CONNECT proxy"}[self.value]

    @property
    def is_ssh(self) -> bool:
        return self is HopType.SSH

    @property
    def default_port(self) -> int:
        return {"ssh": 22, "socks5": 1080, "socks4": 1080, "http": 8080}[self.value]


@dataclass
class ProxyHop:
    """One hop in a proxy chain. SSH hops jump through a bastion; SOCKS/HTTP hops relay TCP.
    The connection is built hop by hop, in list order, then on to the final target."""
    type: str = HopType.SSH.value
    host: str = ""
    port: int = 0
    username: str = ""
    auth: str = Auth.KEY.value       # SSH hops only; SOCKS/HTTP use username + optional password
    key_file: str = ""

    @property
    def hop_type(self) -> HopType:
        return HopType(self.type)

    @property
    def effective_port(self) -> int:
        return self.port or self.hop_type.default_port

    def label(self) -> str:
        who = f"{self.username}@" if self.username else ""
        tag = {"ssh": "ssh", "socks5": "socks5", "socks4": "socks4", "http": "http"}[self.type]
        return f"{tag}://{who}{self.host}:{self.effective_port}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "ProxyHop":
        return cls(**{k: v for k, v in d.items() if k in cls.__dataclass_fields__})


@dataclass
class Connection:
    name: str = ""
    protocol: str = Protocol.SFTP.value
    host: str = ""
    port: int = 0
    username: str = ""
    auth: str = Auth.PASSWORD.value
    domain: str = ""            # SMB / RDP domain
    share: str = ""             # SMB share (blank = browse all shares)
    path: str = "/"             # starting directory / S3 bucket prefix
    key_file: str = ""
    tags: list[str] = field(default_factory=list)
    favorite: bool = False
    options: dict = field(default_factory=dict)   # e.g. {"tls": True, "region": "..", "endpoint": ".."}
    proxy_chain: list = field(default_factory=list)   # ordered list of ProxyHop dicts
    id: str = field(default_factory=lambda: uuid.uuid4().hex)

    @property
    def proto(self) -> Protocol:
        return Protocol(self.protocol)

    @property
    def hops(self) -> list[ProxyHop]:
        return [ProxyHop.from_dict(h) for h in self.proxy_chain]

    @property
    def effective_port(self) -> int:
        return self.port or self.proto.default_port

    def display_target(self) -> str:
        p = self.proto
        if p == Protocol.S3:
            return self.options.get("endpoint") or "AWS S3"
        who = f"{self.username}@" if self.username else ""
        return f"{who}{self.host}"

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Connection":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class Entry:
    name: str
    is_dir: bool
    size: int = 0
    mtime: float = 0.0
    perms: str = ""                  # Linux: "drwxr-xr-x"; Windows: attribute letters, e.g. "R H A"
    owner: str = ""
    group: str = ""
    can_read: bool | None = None     # effective access for the signed-in user; None = unknown
    can_write: bool | None = None    # files: edit contents. folders: add/remove items
    hidden: bool = False

    @property
    def access_text(self) -> str:
        r, w = self.can_read, self.can_write
        if r is None and w is None:
            return ""
        if r is False:
            return "No access"
        if w is False:
            return "Read only"
        if r and w:
            return "Read · Edit"
        return "Edit" if w else "Read"

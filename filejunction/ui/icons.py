from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPixmap

COLORS = {"sftp": "#2e7d32", "ssh": "#37474f", "smb": "#1565c0", "ftp": "#ef6c00", "ftps": "#e65100",
          "webdav": "#6a1b9a", "s3": "#c62828", "rdp": "#00838f", "vnc": "#4527a0", "local": "#546e7a"}
LABEL = {"sftp": "SFTP", "ssh": "SSH", "smb": "SMB", "ftp": "FTP", "ftps": "FTPS", "webdav": "DAV",
         "s3": "S3", "rdp": "RDP", "vnc": "VNC", "local": "PC"}
_cache: dict = {}


def proto_icon(proto: str, size: int = 22) -> QIcon:
    key = (proto, size)
    if key not in _cache:
        pm = QPixmap(size * 2, size * 2)
        pm.fill(Qt.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.Antialiasing)
        p.setBrush(QColor(COLORS.get(proto, "#555")))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(0, size * 0.3, size * 2, size * 1.4), size * 0.35, size * 0.35)
        f = QFont()
        f.setBold(True)
        f.setPixelSize(int(size * 0.62))
        p.setFont(f)
        p.setPen(Qt.white)
        p.drawText(QRectF(0, size * 0.3, size * 2, size * 1.4), Qt.AlignCenter, LABEL.get(proto, proto[:3].upper()))
        p.end()
        _cache[key] = QIcon(pm)
    return _cache[key]

# -*- mode: python ; coding: utf-8 -*-
# Build a single-file executable (Linux or Windows):  pyinstaller FileJunction.spec
# Output: dist/FileJunction  (Linux)  or  dist/FileJunction.exe  (Windows).
from PyInstaller.utils.hooks import collect_all, collect_submodules

datas, binaries, hiddenimports = [], [], []
# botocore/boto3 ship data files (endpoints, service models); impacket imports many submodules dynamically.
for pkg in ("botocore", "boto3"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hiddenimports += h
hiddenimports += collect_submodules("impacket")
hiddenimports += ["socks", "sockshandler"]        # PySocks, imported lazily for proxy chains

a = Analysis(
    ["pyi_entry.py"],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    # Qt modules we don't use: dropping them keeps the binary smaller and avoids pulling in QML/WebEngine.
    excludes=["PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "PySide6.QtWebEngineWidgets",
              "PySide6.Qt3DCore", "PySide6.QtCharts", "PySide6.QtMultimedia", "PySide6.QtPdf", "tkinter"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, a.binaries, a.datas, [],
    name="FileJunction",            # PyInstaller appends .exe on Windows
    debug=False, strip=False, upx=False, console=False,
    disable_windowed_traceback=False,
)

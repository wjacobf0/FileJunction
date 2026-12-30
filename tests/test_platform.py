"""Cross-platform behaviour: the Windows code paths are forced so they're verified on Linux too."""
import os

import pytest

from filejunction.models import Connection, ProxyHop


def test_config_dir_windows_selects_appdata(monkeypatch):
    # pathlib can't build a WindowsPath on Linux, so check the branch picks %APPDATA% without
    # instantiating a Path (the actual Path build is exercised on real Windows).
    import filejunction.store as store
    seen = {}
    monkeypatch.setattr(os, "name", "nt")
    monkeypatch.setenv("APPDATA", r"C:\Users\me\AppData\Roaming")

    class FakePath:
        def __init__(self, p): self.p = str(p)
        def __truediv__(self, o): return FakePath(self.p.rstrip("/\\") + "\\" + str(o))
        def mkdir(self, **k): seen["made"] = self.p
    monkeypatch.setattr(store, "Path", FakePath)
    d = store.config_dir()
    assert d.p == r"C:\Users\me\AppData\Roaming\filejunction"


def test_config_dir_posix(tmp_path, monkeypatch):
    from filejunction import store
    monkeypatch.setattr(os, "name", "posix")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "cfg"))
    assert store.config_dir() == tmp_path / "cfg" / "filejunction"


def test_local_owner_blank_without_pwd(tmp_path, monkeypatch):
    """On Windows pwd/grp don't exist; owner/group come back blank instead of crashing."""
    from filejunction.backends import local
    monkeypatch.setattr(local, "pwd", None)
    monkeypatch.setattr(local, "grp", None)
    local._user.cache_clear()
    local._group.cache_clear()
    (tmp_path / "f.txt").write_text("x")
    e = {x.name: x for x in local.LocalBackend().listdir(str(tmp_path))}["f.txt"]
    assert e.owner == "" and e.group == ""
    assert e.can_read is True              # access checks still work
    local._user.cache_clear()
    local._group.cache_clear()


def test_ssh_launcher_windows(monkeypatch):
    from filejunction import launchers
    monkeypatch.setattr(launchers, "_IS_WIN", True)
    conn = Connection(protocol="ssh", host="target", username="me", proxy_chain=[
        ProxyHop(type="socks5", host="sockshost", port=1080).to_dict(),
        ProxyHop(type="ssh", host="bastion", port=2222, username="jumpuser").to_dict()])
    cmd = " ".join(launchers.ssh_command(conn))
    assert "-J jumpuser@bastion:2222" in cmd
    assert "ProxyCommand=ncat --proxy sockshost:1080 --proxy-type socks5" in cmd
    assert cmd.endswith("me@target")


def test_rdp_launcher_windows(monkeypatch):
    from filejunction import launchers
    monkeypatch.setattr(launchers, "_IS_WIN", True)
    conn = Connection(protocol="rdp", host="winbox", port=3389, username="admin", domain="CORP")
    assert launchers.rdp_command(conn) == ["mstsc", "/v:winbox:3389"]


def test_build_command_windows_terminal(monkeypatch):
    from filejunction import launchers
    monkeypatch.setattr(launchers, "_IS_WIN", True)
    monkeypatch.setattr(launchers.shutil, "which", lambda n: None)   # no Windows Terminal
    conn = Connection(protocol="ssh", host="h", username="u")
    cmd = launchers.build_command(conn)
    assert cmd[:4] == ["cmd", "/c", "start", ""] and cmd[-1] == "u@h"


def test_vnc_launcher_windows_needs_viewer(monkeypatch):
    from filejunction import launchers
    monkeypatch.setattr(launchers, "_IS_WIN", True)
    monkeypatch.setattr(launchers.shutil, "which", lambda n: None)
    with pytest.raises(launchers.LaunchError, match="VNC viewer"):
        launchers.vnc_command(Connection(protocol="vnc", host="h"))

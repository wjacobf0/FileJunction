import os
import stat

import pytest

from filejunction.backends import LocalBackend
from filejunction.backends.base import unix_access
from .test_backends import env  # noqa: F401  (shared fixture: real servers over one directory)


def test_unix_access_rules():
    f = 0o640
    assert unix_access(f, 1000, 50, 1000, {50}, False) == (True, True)      # owner
    assert unix_access(f, 1, 50, 1000, {50, 7}, False) == (True, False)     # group: read only
    assert unix_access(f, 1, 51, 1000, {50}, False) == (False, False)       # other: nothing
    assert unix_access(0o755, 1, 1, 0, set(), True) == (True, True)         # root
    assert unix_access(0o755, 1000, 1, 1000, set(), True) == (True, True)
    assert unix_access(0o666, 1, 1, 1000, set(), True) == (True, False)     # folder write needs x too
    assert unix_access(f, 1, 1, None, None, False) == (None, None)          # identity unknown -> unknown


def test_local_permissions(tmp_path):
    (tmp_path / "ro.txt").write_text("x")
    os.chmod(tmp_path / "ro.txt", 0o444)
    (tmp_path / "rw.txt").write_text("x")
    es = {e.name: e for e in LocalBackend().listdir(str(tmp_path))}
    assert es["rw.txt"].perms.startswith("-rw") and es["rw.txt"].owner
    if os.geteuid() != 0:                        # root can write anything
        assert es["ro.txt"].access_text == "Read only"
        assert es["rw.txt"].access_text == "Read · Edit"


def test_sftp_permissions(env):
    root, backends = env
    (root / "perm_dir").mkdir(exist_ok=True)
    f = root / "perm_dir" / "script.sh"
    f.write_text("#!/bin/sh")
    os.chmod(f, 0o750)
    b = backends["sftp"][0]()
    b.connect()
    try:
        e = {x.name: x for x in b.listdir("/perm_dir")}["script.sh"]
        assert e.perms == "-rwxr-x---"
        assert e.owner and e.group
        # test server can't answer `id`, so access is honestly unknown until probed
        assert b.ident is None and e.access_text == ""
        # with a known identity (as on a real Linux server) the bits are interpreted for that user
        st = f.stat()
        b.ident = (st.st_uid, {st.st_gid})
        assert {x.name: x for x in b.listdir("/perm_dir")}["script.sh"].access_text == "Read · Edit"
        b.ident = (4242, {4242})
        assert {x.name: x for x in b.listdir("/perm_dir")}["script.sh"].access_text == "No access"
        # live probe asks the server for real, without modifying the file
        before = f.stat().st_mtime_ns, f.read_text()
        assert b.probe_access("/perm_dir/script.sh", False) == (True, True)
        assert (f.stat().st_mtime_ns, f.read_text()) == before
        assert b.probe_access("/perm_dir", True) == (True, True)
        assert list((root / "perm_dir").iterdir()) == [f]          # temp probe file was cleaned up
        rows = dict(b.properties("/perm_dir/script.sh", False))
        assert "0750" in rows["Mode"]
    finally:
        b.close()


def test_smb_permissions(env):
    root, backends = env
    (root / "smb_perm").mkdir(exist_ok=True)
    (root / "smb_perm" / "doc.txt").write_text("hello")
    b = backends["smb-hash"][0]()
    b.connect()
    try:
        e = {x.name: x for x in b.listdir("/smb_perm")}["doc.txt"]
        assert e.is_dir is False and e.can_write is None            # ACLs aren't guessable from a listing
        assert b.probe_access("/smb_perm/doc.txt", False) == (True, True)
        assert b.probe_access("/smb_perm", True) == (True, True)
        assert b.probe_access("/smb_perm/missing.txt", False) == (False, False)
        assert (root / "smb_perm" / "doc.txt").read_text() == "hello"
        rows = b.properties("/smb_perm/doc.txt", False)             # ACL query is best-effort per server
        assert rows and any(k in ("Owner", "ACL") for k, _ in rows)
    finally:
        b.close()


def test_smb_attribute_letters_and_hidden(env):
    from filejunction.backends.smb import ATTRS
    assert [l for _, l, _ in ATTRS] == ["R", "H", "S", "A"]


def test_ftp_permission_facts(env):
    root, backends = env
    (root / "ftp_perm").mkdir(exist_ok=True)
    (root / "ftp_perm" / "a.txt").write_text("x")
    b = backends["ftp"][0]()
    b.connect()
    try:
        es = {x.name: x for x in b.listdir("/ftp_perm")}
        assert es["a.txt"].can_read is True and es["a.txt"].can_write is True
        assert es["a.txt"].perms                                       # mode or perm letters shown
        assert b.probe_access("/ftp_perm", True) == (True, True)
        assert b.probe_access("/ftp_perm/a.txt", False)[0] is True
        assert b.probe_access("/ftp_perm/nope.txt", False)[0] is False
    finally:
        b.close()


def test_webdav_probe(env):
    root, backends = env
    b = backends["webdav"][0]()
    b.connect()
    try:
        (root / "dav_perm.txt").write_text("x")
        assert b.probe_access("/", True) == (True, True)
        assert b.probe_access("/dav_perm.txt", False) == (True, True)
        assert [p.name for p in root.iterdir() if p.name.startswith(".filejunction-probe")] == []   # temp file removed
        assert b.properties("/", True)                                 # never raises
    finally:
        b.close()


def test_properties_dialog(env):
    import time
    from PySide6.QtCore import QCoreApplication
    from PySide6.QtWidgets import QApplication
    from filejunction.ui.file_pane import FilePane, PropertiesDialog
    app = QApplication.instance() or QApplication([])
    root, _ = env
    d = root / "dlg"
    d.mkdir(exist_ok=True)
    (d / "f.txt").write_text("x")
    pane = FilePane()
    pane.navigate(str(d), push=False)
    end = time.time() + 5
    while not pane.model.entries and time.time() < end:
        QCoreApplication.processEvents(); time.sleep(0.02)
    dlg = PropertiesDialog(pane, pane.model.entries[0], str(d / "f.txt"))
    dlg._probe()
    end = time.time() + 5
    while "Checking" in dlg.access.text() and time.time() < end:
        QCoreApplication.processEvents(); time.sleep(0.02)
    assert "Can read" in dlg.access.text() and "Can edit" in dlg.access.text()

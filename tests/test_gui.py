import time

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication

from filejunction.models import Connection
from filejunction.store import ConnectionStore
from . import servers as srv


@pytest.fixture(scope="module")
def app():
    return QApplication.instance() or QApplication([])


def wait(cond, timeout=8):
    end = time.time() + timeout
    while time.time() < end:
        QCoreApplication.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def test_end_to_end(app, tmp_path):
    from filejunction.ui.main_window import MainWindow
    root = tmp_path / "ftproot"
    root.mkdir()
    (root / "report.txt").write_text("quarterly numbers")
    (root / "docs").mkdir()
    local = tmp_path / "local"
    local.mkdir()
    ftp, port = srv.start_ftp(str(root))
    store = ConnectionStore(tmp_path / "c.json")
    c = Connection(name="Office FTP", protocol="ftp", host="127.0.0.1", port=port, username="tester", tags=["work"])
    store.upsert(c)
    store.set_secrets(c.id, {"password": "s3cret"})

    w = MainWindow(store)
    w.show()
    # sidebar shows the connection under its tag; search finds it
    w.sidebar.search.setText("ofc")
    assert w.sidebar.tree.topLevelItemCount() == 1
    w.sidebar.search.clear()

    left, right = w.panes
    left.navigate(str(local), push=False)
    wait(lambda: left.cwd == str(local))
    w.open_connection(c, 1)
    assert wait(lambda: right.state.text() == "Connected")
    assert {e.name for e in right.model.entries} == {"report.txt", "docs"}

    # select report.txt in the remote pane and copy it to the local pane via F5-equivalent
    w._set_active(right)
    row = [e.name for e in right.model.entries].index("report.txt")
    right.view.selectRow(row)
    w.copy_selection()
    assert wait(lambda: (local / "report.txt").exists() and "Done" in (w.queue.item(0, 2).text()))
    assert (local / "report.txt").read_text() == "quarterly numbers"

    # drag-and-drop path: local -> remote subfolder "docs"
    (local / "notes.md").write_text("# hi")
    left.refresh()
    assert wait(lambda: "notes.md" in [e.name for e in left.model.entries])
    payload = {"pane": id(left), "dir": str(local), "items": [["notes.md", False, 4]]}
    right._on_drop(payload, "docs")
    assert wait(lambda: (root / "docs" / "notes.md").exists())

    # bad credentials surface as a readable message, not a crash
    store.set_secrets(c.id, {"password": "wrong"})
    w.open_connection(c, 1)
    assert wait(lambda: right.state.text() == "Not connected", 20), (right.state.text(), right.message.text())
    assert "login failed" in right.message.text().lower()

    # screenshot for visual review
    store.set_secrets(c.id, {"password": "s3cret"})
    w.open_connection(c, 1)
    wait(lambda: right.state.text() == "Connected")
    w.resize(1360, 820)
    app.processEvents()
    w.grab().save("/tmp/filejunction_main.png")


def test_editor_hash_flow(app, tmp_path):
    from filejunction.ui.editor import ConnectionEditor
    d = ConnectionEditor(None)
    d.quick.setText(r"\\nas\media")
    assert d.proto.currentData() == "smb" and d.host.text() == "nas" and d.share.text() == "media"
    d.auth.setCurrentIndex(d.auth.findData("ntlm_hash"))
    d.secret.setText("8846f7eaee8fb117ad06bdd830b7586c")
    conn, secrets = d.value()
    assert conn.auth == "ntlm_hash" and secrets == {"ntlm_hash": "8846f7eaee8fb117ad06bdd830b7586c"}
    d.auth.setCurrentIndex(d.auth.findData("password"))
    d.secret.setText("pw")
    _, secrets = d.value()
    assert secrets == {"password": "pw"}          # old hash isn't carried along
    d.show(); app.processEvents()
    d.grab().save("/tmp/filejunction_editor.png")


def test_palette(app, tmp_path):
    from filejunction.ui.palette import CommandPalette
    cs = [Connection(name="Home NAS", protocol="smb", host="nas.lan"), Connection(name="Web box", protocol="sftp", host="w.io")]
    p = CommandPalette(None, cs, [("New connection…", lambda: None)])
    p.edit.setText("nas")
    assert p.list.item(0).data(Qt.UserRole)[1].name == "Home NAS"

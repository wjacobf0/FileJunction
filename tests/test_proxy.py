"""Proxy chains, tested against real in-process jump hosts and a SOCKS5 server."""
import os

import pytest

from filejunction.backends import open_backend
from filejunction.backends.base import BackendError
from filejunction.launchers import ssh_command
from filejunction.models import Connection, ProxyHop
from filejunction.proxy import ProxyError, open_chain_socket, socks_proxy_url
from . import servers as srv


@pytest.fixture
def target(tmp_path):
    """A real SFTP server as the final destination."""
    root = tmp_path / "root"
    root.mkdir()
    (root / "secret.txt").write_text("through the chain")
    s = srv.SFTPTestServer(str(root))
    from filejunction.backends import sftp as sftp_mod
    kh = tmp_path / "known_hosts"
    sftp_mod.known_hosts_path = lambda: kh
    sftp_mod.trust_host_key("127.0.0.1", s.port, "ssh-rsa", s.host_key.get_base64())
    return root, s, sftp_mod, kh


def _trust(sftp_mod, port, key_b64):
    sftp_mod.trust_host_key("127.0.0.1", port, "ssh-rsa", key_b64)


def _sftp_conn(port, hops):
    return Connection(protocol="sftp", host="127.0.0.1", port=port, username="tester", auth="password",
                      proxy_chain=[h.to_dict() for h in hops])


def test_single_ssh_jump(target):
    root, s, sftp_mod, kh = target
    jump = srv.JumpServer()
    _trust(sftp_mod, jump.port, jump.host_key.get_base64())
    hops = [ProxyHop(type="ssh", host="127.0.0.1", port=jump.port, username="jump", auth="password")]
    conn = _sftp_conn(s.port, hops)
    b = open_backend(conn, {"password": "s3cret", "hop0_password": "jpw"})
    b.connect()
    try:
        assert "secret.txt" in [e.name for e in b.listdir("/")]
    finally:
        b.close()
    jump.stop()


def test_two_hop_ssh_chain(target):
    root, s, sftp_mod, kh = target
    j1, j2 = srv.JumpServer(), srv.JumpServer()
    _trust(sftp_mod, j1.port, j1.host_key.get_base64())
    _trust(sftp_mod, j2.port, j2.host_key.get_base64())
    hops = [ProxyHop(type="ssh", host="127.0.0.1", port=j1.port, username="jump", auth="password"),
            ProxyHop(type="ssh", host="127.0.0.1", port=j2.port, username="jump", auth="password")]
    conn = _sftp_conn(s.port, hops)
    b = open_backend(conn, {"password": "s3cret", "hop0_password": "jpw", "hop1_password": "jpw"})
    b.connect()
    try:
        assert b.listdir("/")[0].name == "secret.txt"
        # prove data flows end to end
        dl = root.parent / "out.txt"
        b.download("/secret.txt", str(dl))
        assert dl.read_text() == "through the chain"
    finally:
        b.close()
    j1.stop(); j2.stop()


def test_socks5_proxy(target):
    root, s, sftp_mod, kh = target
    sx = srv.Socks5Server(require_auth=False)
    hops = [ProxyHop(type="socks5", host="127.0.0.1", port=sx.port)]
    conn = _sftp_conn(s.port, hops)
    b = open_backend(conn, {"password": "s3cret"})
    b.connect()
    try:
        assert "secret.txt" in [e.name for e in b.listdir("/")]
    finally:
        b.close()
    sx.stop()


def test_socks5_proxy_with_auth_then_ssh_jump(target):
    """The realistic chain: enter through an authenticated SOCKS5 proxy, then an SSH bastion."""
    root, s, sftp_mod, kh = target
    sx = srv.Socks5Server(require_auth=True)
    jump = srv.JumpServer()
    _trust(sftp_mod, jump.port, jump.host_key.get_base64())
    hops = [ProxyHop(type="socks5", host="127.0.0.1", port=sx.port, username="sx"),
            ProxyHop(type="ssh", host="127.0.0.1", port=jump.port, username="jump", auth="password")]
    conn = _sftp_conn(s.port, hops)
    b = open_backend(conn, {"password": "s3cret", "hop0_password": "spw", "hop1_password": "jpw"})
    b.connect()
    try:
        assert "secret.txt" in [e.name for e in b.listdir("/")]
    finally:
        b.close()
    sx.stop(); jump.stop()


def test_bad_socks_password_rejected(target):
    root, s, sftp_mod, kh = target
    sx = srv.Socks5Server(require_auth=True)
    hops = [ProxyHop(type="socks5", host="127.0.0.1", port=sx.port, username="sx")]
    conn = _sftp_conn(s.port, hops)
    b = open_backend(conn, {"password": "s3cret", "hop0_password": "WRONG"})
    with pytest.raises((BackendError, ProxyError, Exception)):
        b.connect()
    sx.stop()


def test_socks_must_be_first():
    # First SOCKS hop succeeds and sets up the socket; a second SOCKS hop must then be rejected.
    s1, s2 = srv.Socks5Server(), srv.Socks5Server()
    hops = [ProxyHop(type="socks5", host="127.0.0.1", port=s1.port),
            ProxyHop(type="socks5", host="127.0.0.1", port=s2.port)]
    with pytest.raises(ProxyError, match="first hop"):
        open_chain_socket(hops, {}, "127.0.0.1", s2.port, timeout=3)
    s1.stop(); s2.stop()


def test_smb_over_ssh_jump(tmp_path):
    """SMB tunneled through an SSH jump host via the local port-forwarder."""
    share = tmp_path / "share"
    share.mkdir()
    (share / "report.doc").write_text("quarterly")
    m, mp = srv.start_smb(str(share))
    jump = srv.JumpServer()
    from filejunction.backends import sftp as sftp_mod
    kh = tmp_path / "known_hosts"
    sftp_mod.known_hosts_path = lambda: kh
    sftp_mod.trust_host_key("127.0.0.1", jump.port, "ssh-rsa", jump.host_key.get_base64())
    hops = [ProxyHop(type="ssh", host="127.0.0.1", port=jump.port, username="jump", auth="password")]
    conn = Connection(protocol="smb", host="127.0.0.1", port=mp, share="DATA", username="tester",
                      auth="ntlm_hash", proxy_chain=[h.to_dict() for h in hops])
    b = open_backend(conn, {"ntlm_hash": srv.NT_HASH, "hop0_password": "jpw"})
    b.connect()
    try:
        assert "report.doc" in [e.name for e in b.listdir("/")]
    finally:
        b.close()
    jump.stop()


def test_ssh_launcher_emits_jump_and_proxycommand():
    conn = Connection(protocol="ssh", host="target", username="me", proxy_chain=[
        ProxyHop(type="socks5", host="sockshost", port=1080).to_dict(),
        ProxyHop(type="ssh", host="bastion", port=2222, username="jumpuser").to_dict(),
    ])
    cmd = " ".join(ssh_command(conn))
    assert "-J jumpuser@bastion:2222" in cmd
    assert "ProxyCommand=nc -X 5 -x sockshost:1080" in cmd
    assert cmd.endswith("me@target")


def test_socks_proxy_url_helper():
    hop = ProxyHop(type="socks5", host="p", port=1080, username="u")
    url = socks_proxy_url([hop], {"hop0_password": "pw"})
    assert url == "socks5h://u:pw@p:1080"
    # an SSH jump chain can't be expressed as an HTTP proxy URL
    assert socks_proxy_url([ProxyHop(type="ssh", host="b", port=22)], {}) is None


def test_store_roundtrips_chain_and_hop_secrets(tmp_path):
    from filejunction.store import ConnectionStore
    store = ConnectionStore(tmp_path / "c.json")
    conn = Connection(name="prod", protocol="sftp", host="10.0.0.9", proxy_chain=[
        ProxyHop(type="ssh", host="bastion", port=22, username="j").to_dict()])
    store.upsert(conn)
    store.set_secrets(conn.id, {"password": "pw", "hop0_password": "jpw", "hop0_passphrase": "kp"})
    # secrets never land in the connections file
    assert "jpw" not in (tmp_path / "c.json").read_text()
    reload = ConnectionStore(tmp_path / "c.json")
    got = reload.get(conn.id)
    assert got.hops[0].host == "bastion" and got.hops[0].type == "ssh"
    assert reload.get_secrets(conn.id) == {"password": "pw", "hop0_password": "jpw", "hop0_passphrase": "kp"}


def test_proxy_editor_roundtrip_and_editor_integration():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    from filejunction.ui.proxy_editor import ProxyChainEditor
    from filejunction.ui.editor import ConnectionEditor

    # ProxyChainEditor load/value roundtrip with mixed hop types and secrets
    pe = ProxyChainEditor()
    hops = [ProxyHop(type="socks5", host="proxy", port=1080, username="sx"),
            ProxyHop(type="ssh", host="bastion", port=2222, username="j", auth="password")]
    pe.load(hops, {"hop0_password": "spw", "hop1_password": "jpw"})
    chain, secrets = pe.value()
    assert [h["type"] for h in chain] == ["socks5", "ssh"]
    assert secrets == {"hop0_password": "spw", "hop1_password": "jpw"}

    # reorder, then an SSH-key hop stores its secret under the passphrase key
    pe.hops[1].auth = "key"
    pe.secrets[1] = "kp"
    _, secrets2 = pe.value()
    assert secrets2["hop1_passphrase"] == "kp" and "hop1_password" not in secrets2

    # the connection editor carries the chain and hop secrets into the saved Connection
    ed = ConnectionEditor(None)
    ed.proto.setCurrentIndex(ed.proto.findData("sftp"))
    ed.host.setText("db.internal")
    ed.user.setText("me")
    ed.chain.load([ProxyHop(type="ssh", host="jump", port=22, username="j", auth="password")],
                  {"hop0_password": "jp"})
    conn, allsecrets = ed.value()
    assert conn.proxy_chain and conn.hops[0].host == "jump"
    assert allsecrets.get("hop0_password") == "jp"

    # for WebDAV the chain row relabels to a single SOCKS/HTTP proxy
    ed.proto.setCurrentIndex(ed.proto.findData("webdav"))
    assert ed.form.labelForField(ed.chain).text() == "SOCKS/HTTP proxy"
    # for FTP the chain row is hidden entirely
    ed.proto.setCurrentIndex(ed.proto.findData("ftp"))
    assert not ed.form.isRowVisible(ed.rows["chain"])

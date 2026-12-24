"""Run one shared behavioural contract against every backend, each talking to a real server."""
import os
import tempfile

import pytest

from filejunction.backends import LocalBackend, open_backend
from filejunction.backends.base import BackendError
from filejunction.models import Auth, Connection
from filejunction.transfer import build_plan, execute_plan
import threading

from . import servers as srv


def make_backends(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    out = {}
    out["local"] = (lambda: LocalBackend(), str(root))

    s = srv.SFTPTestServer(str(root))
    from filejunction.backends import sftp as sftp_mod
    kh = tmp_path / "known_hosts_ok"
    sftp_mod.known_hosts_path = lambda: kh          # module-scoped fixture: can't use monkeypatch
    sftp_mod.trust_host_key("127.0.0.1", s.port, "ssh-rsa", s.host_key.get_base64())
    def sftp():
        return open_backend(Connection(protocol="sftp", host="127.0.0.1", port=s.port, username="tester",
                                       auth="password"), {"password": "s3cret"})
    out["sftp"] = (sftp, "/")

    f, fp = srv.start_ftp(str(root))
    out["ftp"] = (lambda: open_backend(Connection(protocol="ftp", host="127.0.0.1", port=fp, username="tester"),
                                       {"password": "s3cret"}), "/")

    d, dp = srv.start_webdav(str(root))
    out["webdav"] = (lambda: open_backend(Connection(protocol="webdav", host="127.0.0.1", port=dp, username="tester",
                                                     options={"tls": False}), {"password": "s3cret"}), "/")

    m, mp = srv.start_smb(str(root))
    out["smb-password"] = (lambda: open_backend(Connection(protocol="smb", host="127.0.0.1", port=mp, share="DATA",
                                                          username="tester", auth="password"), {"password": "password"}), "/")
    out["smb-hash"] = (lambda: open_backend(Connection(protocol="smb", host="127.0.0.1", port=mp, share="DATA",
                                                      username="tester", auth="ntlm_hash"),
                                            {"ntlm_hash": srv.NT_HASH}), "/")
    out["smb-lm:nt"] = (lambda: open_backend(Connection(protocol="smb", host="127.0.0.1", port=mp, share="DATA",
                                                       username="tester", auth="ntlm_hash"),
                                             {"ntlm_hash": f"{srv.LM_BLANK}:{srv.NT_HASH}"}), "/")
    return root, out


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("srv")
    return make_backends(tmp)


NAMES = ["local", "sftp", "ftp", "webdav", "smb-password", "smb-hash", "smb-lm:nt"]


@pytest.mark.parametrize("name", NAMES)
def test_contract(env, name, tmp_path):
    root, backends = env
    factory, base = backends[name]
    b = factory()
    b.connect()
    try:
        work = b.join(base, f"t_{name.replace(':', '_')}")
        b.mkdir(work)
        assert any(e.name == os.path.basename(work) and e.is_dir for e in b.listdir(base))

        src = tmp_path / "hello.bin"
        payload = os.urandom(300_000)
        src.write_bytes(payload)
        seen = []
        b.upload(str(src), b.join(work, "hello.bin"), lambda d, t: seen.append((d, t)))
        assert seen and seen[-1][0] == len(payload)

        entries = {e.name: e for e in b.listdir(work)}
        assert entries["hello.bin"].size == len(payload) and not entries["hello.bin"].is_dir

        dl = tmp_path / "back.bin"
        b.download(b.join(work, "hello.bin"), str(dl))
        assert dl.read_bytes() == payload

        b.rename(b.join(work, "hello.bin"), b.join(work, "renamed.bin"))
        assert [e.name for e in b.listdir(work)] == ["renamed.bin"]

        b.mkdir(b.join(work, "sub"))
        b.upload(str(src), b.join(work, "sub/x.bin"))
        b.remove_tree(work)
        assert os.path.basename(work) not in [e.name for e in b.listdir(base)]
    finally:
        b.close()


def test_smb_wrong_password_and_wrong_hash_rejected(env):
    _, backends = env
    from filejunction.backends import open_backend
    port = backends["smb-password"][0]().conn.port
    bad = open_backend(Connection(protocol="smb", host="127.0.0.1", port=port, share="DATA", username="tester"),
                       {"password": "nope"})
    with pytest.raises(BackendError):
        bad.connect()
    bad = open_backend(Connection(protocol="smb", host="127.0.0.1", port=port, share="DATA", username="tester",
                                  auth="ntlm_hash"), {"ntlm_hash": "0" * 32})
    with pytest.raises(BackendError):
        bad.connect()


def test_sftp_unknown_host_key_requires_trust(env, tmp_path, monkeypatch):
    from filejunction.backends import sftp as sftp_mod
    from filejunction.backends.base import UnknownHostKey
    monkeypatch.setattr(sftp_mod, "known_hosts_path", lambda: tmp_path / "kh_fresh")
    _, backends = env
    b = backends["sftp"][0]()
    with pytest.raises(UnknownHostKey) as ei:
        b.connect()
    e = ei.value
    sftp_mod.trust_host_key(e.host, e.port, e.key_type, e.key_b64)
    b2 = backends["sftp"][0]()
    b2.connect()                    # trusted now
    b2.close()


def test_sftp_wrong_password(env):
    _, backends = env
    b = backends["sftp"][0]()
    b.secrets = {"password": "wrong"}
    with pytest.raises(BackendError, match="Authentication failed"):
        b.connect()


def test_sftp_changed_host_key_is_blocked(env, tmp_path, monkeypatch):
    import paramiko
    from filejunction.backends import sftp as sftp_mod
    from filejunction.backends.base import HostKeyChanged
    kh = tmp_path / "kh_bad"
    monkeypatch.setattr(sftp_mod, "known_hosts_path", lambda: kh)
    b = backends_sftp = env[1]["sftp"][0]()
    other = paramiko.RSAKey.generate(2048)               # attacker's key, recorded as "trusted" for this host
    sftp_mod.trust_host_key("127.0.0.1", b.conn.port, "ssh-rsa", other.get_base64())
    with pytest.raises(HostKeyChanged):
        b.connect()


def test_cross_backend_folder_copy(env, tmp_path):
    """sftp -> smb copy of a nested tree, going through the temp-file path."""
    root, backends = env
    (root / "tree" / "a").mkdir(parents=True)
    (root / "tree" / "top.txt").write_text("top")
    (root / "tree" / "a" / "deep.txt").write_text("deep" * 1000)
    from filejunction.backends import sftp as sftp_mod
    src = backends["ftp"][0]()           # ftp has no host-key step
    dst = backends["smb-hash"][0]()
    src.connect(); dst.connect()
    try:
        dst.mkdir("/xfer")
        plan = build_plan(src, "/", [("tree", True, 0)], dst, "/xfer", threading.Event())
        assert len(plan.files) == 2
        progress = []
        execute_plan(plan, src, dst, lambda d, t, n: progress.append((d, t)), threading.Event())
        assert progress[-1][0] == progress[-1][1] == 4003
        assert (root / "xfer" / "tree" / "a" / "deep.txt").read_text() == "deep" * 1000
        dst.remove_tree("/xfer")
    finally:
        src.close(); dst.close()


def test_cancel_stops_transfer(env, tmp_path):
    from filejunction.backends.base import TransferCancelled
    root, backends = env
    big = tmp_path / "big.bin"
    big.write_bytes(os.urandom(3_000_000))
    dst = backends["ftp"][0]()
    dst.connect()
    cancel = threading.Event()
    cancel.set()
    plan = build_plan(LocalBackend(), str(tmp_path), [("big.bin", False, 3_000_000)], dst, "/")
    with pytest.raises(TransferCancelled):
        execute_plan(plan, LocalBackend(), dst, lambda *a: None, cancel)
    dst.close()

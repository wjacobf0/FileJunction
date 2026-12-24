import os

import pytest

from filejunction.fuzzy import rank, score
from filejunction.models import Connection
from filejunction.store import ConnectionStore
from filejunction.urls import parse_target


def test_fuzzy_prefers_substring_and_word_starts():
    names = ["home nas", "work server", "Hannah's s3"]
    assert rank("nas", names, str)[0] == "home nas"
    assert rank("ws", names, str)[0] == "work server"
    assert score("zzz", "home nas") is None


def test_store_roundtrip_and_secrets_not_in_json(tmp_path):
    s = ConnectionStore(tmp_path / "c.json")
    c = Connection(name="nas", protocol="smb", host="10.0.0.2", username="bob")
    s.upsert(c)
    s.set_secrets(c.id, {"password": "hunter2", "bogus": "x"})
    assert "hunter2" not in (tmp_path / "c.json").read_text()
    assert oct(os.stat(tmp_path / "secrets.json").st_mode)[-3:] == "600"
    assert ConnectionStore(tmp_path / "c.json").get_secrets(c.id) == {"password": "hunter2"}   # survives restart
    s2 = ConnectionStore(tmp_path / "c.json")
    assert s2.get(c.id).host == "10.0.0.2"
    assert s.get_secrets(c.id) == {"password": "hunter2"}
    assert oct(os.stat(tmp_path / "c.json").st_mode)[-3:] == "600"
    s.delete(c.id)
    assert s.get(c.id) is None and s.get_secrets(c.id) == {}


def test_corrupt_store_is_preserved(tmp_path):
    p = tmp_path / "c.json"
    p.write_text("{not json")
    s = ConnectionStore(p)
    assert s.connections == [] and (tmp_path / "c.json.bad").exists()


def test_parse_targets():
    c = parse_target("sftp://bob@host:2222/srv")
    assert (c.protocol, c.username, c.port, c.path) == ("sftp", "bob", 2222, "/srv")
    c = parse_target(r"\\nas\media\tv")
    assert (c.protocol, c.host, c.share, c.path) == ("smb", "nas", "media", "/tv")
    assert parse_target("bob@10.0.0.5").protocol == "sftp"
    assert parse_target("gibberish") is None


def test_ntlm_hash_parsing():
    from filejunction.backends.base import BackendError
    from filejunction.backends.smb import parse_ntlm_hash
    assert parse_ntlm_hash("8846F7EAEE8FB117AD06BDD830B7586C")[1] == "8846f7eaee8fb117ad06bdd830b7586c"
    lm, nt = parse_ntlm_hash("aad3b435b51404eeaad3b435b51404ee:8846f7eaee8fb117ad06bdd830b7586c")
    assert lm.startswith("aad3b4") and nt.startswith("8846")
    with pytest.raises(BackendError):
        parse_ntlm_hash("not-a-hash")

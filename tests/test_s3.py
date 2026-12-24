"""S3 backend against moto's in-memory S3 server, if moto is installed."""
import os

import pytest

moto = pytest.importorskip("moto")

from filejunction.backends import open_backend
from filejunction.models import Connection


@pytest.fixture
def s3():
    from moto.server import ThreadedMotoServer
    from tests.servers import free_port
    port = free_port()
    srv = ThreadedMotoServer(port=port)
    srv.start()
    conn = Connection(protocol="s3", username="test", options={"endpoint": f"http://127.0.0.1:{port}",
                                                               "region": "us-east-1"})
    b = open_backend(conn, {"secret_key": "test"})
    b.connect()
    yield b
    b.close()
    srv.stop()


def test_s3_crud_and_folder_rename(s3, tmp_path):
    s3.mkdir("/bucket")
    assert [e.name for e in s3.listdir("/")] == ["bucket"]

    f = tmp_path / "a.bin"
    f.write_bytes(b"x" * 1000)
    s3.mkdir("/bucket/proj")
    s3.upload(str(f), "/bucket/proj/a.bin")
    s3.upload(str(f), "/bucket/proj/sub/b.bin")       # implied nested folder, no placeholder

    names = {e.name for e in s3.listdir("/bucket/proj")}
    assert names == {"a.bin", "sub"}

    # rename the whole folder: every object under it must move, including the nested one
    s3.rename("/bucket/proj", "/bucket/renamed")
    assert "proj" not in {e.name for e in s3.listdir("/bucket")}
    assert {e.name for e in s3.listdir("/bucket/renamed")} == {"a.bin", "sub"}
    assert {e.name for e in s3.listdir("/bucket/renamed/sub")} == {"b.bin"}

    dl = tmp_path / "back.bin"
    s3.download("/bucket/renamed/a.bin", str(dl))
    assert dl.read_bytes() == b"x" * 1000

    s3.remove_tree("/bucket/renamed")
    assert [e.name for e in s3.listdir("/bucket")] == []

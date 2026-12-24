from __future__ import annotations

import os

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from ..models import Connection, Entry
from .base import BackendError, FileBackend, sort_entries


class S3Backend(FileBackend):
    """'/' lists buckets (or just the configured one); '/bucket/prefix/...' browses objects.
    Username = access key id, password secret = secret access key. Leave both blank to use the
    standard AWS credential chain (env vars, ~/.aws, instance role)."""

    def __init__(self, conn: Connection, secrets: dict):
        self.conn, self.secrets = conn, secrets
        self.c = None

    def connect(self):
        o = self.conn.options
        kw = {}
        if o.get("endpoint"):
            kw["endpoint_url"] = o["endpoint"]
        if o.get("region"):
            kw["region_name"] = o["region"]
        if self.conn.username:
            kw.update(aws_access_key_id=self.conn.username,
                      aws_secret_access_key=self.secrets.get("secret_key") or self.secrets.get("password", ""))
        cfg = dict(signature_version="s3v4", connect_timeout=15, retries={"max_attempts": 2})
        if self.conn.proxy_chain:
            from ..proxy import socks_proxy_url
            url = socks_proxy_url(self.conn.hops, self.secrets)
            if not url:
                raise BackendError("S3 supports only a single SOCKS5/SOCKS4/HTTP proxy, not SSH jump chains.")
            cfg["proxies"] = {"http": url, "https": url}
        self.c = boto3.client("s3", config=Config(**cfg), **kw)
        try:
            self.c.list_buckets()
        except ClientError as e:
            if e.response["Error"]["Code"] not in ("AccessDenied", "AllAccessDisabled"):
                raise BackendError(f"S3: {e.response['Error']['Message']}") from e
        except BotoCoreError as e:
            raise BackendError(f"S3 connection failed: {e}") from e

    def close(self):
        try:
            self.c.close()
        except Exception:
            pass

    def home(self):
        return "/" + self.conn.share.strip("/") if self.conn.share else "/"

    def _split(self, path):
        parts = [p for p in path.split("/") if p]
        return (parts[0], "/".join(parts[1:])) if parts else ("", "")

    def _call(self, fn, **kw):
        try:
            return fn(**kw)
        except ClientError as e:
            raise BackendError(f"S3: {e.response['Error']['Message']}") from e
        except BotoCoreError as e:
            raise BackendError(f"S3: {e}") from e

    def listdir(self, path):
        bucket, prefix = self._split(path)
        if not bucket:
            r = self._call(self.c.list_buckets)
            return sort_entries(Entry(b["Name"], True, 0, b["CreationDate"].timestamp()) for b in r["Buckets"])
        prefix = prefix + "/" if prefix else ""
        out, token = [], None
        while True:
            kw = dict(Bucket=bucket, Prefix=prefix, Delimiter="/")
            if token:
                kw["ContinuationToken"] = token
            r = self._call(self.c.list_objects_v2, **kw)
            out += [Entry(p["Prefix"][len(prefix):].rstrip("/"), True) for p in r.get("CommonPrefixes", [])]
            out += [Entry(o["Key"][len(prefix):], False, o["Size"], o["LastModified"].timestamp())
                    for o in r.get("Contents", []) if o["Key"] != prefix]
            if not r.get("IsTruncated"):
                break
            token = r["NextContinuationToken"]
        return sort_entries(out)

    def mkdir(self, path):
        bucket, key = self._split(path)
        if not key:
            self._call(self.c.create_bucket, Bucket=bucket)
        else:
            self._call(self.c.put_object, Bucket=bucket, Key=key + "/", Body=b"")

    def remove_file(self, path):
        b, k = self._split(path)
        self._call(self.c.delete_object, Bucket=b, Key=k)

    def remove_dir(self, path):
        b, k = self._split(path)
        if k:
            self._call(self.c.delete_object, Bucket=b, Key=k + "/")
        else:
            self._call(self.c.delete_bucket, Bucket=b)

    def rename(self, src, dst):
        sb, sk = self._split(src)
        db, dk = self._split(dst)
        # A key may be a single object or a "folder" (a prefix of many objects). Move every object under it so
        # renaming a folder doesn't orphan its contents.
        moved = False
        for old_key in self._keys_under(sb, sk):
            new_key = dk + old_key[len(sk):]
            self._call(self.c.copy_object, Bucket=db, Key=new_key, CopySource={"Bucket": sb, "Key": old_key})
            self._call(self.c.delete_object, Bucket=sb, Key=old_key)
            moved = True
        if not moved:
            raise BackendError("Nothing to rename at that path.")

    def _keys_under(self, bucket, key):
        """Yield the exact object `key` if it exists, plus every object under `key + '/'`."""
        seen = set()
        try:
            self._call(self.c.head_object, Bucket=bucket, Key=key)
            seen.add(key)
            yield key
        except BackendError:
            pass
        token = None
        while True:
            kw = dict(Bucket=bucket, Prefix=key.rstrip("/") + "/")
            if token:
                kw["ContinuationToken"] = token
            r = self._call(self.c.list_objects_v2, **kw)
            for o in r.get("Contents", []):
                if o["Key"] not in seen:
                    yield o["Key"]
            if not r.get("IsTruncated"):
                break
            token = r["NextContinuationToken"]

    def download(self, remote, local, progress=None):
        b, k = self._split(remote)
        total = self._call(self.c.head_object, Bucket=b, Key=k)["ContentLength"]
        done = [0]
        def cb(n):
            done[0] += n
            progress and progress(done[0], total)
        self._call(self.c.download_file, Bucket=b, Key=k, Filename=local, Callback=cb)

    def upload(self, local, remote, progress=None):
        b, k = self._split(remote)
        total, done = os.path.getsize(local), [0]
        def cb(n):
            done[0] += n
            progress and progress(done[0], total)
        self._call(self.c.upload_file, Filename=local, Bucket=b, Key=k, Callback=cb)

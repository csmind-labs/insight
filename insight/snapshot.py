"""Versioned, immutable warehouse snapshots with an atomic "current" pointer.

A snapshot is one SQLite file holding the tables, the text index and the
vectors, so SQL and documents can never be from different loads. Readers open
it read-only. The writer builds a new file and swaps the pointer, and rolling
back means pointing at an older version.

A large snapshot is also published in parts (see ``split.py``). Readers then use
``serving(version)``, and ``months()`` brings in the monthly files a question needs.
"""
import json
import os
import shutil
import threading
from pathlib import Path

from insight import config, split

DOWNLOADS = 6                  # monthly files one question may fetch
MONTHS_ON_DISK = 1500 << 20    # after that the least recently used are removed
_months = threading.Lock()


class TooMuch(Exception):
    """The question needs more monthly files than one request can fetch."""


def months(serve, names):
    """Paths of the monthly files beside ``serve``, downloading any that are missing."""
    folder = Path(serve).parent
    paths = [folder / f"{name}.db" for name in names]
    if not config.bucket():
        return [p for p in paths if p.exists()]
    from botocore.exceptions import BotoCoreError, ClientError
    from app.services.aws import client
    with _months:
        missing = [p for p in paths if not p.exists()]
        if len(missing) > DOWNLOADS:
            raise TooMuch(len(missing))
        spare = sorted((p for p in folder.glob("????-??.db") if p not in paths), key=lambda p: p.stat().st_mtime)
        for path in missing:
            while spare and sum(p.stat().st_size for p in folder.glob("????-??.db")) > MONTHS_ON_DISK:
                spare.pop(0).unlink(missing_ok=True)
            temporary = path.with_suffix(".part")
            try:
                client("s3").download_file(config.bucket(), f"snapshots/{folder.name}/{path.name}", str(temporary))
            except (BotoCoreError, ClientError) as exc:
                raise OSError("A monthly file could not be fetched") from exc
            os.replace(temporary, path)
        for path in paths:
            os.utime(path)
    return paths


class Conflict(Exception):
    """Another writer published first. The load must be rebuilt on top of it."""


class LocalStore:
    def __init__(self, root=None):
        self.root = Path(root or config.var_dir())
        self.snapshots = self.root / "snapshots"
        self.snapshots.mkdir(parents=True, exist_ok=True)
        self.pointer = self.root / "current.json"

    def current(self):
        """(version, token). The token is what publish() compares against."""
        if not self.pointer.exists():
            return None, None
        version = json.loads(self.pointer.read_text())["version"]
        return version, version

    def path(self, version):
        return self.snapshots / f"{version}.db"

    def serving(self, version):
        """What readers open: the small file of a split snapshot, otherwise the whole one."""
        return self.snapshots / version / split.SERVE if version.endswith(split.SUFFIX) else self.path(version)

    def publish(self, candidate, version, token, parts=None):
        if self.current()[1] != token:
            raise Conflict("The current snapshot changed during the load")
        if parts:
            shutil.copytree(parts, self.snapshots / version, dirs_exist_ok=True)
        shutil.copyfile(candidate, self.path(version))
        self.point(version)

    def point(self, version):
        temporary = self.pointer.with_suffix(".tmp")
        temporary.write_text(json.dumps({"version": version}))
        os.replace(temporary, self.pointer)

    def batches(self):
        landing = self.root / "landing"
        return sorted(p.name for p in landing.iterdir() if (p / "manifest.json").exists()) if landing.exists() else []

    def fetch(self, batch):
        return self.root / "landing" / batch


class S3Store:
    """The same contract on S3. The pointer swap uses a conditional write."""

    def __init__(self, bucket=None, service=None):
        from app.services.aws import client
        self.bucket = bucket or config.bucket()
        self.s3 = service or client("s3")
        self.cache = config.var_dir() / "snapshots"
        self.cache.mkdir(parents=True, exist_ok=True)

    def current(self):
        from botocore.exceptions import ClientError
        try:
            response = self.s3.get_object(Bucket=self.bucket, Key="current.json")
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None, None
            raise
        return json.load(response["Body"])["version"], response["ETag"]

    def path(self, version):
        target = self.cache / f"{version}.db"
        if not target.exists():
            temporary = target.with_suffix(".part")
            self.s3.download_file(self.bucket, f"snapshots/{version}.db", str(temporary))
            for old in self.cache.glob("*.db"):    # Lambda has 512 MB of /tmp
                old.unlink(missing_ok=True)
            os.replace(temporary, target)
        return target

    def serving(self, version):
        if not version.endswith(split.SUFFIX):
            return self.path(version)
        target = self.cache / version / split.SERVE
        if not target.exists():
            target.parent.mkdir(exist_ok=True)
            temporary = target.with_suffix(".part")
            self.s3.download_file(self.bucket, f"snapshots/{version}/{split.SERVE}", str(temporary))
            for old in self.cache.iterdir():      # earlier versions and their months
                if old != target.parent:
                    shutil.rmtree(old, ignore_errors=True) if old.is_dir() else old.unlink(missing_ok=True)
            os.replace(temporary, target)
        return target

    def publish(self, candidate, version, token, parts=None):
        from botocore.exceptions import ClientError
        for part in sorted(parts.iterdir()) if parts else ():      # before the pointer, so readers never see a gap
            self.s3.upload_file(str(part), self.bucket, f"snapshots/{version}/{part.name}")
        self.s3.upload_file(str(candidate), self.bucket, f"snapshots/{version}.db")
        condition = {"IfMatch": token} if token else {"IfNoneMatch": "*"}
        try:
            self.s3.put_object(Bucket=self.bucket, Key="current.json", ContentType="application/json",
                               Body=json.dumps({"version": version}).encode(), **condition)
        except ClientError as exc:
            if exc.response["Error"]["Code"] in ("PreconditionFailed", "ConditionalRequestConflict"):
                raise Conflict("The current snapshot changed during the load") from exc
            raise

    def batches(self):
        found = set()
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix="landing/"):
            for item in page.get("Contents", ()):
                parts = item["Key"].split("/")
                if len(parts) == 3 and parts[2] == "manifest.json":
                    found.add(parts[1])
        return sorted(found)

    def fetch(self, batch):
        root = config.var_dir() / "landing" / batch
        shutil.rmtree(root, ignore_errors=True)
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=f"landing/{batch}/"):
            for item in page.get("Contents", ()):
                relative = item["Key"].removeprefix(f"landing/{batch}/")
                target = (root / relative).resolve()
                if not relative or not target.is_relative_to(root.resolve()):
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                self.s3.download_file(self.bucket, item["Key"], str(target))
        return root


def store():
    return S3Store() if config.bucket() else LocalStore()

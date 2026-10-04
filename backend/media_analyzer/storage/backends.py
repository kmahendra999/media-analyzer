"""Places a backup can read from or write to. All share one small interface:

    check()                      raise StorageError if unusable (drive not plugged in, can't connect)
    list() -> Iterator[Entry]    every file, with size and modification time
    exists(rel) -> bool
    read(rel) -> Iterator[bytes]
    write(rel, chunks, mtime)    atomically: nothing half-written is ever left under the final name
    close()

Paths are relative, POSIX style, never escaping the configured root.
"""
import hashlib
import io
import os
import posixpath
import stat as statmod
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from .. import config

CHUNK = 1 << 20
PART = ".media-analyzer-part"


class StorageError(RuntimeError):
    pass


@dataclass
class Entry:
    rel: str
    size: int | None
    mtime: float | None


def safe_rel(rel: str) -> str:
    parts = [p for p in PurePosixPath(rel.replace("\\", "/")).parts if p not in ("", ".", "..", "/")]
    if not parts:
        raise StorageError(f"Invalid path {rel!r}")
    return "/".join(parts)


class Counter:
    """Wraps a chunk stream and records how many bytes went through and their SHA-256."""

    def __init__(self, chunks: Iterable[bytes]):
        self._chunks = chunks
        self.size = 0
        self._hash = hashlib.sha256()

    def __iter__(self) -> Iterator[bytes]:
        for piece in self._chunks:
            self.size += len(piece)
            self._hash.update(piece)
            yield piece

    @property
    def sha256(self) -> str:
        return self._hash.hexdigest()


class IterStream(io.RawIOBase):
    """A read-only file object over a chunk iterator, for libraries that want `.read()`."""

    def __init__(self, chunks: Iterable[bytes]):
        self._it = iter(chunks)
        self._buf = b""

    def readable(self) -> bool:
        return True

    def readinto(self, b) -> int:
        while not self._buf:
            try:
                self._buf = next(self._it)
            except StopIteration:
                return 0
        n = min(len(b), len(self._buf))
        b[:n] = self._buf[:n]
        self._buf = self._buf[n:]
        return n


def read_file(path: Path) -> Iterator[bytes]:
    with path.open("rb") as f:
        while piece := f.read(CHUNK):
            yield piece


def sha256_of(chunks: Iterable[bytes]) -> str:
    c = Counter(chunks)
    for _ in c:
        pass
    return c.sha256


# --- local folders ---------------------------------------------------------

class FolderBackend:
    local = True

    def __init__(self, root: str):
        if not root or not root.strip():
            raise StorageError("No folder chosen")
        self.root = Path(root).expanduser().resolve()
        self.label = str(self.root)

    def check(self) -> None:
        if self.root.exists() and not self.root.is_dir():
            raise StorageError(f"{self.root} is not a folder")

    def _abs(self, rel: str) -> Path:
        return self.root / safe_rel(rel)

    def list(self) -> Iterator[Entry]:
        if not self.root.is_dir():
            return
        data_dir = config.DATA_DIR
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith(".") and Path(dirpath, d) != data_dir)
            for name in sorted(filenames):
                if name.startswith(".") or name.endswith(PART):
                    continue
                p = Path(dirpath, name)
                try:
                    st = p.stat()
                except OSError:
                    continue
                if statmod.S_ISREG(st.st_mode):
                    yield Entry(p.relative_to(self.root).as_posix(), st.st_size, st.st_mtime)

    def exists(self, rel: str) -> bool:
        return self._abs(rel).is_file()

    def read(self, rel: str) -> Iterator[bytes]:
        return read_file(self._abs(rel))

    def write(self, rel: str, chunks: Iterable[bytes], mtime: float | None) -> None:
        dest = self._abs(rel)
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_name(dest.name + PART)
        try:
            with tmp.open("wb") as f:
                for piece in chunks:
                    f.write(piece)
            if mtime:
                os.utime(tmp, (mtime, mtime))
            os.replace(tmp, dest)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise

    def close(self) -> None:
        pass


class DriveBackend(FolderBackend):
    """A folder on a removable drive. Refuses to run unless the drive is actually mounted, so a
    missing USB disk never turns into a copy onto the system disk at the empty mount point."""

    def __init__(self, mount: str, folder: str = ""):
        if not mount or not mount.strip():
            raise StorageError("No drive chosen")
        self.mount = Path(mount).expanduser()
        super().__init__(str(self.mount / safe_rel(folder)) if folder and folder.strip("/ ") else str(self.mount))
        self.label = f"{self.mount.name or self.mount}" + (f"/{folder.strip('/ ')}" if folder and folder.strip("/ ") else "")

    def check(self) -> None:
        if not self.mount.is_dir() or not os.path.ismount(self.mount):
            raise StorageError(f"Drive not connected: nothing is mounted at {self.mount}")
        super().check()


def detect_drives() -> list[dict]:
    """Mounted volumes that look like external drives (plus a few well-known places)."""
    found: list[dict] = []
    if os.name == "nt":
        for letter in getattr(os, "listdrives", lambda: [])():
            found.append({"path": letter, "name": letter})
    else:
        prefixes = ("/media/", "/mnt/", "/run/media/", "/Volumes/")
        mounts: list[tuple[str, str]] = []
        try:
            with open("/proc/mounts") as f:
                for line in f:
                    parts = line.split()
                    if len(parts) >= 3:
                        mounts.append((parts[1].replace("\\040", " "), parts[2]))
        except OSError:
            # macOS and others: fall back to listing /Volumes
            for name in sorted(os.listdir("/Volumes")) if os.path.isdir("/Volumes") else []:
                mounts.append((f"/Volumes/{name}", ""))
        for path, fstype in mounts:
            if path.startswith(prefixes) and fstype not in ("autofs", "squashfs", "overlay"):
                found.append({"path": path, "name": os.path.basename(path.rstrip("/")) or path, "fstype": fstype})
    for d in found:
        try:
            st = os.statvfs(d["path"])
            d["free"] = st.f_bavail * st.f_frsize
            d["total"] = st.f_blocks * st.f_frsize
        except OSError:
            pass
    return found


# --- SFTP --------------------------------------------------------------------

class SftpBackend:
    local = False

    def __init__(self, cfg: dict):
        import paramiko

        self._paramiko = paramiko
        self.host = (cfg.get("host") or "").strip()
        self.port = int(cfg.get("port") or 22)
        self.username = (cfg.get("username") or "").strip()
        self.password = cfg.get("password") or None
        self.key_path = (cfg.get("key_path") or "").strip() or None
        self.known_fingerprint = cfg.get("host_fingerprint") or None
        self.root = "/" + "/".join(p for p in (cfg.get("path") or "").split("/") if p and p != "..")
        if not self.host or not self.username:
            raise StorageError("SFTP server needs a host and a user name")
        self.label = f"{self.username}@{self.host}"
        self._transport = None
        self._sftp = None
        self.fingerprint: str | None = None

    def check(self) -> None:
        import socket

        try:
            self._transport = self._paramiko.Transport((self.host, self.port))
            self._transport.start_client(timeout=15)
        except (OSError, socket.error, self._paramiko.SSHException) as e:
            raise StorageError(f"Cannot reach {self.host}:{self.port}: {e}") from e
        key = self._transport.get_remote_server_key()
        self.fingerprint = "SHA256:" + __import__("base64").b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip("=")
        # Trust the server's key on first use, then insist it never changes.
        if self.known_fingerprint and self.known_fingerprint != self.fingerprint:
            raise StorageError(
                f"The server's host key changed ({self.fingerprint}). If the server was reinstalled, "
                "clear the stored fingerprint in the node settings; otherwise someone may be intercepting the connection."
            )
        try:
            if self.key_path:
                pkey = None
                for cls in (self._paramiko.Ed25519Key, self._paramiko.ECDSAKey, self._paramiko.RSAKey):
                    try:
                        pkey = cls.from_private_key_file(os.path.expanduser(self.key_path), password=self.password)
                        break
                    except self._paramiko.SSHException:
                        continue
                if pkey is None:
                    raise StorageError(f"Could not read the private key at {self.key_path}")
                self._transport.auth_publickey(self.username, pkey)
            else:
                self._transport.auth_password(self.username, self.password or "")
        except self._paramiko.AuthenticationException as e:
            raise StorageError(f"{self.host} rejected the login for {self.username}") from e
        except self._paramiko.SSHException as e:
            raise StorageError(f"SSH error: {e}") from e
        self._sftp = self._paramiko.SFTPClient.from_transport(self._transport)
        try:
            self._mkdirs(self.root)
        except OSError as e:
            raise StorageError(f"Cannot use {self.root} on {self.host}: {e}") from e

    def _abs(self, rel: str) -> str:
        return posixpath.join(self.root, safe_rel(rel))

    def _mkdirs(self, path: str) -> None:
        cur = ""
        for part in path.split("/"):
            if not part:
                continue
            cur += "/" + part
            try:
                self._sftp.stat(cur)
            except OSError:
                self._sftp.mkdir(cur)

    def list(self) -> Iterator[Entry]:
        def walk(path: str, rel: str):
            try:
                entries = self._sftp.listdir_attr(path)
            except OSError:
                return
            for a in sorted(entries, key=lambda a: a.filename):
                if a.filename.startswith(".") or a.filename.endswith(PART):
                    continue
                sub = f"{rel}/{a.filename}" if rel else a.filename
                if statmod.S_ISDIR(a.st_mode or 0):
                    yield from walk(f"{path}/{a.filename}", sub)
                elif statmod.S_ISREG(a.st_mode or 0):
                    yield Entry(sub, a.st_size, float(a.st_mtime) if a.st_mtime else None)

        yield from walk(self.root, "")

    def exists(self, rel: str) -> bool:
        try:
            return statmod.S_ISREG(self._sftp.stat(self._abs(rel)).st_mode or 0)
        except OSError:
            return False

    def read(self, rel: str) -> Iterator[bytes]:
        with self._sftp.open(self._abs(rel), "rb") as f:
            f.prefetch()
            while piece := f.read(CHUNK):
                yield piece

    def write(self, rel: str, chunks: Iterable[bytes], mtime: float | None) -> None:
        dest = self._abs(rel)
        self._mkdirs(posixpath.dirname(dest))
        tmp = dest + PART
        try:
            with self._sftp.open(tmp, "wb") as f:
                f.set_pipelined(True)
                for piece in chunks:
                    f.write(piece)
            if mtime:
                self._sftp.utime(tmp, (mtime, mtime))
            try:
                self._sftp.posix_rename(tmp, dest)
            except OSError:
                # Servers without the atomic rename extension refuse to overwrite.
                try:
                    self._sftp.remove(dest)
                except OSError:
                    pass
                self._sftp.rename(tmp, dest)
        except BaseException:
            try:
                self._sftp.remove(tmp)
            except OSError:
                pass
            raise

    def close(self) -> None:
        for obj in (self._sftp, self._transport):
            try:
                if obj:
                    obj.close()
            except Exception:
                pass


# --- S3-compatible object storage --------------------------------------------

class S3Backend:
    local = False

    def __init__(self, cfg: dict):
        self.bucket = (cfg.get("bucket") or "").strip()
        if not self.bucket:
            raise StorageError("Cloud storage needs a bucket name")
        self.prefix = "/".join(p for p in (cfg.get("prefix") or "").split("/") if p and p != "..")
        self.endpoint = (cfg.get("endpoint") or "").strip() or None
        self.region = (cfg.get("region") or "").strip() or None
        self.access_key = (cfg.get("access_key") or "").strip() or None
        self.secret_key = cfg.get("secret_key") or None
        self.label = f"{self.bucket}" + (f"/{self.prefix}" if self.prefix else "")
        self._client = None

    def check(self) -> None:
        import boto3
        from botocore.config import Config
        from botocore.exceptions import BotoCoreError, ClientError

        self._errors = (BotoCoreError, ClientError)
        try:
            self._client = boto3.client(
                "s3",
                endpoint_url=self.endpoint,
                region_name=self.region,
                aws_access_key_id=self.access_key,
                aws_secret_access_key=self.secret_key,
                config=Config(connect_timeout=15, read_timeout=120, retries={"max_attempts": 3}),
            )
            self._client.head_bucket(Bucket=self.bucket)
        except self._errors as e:
            raise StorageError(f"Cannot open bucket {self.bucket}: {_boto_message(e)}") from e

    def _key(self, rel: str) -> str:
        rel = safe_rel(rel)
        return f"{self.prefix}/{rel}" if self.prefix else rel

    def list(self) -> Iterator[Entry]:
        start = len(self.prefix) + 1 if self.prefix else 0
        try:
            for page in self._client.get_paginator("list_objects_v2").paginate(
                Bucket=self.bucket, Prefix=self.prefix + "/" if self.prefix else ""
            ):
                for obj in page.get("Contents", []):
                    rel = obj["Key"][start:]
                    if rel and not rel.endswith("/") and not rel.endswith(PART):
                        yield Entry(rel, obj.get("Size"), obj["LastModified"].timestamp() if obj.get("LastModified") else None)
        except self._errors as e:
            raise StorageError(f"Listing {self.bucket} failed: {_boto_message(e)}") from e

    def exists(self, rel: str) -> bool:
        try:
            self._client.head_object(Bucket=self.bucket, Key=self._key(rel))
            return True
        except self._errors:
            return False

    def read(self, rel: str) -> Iterator[bytes]:
        try:
            body = self._client.get_object(Bucket=self.bucket, Key=self._key(rel))["Body"]
            yield from body.iter_chunks(CHUNK)
        except self._errors as e:
            raise StorageError(f"Reading {rel} failed: {_boto_message(e)}") from e

    def write(self, rel: str, chunks: Iterable[bytes], mtime: float | None) -> None:
        extra = {"Metadata": {"mtime": str(int(mtime))}} if mtime else {}
        try:
            # Multipart upload straight from the stream: the object only appears once it is complete.
            self._client.upload_fileobj(IterStream(chunks), self.bucket, self._key(rel), ExtraArgs=extra)
        except self._errors as e:
            raise StorageError(f"Uploading {rel} failed: {_boto_message(e)}") from e

    def close(self) -> None:
        if self._client:
            self._client.close()


def _boto_message(e: Exception) -> str:
    resp = getattr(e, "response", None) or {}
    err = resp.get("Error") or {}
    return err.get("Message") or err.get("Code") or str(e)


# --- factory -------------------------------------------------------------------

def make(node_type: str, cfg: dict):
    if node_type == "folder":
        return FolderBackend(cfg.get("path") or "")
    if node_type == "drive":
        return DriveBackend(cfg.get("mount") or "", cfg.get("folder") or "")
    if node_type == "sftp":
        return SftpBackend(cfg)
    if node_type == "s3":
        return S3Backend(cfg)
    raise StorageError(f"Unknown storage type {node_type}")

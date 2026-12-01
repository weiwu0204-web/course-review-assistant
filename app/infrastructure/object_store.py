"""Private object I/O. Callers publish a database reference only after a successful put."""

from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import os
from pathlib import Path
import re
from shutil import copyfileobj
import stat as stat_mod
from typing import BinaryIO, ContextManager, Protocol

from botocore.exceptions import BotoCoreError, ClientError

SEG_RE = re.compile(r"[a-z0-9]+")
KEY_RE = re.compile(r"[a-z0-9]+(?:/[a-z0-9]+)*")
PREFIX_RE = re.compile(r"[a-z0-9]+(?:/[a-z0-9]+)*/?")
_IS_JUNCTION = getattr(os.path, "isjunction", lambda _: False)


class ObjectStoreError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class StoredObject:
    key: str
    size: int
    modified_at: int


class Objects(Protocol):
    def put(self, key: str, source: BinaryIO, size: int) -> None: ...
    def open(self, key: str) -> ContextManager[BinaryIO]: ...
    def remove(self, key: str) -> None: ...
    def list_objects(self, prefix: str = "") -> list[StoredObject]: ...
    def ready(self) -> bool: ...


def _is_link(path: Path | str) -> bool:
    raw = os.fspath(path)
    return os.path.islink(raw) or bool(_IS_JUNCTION(raw))


class LocalObjects:
    """Private development adapter. Use an S3-compatible bucket for separate hosts."""

    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(root))
        if _is_link(self.root):
            raise ObjectStoreError("object root must not be a link")
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        if not KEY_RE.fullmatch(key):
            raise ValueError("Invalid internal object key")
        if _is_link(self.root):
            raise ObjectStoreError("symlink or junction not allowed")
        cur = self.root
        for part in key.split("/"):
            cur = cur / part
            if _is_link(cur):
                raise ObjectStoreError("symlink or junction not allowed")
        return cur

    def put(self, key: str, source: BinaryIO, size: int) -> None:
        path = self._path(key)
        created = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as dst:
                created = True
                copyfileobj(source, dst, length=1024 * 1024)
                if dst.tell() != size:
                    raise OSError("Object length did not match")
        except OSError as exc:
            if created:
                self.remove(key)
            raise ObjectStoreError("could not write object") from exc

    @contextmanager
    def open(self, key: str):
        try:
            reader = self._path(key).open("rb")
        except OSError as exc:
            raise ObjectStoreError("could not open object") from exc
        with reader:
            yield reader

    def remove(self, key: str) -> None:
        try:
            self._path(key).unlink(missing_ok=True)
        except OSError as exc:
            raise ObjectStoreError("could not delete object") from exc

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        if prefix and not PREFIX_RE.fullmatch(prefix):
            raise ValueError("Invalid internal object prefix")
        if _is_link(self.root):
            raise ObjectStoreError("symlink or junction not allowed")

        if not prefix:
            dir_parts: list[str] = []
        elif prefix.endswith("/"):
            dir_parts = prefix[:-1].split("/")
        elif "/" in prefix:
            dir_parts = prefix.rsplit("/", 1)[0].split("/")
        else:
            dir_parts = []

        try:
            start_dir = self.root
            for part in dir_parts:
                start_dir = start_dir / part
                if _is_link(start_dir):
                    raise ObjectStoreError("symlink or junction not allowed")
                if not start_dir.exists():
                    return []
                if not start_dir.is_dir():
                    return []

            items: list[StoredObject] = []
            stack: list[tuple[str, str]] = [(os.fspath(start_dir), "/".join(dir_parts))]
            while stack:
                cur_dir, rel_dir = stack.pop()
                try:
                    scanner = os.scandir(cur_dir)
                except FileNotFoundError:
                    continue
                with scanner as entries:
                    for entry in entries:
                        if entry.is_symlink() or _is_link(entry.path):
                            raise ObjectStoreError("symlink or junction not allowed")
                        if not SEG_RE.fullmatch(entry.name):
                            continue
                        child_rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                        if prefix and not (
                            child_rel.startswith(prefix) or prefix.startswith(child_rel + "/")
                        ):
                            continue
                        try:
                            st = entry.stat(follow_symlinks=False)
                        except FileNotFoundError:
                            continue
                        if stat_mod.S_ISDIR(st.st_mode):
                            stack.append((entry.path, child_rel))
                        elif stat_mod.S_ISREG(st.st_mode) and child_rel.startswith(prefix):
                            items.append(
                                StoredObject(key=child_rel, size=st.st_size, modified_at=int(st.st_mtime))
                            )
            items.sort(key=lambda item: item.key)
            return items
        except ObjectStoreError:
            raise
        except OSError as exc:
            raise ObjectStoreError("could not list objects") from exc

    def ready(self) -> bool:
        return not _is_link(self.root) and self.root.is_dir()


class S3Objects:
    def __init__(self, client, bucket: str):
        self.client = client
        self.bucket = bucket

    def put(self, key: str, source: BinaryIO, size: int) -> None:
        try:
            self.client.put_object(Bucket=self.bucket, Key=key, Body=source,
                                   ContentLength=size, IfNoneMatch="*")
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreError("could not write object") from exc

    @contextmanager
    def open(self, key: str):
        try:
            body = self.client.get_object(Bucket=self.bucket, Key=key)["Body"]
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreError("could not open object") from exc
        try:
            yield body
        finally:
            body.close()

    def remove(self, key: str) -> None:
        try:
            self.client.delete_object(Bucket=self.bucket, Key=key)
        except (BotoCoreError, ClientError) as exc:
            raise ObjectStoreError("could not delete object") from exc

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        if prefix and not PREFIX_RE.fullmatch(prefix):
            raise ValueError("Invalid internal object prefix")
        items: list[StoredObject] = []
        token: str | None = None
        seen_tokens: set[str] = set()
        try:
            while True:
                kwargs = {"Bucket": self.bucket, "Prefix": prefix}
                if token is not None:
                    kwargs["ContinuationToken"] = token
                resp = self.client.list_objects_v2(**kwargs)
                if not isinstance(resp, dict):
                    raise ObjectStoreError("invalid S3 list response")
                for raw in resp.get("Contents") or ():
                    key = raw["Key"]
                    if not isinstance(key, str) or not (key.startswith(prefix) and KEY_RE.fullmatch(key)):
                        continue
                    size = int(raw["Size"])
                    if size < 0:
                        raise ObjectStoreError("invalid S3 object size")
                    ts = raw["LastModified"]
                    if isinstance(ts, datetime):
                        epoch = int((ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).timestamp())
                    else:
                        epoch = int(ts)
                    items.append(StoredObject(key=key, size=size, modified_at=epoch))
                if not resp.get("IsTruncated"):
                    break
                next_token = resp.get("NextContinuationToken")
                if not isinstance(next_token, str) or not next_token or next_token in seen_tokens:
                    raise ObjectStoreError("invalid S3 pagination token")
                seen_tokens.add(next_token)
                token = next_token
        except ObjectStoreError:
            raise
        except (BotoCoreError, ClientError, KeyError, TypeError, ValueError, OverflowError) as exc:
            raise ObjectStoreError("could not list objects") from exc
        items.sort(key=lambda item: item.key)
        return items

    def ready(self) -> bool:
        try:
            self.client.head_bucket(Bucket=self.bucket)
        except (BotoCoreError, ClientError):
            return False
        return True

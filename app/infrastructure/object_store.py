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
_REPARSE_ATTR = getattr(stat_mod, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)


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


def _lstat_no_reparse(path: Path | str) -> os.stat_result | None:
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return None
    if stat_mod.S_ISLNK(st.st_mode) or (getattr(st, "st_file_attributes", 0) & _REPARSE_ATTR):
        raise ObjectStoreError("symlink or junction not allowed")
    return st


class LocalObjects:
    """Private development adapter. Use an S3-compatible bucket for separate hosts."""

    def __init__(self, root: Path):
        self.root = Path(os.path.abspath(root))
        try:
            _lstat_no_reparse(self.root)
            self.root.mkdir(parents=True, exist_ok=True)
            root_st = _lstat_no_reparse(self.root)
            if root_st is None or not stat_mod.S_ISDIR(root_st.st_mode):
                raise ObjectStoreError("object root is not a directory")
        except ObjectStoreError:
            raise
        except OSError as exc:
            raise ObjectStoreError("could not initialize object root") from exc

    def _verified_path(self, key: str, *, exact_case: bool = False) -> Path:
        if not KEY_RE.fullmatch(key):
            raise ValueError("Invalid internal object key")
        root_st = _lstat_no_reparse(self.root)
        if root_st is None or not stat_mod.S_ISDIR(root_st.st_mode):
            raise ObjectStoreError("object root is not available")
        cur = self.root
        for part in key.split("/"):
            if exact_case and cur.is_dir():
                try:
                    names = set(os.listdir(cur))
                except OSError as exc:
                    raise ObjectStoreError("could not inspect object directory") from exc
                if part in names:
                    pass
                elif any(n.lower() == part for n in names):
                    raise ObjectStoreError("case-mismatched object path rejected")
            cur = cur / part
            _lstat_no_reparse(cur)
        return cur

    def put(self, key: str, source: BinaryIO, size: int) -> None:
        path = self._verified_path(key, exact_case=True)
        created = False
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            _lstat_no_reparse(path.parent)
            with path.open("xb") as dst:
                created = True
                copyfileobj(source, dst, length=1024 * 1024)
                if dst.tell() != size:
                    raise OSError("Object length did not match")
        except ObjectStoreError:
            raise
        except OSError as exc:
            if created:
                self.remove(key)
            raise ObjectStoreError("could not write object") from exc

    @contextmanager
    def open(self, key: str):
        try:
            reader = self._verified_path(key, exact_case=True).open("rb")
        except ObjectStoreError:
            raise
        except OSError as exc:
            raise ObjectStoreError("could not open object") from exc
        with reader:
            yield reader

    def remove(self, key: str) -> None:
        if not KEY_RE.fullmatch(key):
            raise ValueError("Invalid internal object key")
        parts = key.split("/")
        if os.name != "nt" and os.supports_dir_fd:
            flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_DIRECTORY", 0)
            fds: list[int] = []
            try:
                fd = os.open(self.root, flags)
                fds.append(fd)
                for part in parts[:-1]:
                    fd = os.open(part, flags, dir_fd=fd)
                    fds.append(fd)
                st = os.lstat(parts[-1], dir_fd=fds[-1])
                if stat_mod.S_ISLNK(st.st_mode) or not stat_mod.S_ISREG(st.st_mode):
                    raise ObjectStoreError("refusing to delete non-regular object")
                os.unlink(parts[-1], dir_fd=fds[-1])
            except FileNotFoundError:
                return
            except ObjectStoreError:
                raise
            except OSError as exc:
                raise ObjectStoreError("could not delete object") from exc
            finally:
                for fd in reversed(fds):
                    os.close(fd)
            return

        try:
            target = self._verified_path(key, exact_case=True)
            st = _lstat_no_reparse(target)
            if st is None:
                return
            if not stat_mod.S_ISREG(st.st_mode):
                raise ObjectStoreError("refusing to delete non-regular object")
            os.unlink(target)
        except FileNotFoundError:
            return
        except ObjectStoreError:
            raise
        except OSError as exc:
            raise ObjectStoreError("could not delete object") from exc

    def list_objects(self, prefix: str = "") -> list[StoredObject]:
        if prefix and not PREFIX_RE.fullmatch(prefix):
            raise ValueError("Invalid internal object prefix")
        try:
            root_st = _lstat_no_reparse(self.root)
            if root_st is None or not stat_mod.S_ISDIR(root_st.st_mode):
                raise ObjectStoreError("object root is not a directory")

            # 统一从 root 按磁盘真实目录项精确匹配名称并做前缀剪枝，防止 Windows 大小写折叠伪装受管前缀。
            items: list[StoredObject] = []
            stack: list[tuple[str, str]] = [(os.fspath(self.root), "")]
            while stack:
                cur_dir, rel_dir = stack.pop()
                try:
                    scanner = os.scandir(cur_dir)
                except FileNotFoundError:
                    continue
                with scanner as entries:
                    for entry in entries:
                        st = _lstat_no_reparse(entry.path)
                        if st is None:
                            continue
                        if not SEG_RE.fullmatch(entry.name):
                            continue
                        child_rel = f"{rel_dir}/{entry.name}" if rel_dir else entry.name
                        if prefix and not (
                            child_rel.startswith(prefix) or prefix.startswith(child_rel + "/")
                        ):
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
        try:
            st = _lstat_no_reparse(self.root)
            return st is not None and stat_mod.S_ISDIR(st.st_mode)
        except (ObjectStoreError, OSError):
            return False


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

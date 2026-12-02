"""Pin local NTFS paths while reading, comparing and committing file changes."""
import ctypes
import difflib
import hashlib
import msvcrt
import os
import stat
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from project import Notice

kernel = ctypes.WinDLL("kernel32", use_last_error=True)
create = kernel.CreateFileW
create.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID, w.DWORD, w.DWORD, w.HANDLE]
create.restype = w.HANDLE
kernel.CloseHandle.argtypes = [w.HANDLE]
kernel.SetFileInformationByHandle.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD]
INVALID = ctypes.c_void_p(-1).value
READ, WRITE, DELETE = 0x80000000, 0x40000000, 0x10000
REPARSE, DIRECTORY = 0x200000, 0x2000000
MAX_FILE = 2 * 1024 * 1024

def relative(value):
    if not isinstance(value, str) or not value or "\x00" in value:
        raise Notice("缺少工作区内文件名。")
    p = PureWindowsPath(value)
    if p.anchor or not p.parts or any(
        part in (".", "..") or part.endswith((" ", ".")) or p.__class__(part).is_reserved()
        or any(ord(ch) < 32 or ch in ':*?"<>|' for ch in part) for part in p.parts
    ):
        raise Notice("路径必须是有效的工作区内相对文件名。")
    return p.as_posix()

def _handle(path, access, share, disposition, flags):
    handle = create(str(path), access, share, None, disposition, flags, None)
    if handle == INVALID:
        raise ctypes.WinError(ctypes.get_last_error())
    return handle

@contextmanager
def pinned_directory(path):
    """An open non-delete-sharing handle pins each ancestor against substitution."""
    p = Path(path)
    if not p.is_absolute() or not p.drive.endswith(":"):
        raise Notice("工作区必须位于本机磁盘。")
    with ExitStack() as pins:
        for folder in (*reversed(p.parents), p):
            handle = _handle(folder, 0x80, 1, 3, DIRECTORY | REPARSE)
            pins.callback(kernel.CloseHandle, handle)
            info = folder.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise Notice("目录含重解析点或路径已改变。")
        yield p

def root_identity(root):
    with pinned_directory(root) as p:
        s = p.stat()
        return (s.st_dev, s.st_ino)

def canonical_directory(path):
    with pinned_directory(path):
        h = _handle(path, 0x80, 1, 3, DIRECTORY | REPARSE)
        try:
            buffer = ctypes.create_unicode_buffer(32768)
            length = kernel.GetFinalPathNameByHandleW(w.HANDLE(h),buffer,len(buffer),0)
            if not 0 < length < len(buffer) or not buffer.value.startswith("\\\\?\\"):
                raise Notice("无法确定工作区的实际位置。")
            return buffer.value[4:]
        finally:
            kernel.CloseHandle(h)

@contextmanager
def opened(path, writable=False, new=False):
    access = READ | WRITE | DELETE if writable else READ
    h = _handle(path, access, 1, 1 if new else 3, REPARSE)
    try:
        fd = msvcrt.open_osfhandle(h, os.O_BINARY | (os.O_RDWR if writable else os.O_RDONLY))
    except BaseException:
        kernel.CloseHandle(h)
        raise
    with os.fdopen(fd, "r+b" if writable else "rb", buffering=0) as f:
        info = os.fstat(fd)
        if path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
            raise Notice("仅支持工作区内的普通文件，不能操作链接。")
        yield f

def read_content(f):
    s = os.fstat(f.fileno())
    if s.st_size > MAX_FILE:
        raise Notice("单个文件超过 2 MiB，无法安全生成变更预览。")
    data = f.read(MAX_FILE + 1)
    if len(data) > MAX_FILE:
        raise Notice("文件超过变更预览大小限制。")
    return data, (s.st_dev, s.st_ino, s.st_mtime_ns, hashlib.sha256(data).digest())

def snapshot_file(root, name):
    path = Path(root) / relative(name)
    try:
        with pinned_directory(path.parent):
            with opened(path) as f:
                return read_content(f)
    except FileNotFoundError:
        return None, None

@dataclass
class Change:
    path: str
    before: bytes | None
    version: tuple | None
    after: bytes | None

    def preview(self):
        action = "新增" if self.before is None else "删除" if self.after is None else "修改"
        old, new = self.before or b"", self.after or b""
        try:
            a, b = old.decode("utf-8"), new.decode("utf-8")
            if "\x00" in a+b:
                raise UnicodeError()
            delta = difflib.unified_diff(a.splitlines(True), b.splitlines(True),
                                         fromfile=self.path, tofile=self.path, n=3)
            diff = "".join(line if line.endswith("\n") else line+"\n\\ 文件结尾无换行\n" for line in delta)
            if not diff:
                diff = "空文件"
        except UnicodeError:
            diff = f"二进制文件 · {len(old)} → {len(new)} 字节\nSHA-256\n{hashlib.sha256(old).hexdigest()}\n→ {hashlib.sha256(new).hexdigest()}"
        return dict(path=self.path, action=action, diff=diff)

def _dispose(f, enabled):
    flag = ctypes.c_ubyte(enabled)
    if not kernel.SetFileInformationByHandle(msvcrt.get_osfhandle(f.fileno()), 4, ctypes.byref(flag), 1):
        raise ctypes.WinError(ctypes.get_last_error())

def _write(f, data):
    f.seek(0)
    if f.write(data) != len(data):
        raise OSError("文件写入不完整")
    f.truncate()
    os.fsync(f.fileno())

@contextmanager
def _created_folder(path):
    path.mkdir()
    identity = path.stat().st_ino
    try:
        yield
    except BaseException:
        if path.lstat().st_ino == identity:
            try:
                path.rmdir()
            except OSError:
                pass  # Another writer may have added its own files.
        raise

def commit(root, changes):
    # Hold every selected file before the first mutation. An existing sharing
    # violation, stale version or replaced directory cancels the batch.
    handles, created, altered = {}, [], []
    with ExitStack() as stack:
        parents = {str(root)}
        stack.enter_context(pinned_directory(root))
        for change in changes:
            path = Path(root) / relative(change.path)
            folder = Path(root)
            for part in path.relative_to(root).parts[:-1]:
                folder = folder/part
                if str(folder) not in parents:
                    if change.version is None and not os.path.lexists(folder):
                        stack.enter_context(_created_folder(folder))
                    stack.enter_context(pinned_directory(folder))
                    parents.add(str(folder))
            if change.version is None:
                if os.path.lexists(path):
                    raise Notice("目标文件已出现，请重新生成差异。")
            else:
                try:
                    f = stack.enter_context(opened(path, writable=True))
                except FileNotFoundError:
                    raise Notice("文件已被移走，请重新生成差异。") from None
                if read_content(f)[1] != change.version:
                    raise Notice("文件版本已变化，请重新生成差异。")
                handles[change.path] = f
        try:
            for change in changes:
                if change.version is None:
                    f = stack.enter_context(opened(Path(root)/change.path, writable=True, new=True))
                    created.append(f)
                    handles[change.path] = f
            for change in changes:
                f = handles[change.path]
                altered.append(change)
                if change.after is None:
                    _dispose(f, True)
                else:
                    _write(f, change.after)
        except BaseException:
            for change in reversed(altered):
                if change.version is not None:
                    f = handles[change.path]
                    if change.after is None:
                        _dispose(f, False)
                    else:
                        _write(f, change.before)
            for f in created:
                _dispose(f, True)
            raise

def prepare(root, operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 32:
        raise Notice("一次变更须包含 1 至 32 项操作。")
    changes, seen = [], set()
    dangerous = False
    def stage(name):
        name = relative(name)
        if name.casefold() in seen:
            raise Notice("同批中一个文件只能出现一次。")
        seen.add(name.casefold())
        data, version = snapshot_file(root, name)
        change = Change(name, data, version, None)
        changes.append(change)
        return change
    for item in operations:
        kind = item["op"]
        ch = stage(item["path"])
        if kind == "replace":
            old, new = item["old"].encode(), item["new"].encode()
            if old and ch.before and old not in ch.before and b"\r\n" in ch.before:
                old = old.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n")
                new = new.replace(b"\r\n",b"\n").replace(b"\n",b"\r\n")
            if not old or ch.before is None or ch.before.count(old) != 1:
                raise Notice("局部替换需要现有文件中唯一的原文。")
            ch.before.decode("utf-8-sig")
            if b"\0" in ch.before:
                raise Notice("局部替换仅支持文本文件。")
            dangerous |= ch.before.removeprefix(b"\xef\xbb\xbf").strip() == old.strip()
            ch.after = ch.before.replace(old, new, 1)
        elif kind == "write":
            dangerous |= ch.before is not None
            ch.after = item["text"].encode()
        elif kind in ("delete", "move"):
            if ch.before is None:
                raise Notice("源文件不存在。")
            if kind == "move":
                dest = stage(item["to"])
                dest.after = ch.before
                dangerous |= dest.before is not None
            else:
                dangerous = True
        else:
            raise Notice("未知文件变更类型。")
    changes = [ch for ch in changes if ch.before != ch.after]
    if any(ch.after is not None and len(ch.after)>MAX_FILE for ch in changes):
        raise Notice("修改稿超过单文件大小限制。")
    dangerous |= sum(ch.version is not None for ch in changes) > 1
    dangerous |= any(".git" in (p.lower() for p in PureWindowsPath(ch.path).parts) for ch in changes)
    return changes, dangerous


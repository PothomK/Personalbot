import ctypes
import difflib
import hashlib
import io
import msvcrt
import os
import re
import stat
from contextlib import ExitStack, contextmanager
from ctypes import wintypes as w
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath

from project import Notice
from file_policy import credential_path, credential_material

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

def compare_recorded_file(root,change):
    path=Path(root)/relative(change["path"])
    expected=change["after_hash"]
    try:
        with pinned_directory(path.parent), opened(path) as f:
            if expected is None:
                return "该路径已重新出现文件。"
            size=change.get("after_size")
            if size is None or os.fstat(f.fileno()).st_size==size:
                if hashlib.file_digest(f,"sha256").hexdigest()==expected:
                    return "当前文件内容与写回时一致。"
            return "当前文件内容与写回时不同。"
    except FileNotFoundError:
        return "文件仍已删除。" if expected is None else "写回后文件已删除或移走。"

@dataclass
class Change:
    path: str
    before: bytes | None
    version: tuple | None
    after: bytes | None

    def preview(self,*,record=False):
        action = "新增" if self.before is None else "删除" if self.after is None else "修改"
        old, new = self.before or b"", self.after or b""
        if credential_path(self.path) or any(credential_material(v.decode("utf-8","replace")) for v in (old,new)):
            return dict(path=self.path, action=action, diff=f"敏感文件 · {len(old)} → {len(new)} 字节，内容已隐藏")
        try:
            a, b = old.decode("utf-8"), new.decode("utf-8")
            if "\x00" in a+b:
                raise UnicodeError()
            delta = difflib.unified_diff(io.StringIO(a,newline="\n").readlines(), io.StringIO(b,newline="\n").readlines(),
                                         fromfile=self.path, tofile=self.path, n=3)
            diff = "".join(line if line.endswith("\n") else line+"\n\\ 文件结尾无换行\n" for line in delta)
            if not diff:
                diff = "空文件"
        except UnicodeError:
            diff = f"二进制文件 · {len(old)} → {len(new)} 字节\nSHA-256\n{hashlib.sha256(old).hexdigest()}\n→ {hashlib.sha256(new).hexdigest()}"
        result=dict(path=self.path, action=action, diff=diff)
        if record:
            result["before_hash"]=None if self.before is None else hashlib.sha256(self.before).hexdigest()
            result["after_hash"]=None if self.after is None else hashlib.sha256(self.after).hexdigest()
            if self.after is not None:
                result["after_size"]=len(self.after)
        return result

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
                pass
        raise

def commit(root, changes, *, on_applied=None):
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
            if on_applied:
                on_applied()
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

def reverse_text(content,diff):
    if diff=="空文件":
        return b""
    if not isinstance(diff,str) or not diff.startswith("--- "):
        raise Notice("仅可还原记录了完整文本差异的文件。")
    invalid="还原所需的文本差异不完整，请重新核对文件。"
    rows=io.StringIO(diff,newline="\n")
    rows.readline()
    if not rows.readline().startswith("+++ "):
        raise Notice(invalid)
    source=io.BytesIO(content)
    result=io.BytesIO()
    old_line=new_line=0
    row=rows.readline()
    if not row:
        raise Notice(invalid)
    while row:
        match=re.fullmatch(r"@@ -(\d{1,8})(?:,(\d{1,8}))? \+(\d{1,8})(?:,(\d{1,8}))? @@\n",row)
        if not match:
            raise Notice(invalid)
        start,removed,target,added=(int(value) for value in match.groups("1"))
        skip=target-(added>0)-new_line
        if skip<0 or old_line+skip!=start-(removed>0):
            raise Notice(invalid)
        for _ in range(skip):
            line=source.readline()
            if not line:
                raise Notice(invalid)
            result.write(line)
        old_line+=skip+removed
        new_line+=skip+added
        row=rows.readline()
        while row and not row.startswith("@@ "):
            sign,text=row[0],row[1:]
            if sign not in " +-":
                raise Notice(invalid)
            row=rows.readline()
            if row in ("\\ 文件结尾无换行\n","\\ No newline at end of file\n"):
                text=text.removesuffix("\n")
                row=rows.readline()
            data=text.encode()
            if sign!="-":
                if source.readline()!=data:
                    raise Notice(invalid)
                added-=1
            if sign!="+":
                result.write(data)
                removed-=1
        if added or removed or result.tell()>MAX_FILE:
            raise Notice(invalid)
    result.write(source.read())
    return result.getvalue()

def restore_change(root,path,records):
    if not records or credential_path(path) or ".git" in PureWindowsPath(path.lower()).parts:
        raise Notice("此文件没有可还原的普通文本变更。")
    current,version=snapshot_file(root,path)
    data=current
    digest=None if current is None else hashlib.sha256(current).hexdigest()
    for record in reversed(records):
        if "after_hash" not in record or "before_hash" not in record:
            raise Notice("旧的变更记录缺少文件指纹，无法还原。")
        if digest!=record["after_hash"]:
            raise Notice("磁盘文件已变化或写回记录不连续，已取消还原。")
        data=reverse_text(data or b"",record.get("diff"))
        if data==b"" and record["before_hash"] is None:
            data=None
        if data is not None and len(data)>MAX_FILE:
            raise Notice("还原后的内容超过单文件大小限制。")
        digest=None if data is None else hashlib.sha256(data).hexdigest()
        if digest!=record["before_hash"]:
            raise Notice("还原结果与原文件指纹不一致，已取消还原。")
    if data==current:
        raise Notice("这些改动相互抵消，无需还原。")
    return Change(path,current,version,data)

def replace_segments(before,edits):
    if before is None:
        raise Notice("局部替换需要已有文件，请先检查文件路径。")
    try:
        before.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise Notice("局部替换仅支持 UTF-8 文本文件。") from None
    if b"\0" in before:
        raise Notice("局部替换仅支持文本文件。")
    original=before.replace(b"\r\n",b"\n")
    ranges=[]
    for index,edit in edits:
        old=edit["old"].encode().replace(b"\r\n",b"\n")
        new=edit["new"].encode()
        if not old or b"\0" in new:
            raise Notice(f"第 {index} 项替换需要非空原文和有效的文本内容。")
        start=original.find(old)
        if start<0:
            raise Notice(f"第 {index} 项原文在修改前的文件中不存在，请重新读取后提交。")
        if original.find(old,start+1)>=0:
            raise Notice(f"第 {index} 项原文匹配多处，请补充上下文以定位唯一的原文。")
        ranges.append((start,start+len(old),index,new))

    cursor=0
    def advance(count):
        nonlocal cursor
        while count:
            end=cursor+count
            count=before.count(b"\r\n",cursor,end+1)
            cursor=end

    pieces=[]
    previous=0
    for start,end,index,new in sorted(ranges):
        if start<previous:
            raise Notice(f"第 {index} 项替换与另一处范围重叠，请合并后重新提交。")
        left=cursor
        advance(start-previous)
        pieces.append(before[left:cursor])
        if b"\n" in new:
            newline=before.find(b"\n",cursor)
            if newline<0:
                newline=before.rfind(b"\n")
            if newline>=0:
                ending=b"\r\n" if newline and before[newline-1]==13 else b"\n"
                new=new.replace(b"\r\n",b"\n").replace(b"\n",ending)
        pieces.append(new)
        advance(end-start)
        previous=end
    pieces.append(before[cursor:])
    return b"".join(pieces)


def prepare(root, operations):
    if not isinstance(operations, list) or not 1 <= len(operations) <= 32:
        raise Notice("一次变更须包含 1 至 32 项操作。")
    changes, seen, replacements = [], set(), {}
    def stage(name):
        name = relative(name)
        if name.casefold() in seen:
            raise Notice("同一文件仅允许多次局部替换，不能与覆盖、移动或删除混用。")
        seen.add(name.casefold())
        data, version = snapshot_file(root, name)
        change = Change(name, data, version, None)
        changes.append(change)
        return change
    for index,item in enumerate(operations,1):
        kind = item["op"]
        name=relative(item["path"])
        if kind == "replace":
            if name not in replacements:
                stage(name)
                replacements[name]=[]
            replacements[name].append((index,item))
            continue
        ch = stage(name)
        if kind == "write":
            ch.after = item["text"].encode()
        elif kind in ("delete", "move"):
            if ch.before is None:
                raise Notice("源文件不存在。")
            if kind == "move":
                dest = stage(item["to"])
                dest.after = ch.before
        else:
            raise Notice("未知文件变更类型。")
    for ch in changes:
        if ch.path in replacements:
            ch.after=replace_segments(ch.before,replacements[ch.path])
    changes = [ch for ch in changes if ch.before != ch.after]
    if any(ch.after is not None and len(ch.after)>MAX_FILE for ch in changes):
        raise Notice("修改稿超过单文件大小限制。")
    return changes


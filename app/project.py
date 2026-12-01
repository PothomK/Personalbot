"""Read-only project operations shared by the model and source viewer."""
import ctypes
from contextlib import contextmanager
import msvcrt
import os
import stat
from ctypes import wintypes
from pathlib import Path, PureWindowsPath

class Notice(ValueError):
    pass

def root_path(raw):
    p = Path(raw)
    if not raw or not p.is_absolute() or raw.startswith(("\\\\", "//")):
        raise Notice("请粘贴本机绝对目录路径。")
    p = p.resolve(strict=True)
    if not p.is_dir() or not p.drive.endswith(":"):
        raise Notice("请选择本机磁盘目录。")
    return str(p)

def within(root, p):
    if not p.is_relative_to(root):
        raise Notice("路径超出当前项目。")
    return p

def resolve(root, rel):
    if not root:
        raise Notice("当前话题尚未关联项目。")
    rel = PureWindowsPath(rel)
    if rel.anchor or any(part == ".." or ":" in part or rel.__class__(part).is_reserved()
                         for part in rel.parts):
        raise Notice("请使用项目内相对路径。")
    return within(Path(root), (Path(root) / rel).resolve(strict=True))

def number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Notice(f"请使用 {low} 至 {high} 的整数。")
    return value

def lines(root, path, start=1, count=50):
    start = number(start, 1, 10000000)
    count = number(count, 1, 200)
    rel = path
    path = resolve(root, rel)
    with checked_open(root, rel) as f:
        return collect_lines(f, path.relative_to(root).as_posix(), start, count)

@contextmanager
def checked_open(root, rel):
    path = resolve(root, rel)
    if not path.is_file():
        raise Notice("请选择文本文件。")
    with path.open("rb") as f:
        # Check the opened handle too, in case the path changed after resolution.
        buf = ctypes.create_unicode_buffer(32768)
        length = ctypes.windll.kernel32.GetFinalPathNameByHandleW(
            wintypes.HANDLE(msvcrt.get_osfhandle(f.fileno())), buf, len(buf), 0)
        if not 0 < length < len(buf):
            raise Notice("无法确认文件位置。")
        within(Path(root), Path(buf.value.removeprefix("\\\\?\\")))
        yield f

def collect_lines(f, rel, start, count):
    result, total = [], 0
    for idx in range(1, start + count):
        raw = f.readline(65537)
        if not raw:
            break
        if len(raw) > 65536 or b"\x00" in raw:
            raise Notice("二进制文件或单行过长。")
        if idx >= start:
            total += len(raw)
            if total > 16000:
                raise Notice("结果过大，请缩小读取行数后重读。")
            result.append(raw.decode("utf-8-sig", errors="replace").rstrip("\r\n"))
    return {"path": rel, "start": start, "lines": result}

def listing(root, path="."):
    directory = resolve(root, path)
    items = []
    for p in directory.iterdir():
        if p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            continue
        items.append(p.name + ("/" if p.is_dir() else ""))
        if len(items) == 201:
            break
    return {"entries": sorted(items[:200]), "truncated": len(items) > 200}

def search(root, query, path="."):
    if not isinstance(query, str) or not query.strip():
        raise Notice("请输入搜索文本。")
    directory = resolve(root, path)
    if not directory.is_dir():
        raise Notice("搜索路径应为目录。")
    hits, seen = [], 0
    for parent, dirs, files in os.walk(directory):
        dirs[:] = [d for d in dirs if d not in {".git","node_modules","__pycache__"}
                   and not (Path(parent,d).lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)]
        for name in files:
            seen += 1
            if seen > 800:
                return {"matches": hits, "truncated": True}
            p = Path(parent, name)
            if p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or p.stat().st_size > 512000:
                continue
            try:
                rel = p.relative_to(root).as_posix()
                with checked_open(root, rel) as f:
                    for i, raw in enumerate(f, 1):
                        if b"\0" in raw:
                            break
                        s = raw.decode("utf8", errors="replace")
                        if query.casefold() in s.casefold():
                            hits.append({"path": rel, "line": i, "text": s.strip()[:220]})
                            if len(hits) >= 25:
                                return {"matches": hits, "truncated": True}
            except (OSError, ValueError):
                continue
    return {"matches": hits, "truncated": False}



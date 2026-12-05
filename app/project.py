"""Read-only project operations shared by the model and source viewer."""
from contextlib import contextmanager
import ctypes
import os
import stat
from pathlib import Path

class Notice(ValueError):
    pass

def root_path(raw):
    p = Path(raw)
    if not raw or not p.is_absolute() or raw.startswith(("\\\\", "//")):
        raise Notice("请粘贴本机绝对目录路径。")
    p = p.resolve(strict=True)
    if not p.is_dir() or not p.drive.endswith(":") or ctypes.windll.kernel32.GetDriveTypeW(p.anchor) not in (2,3,5,6):
        raise Notice("请选择本机磁盘目录。")
    from workspace import canonical_directory
    return canonical_directory(p)

def resolve(root, rel):
    from workspace import relative
    if not root:
        raise Notice("当前话题尚未关联项目。")
    # Preserve the original component chain so the pinned handles can reject
    # every junction, including links to case-distinct neighbouring directories.
    return Path(root) if rel=="." else Path(root)/relative(rel)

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
    from workspace import opened, pinned_directory
    path = resolve(root, rel)
    with pinned_directory(path.parent), opened(path) as f:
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
    from workspace import pinned_directory
    directory = resolve(root, path)
    items = []
    with pinned_directory(directory):
        for p in directory.iterdir():
            if p.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                continue
            items.append(p.name + ("/" if p.is_dir() else ""))
            if len(items) == 201:
                break
    return {"entries": sorted(items[:200]), "truncated": len(items) > 200}

def search(root, query, path="."):
    from file_policy import credential_path
    from workspace import pinned_directory
    if not isinstance(query, str) or not query.strip():
        raise Notice("请输入搜索文本。")
    directory = resolve(root, path)
    if not directory.is_dir():
        raise Notice("搜索路径应为目录。")
    hits, seen = [], 0
    pending = [directory]
    while pending:
        parent = pending.pop()
        with pinned_directory(parent):
            files = []
            for p in parent.iterdir():
                if credential_path(p.relative_to(root).as_posix()):
                    continue
                s = p.lstat()
                if s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                if stat.S_ISDIR(s.st_mode):
                    if p.name not in {".git","node_modules","__pycache__"}:
                        pending.append(p)
                elif s.st_size <= 512000:
                    files.append(p.name)
        for name in files:
            seen += 1
            if seen > 800:
                return {"matches": hits, "truncated": True}
            p = Path(parent, name)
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



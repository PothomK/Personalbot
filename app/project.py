from contextlib import closing, contextmanager
from collections import deque
import ctypes
from fnmatch import fnmatchcase
import heapq
import io
from itertools import islice
import os
import re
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
    return Path(root) if rel=="." else Path(root)/relative(rel)

def number(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Notice(f"请使用 {low} 至 {high} 的整数。")
    return value

def source_version(f):
    info=os.fstat(f.fileno())
    return f"{info.st_dev:x}-{info.st_ino:x}-{info.st_size:x}-{info.st_mtime_ns:x}"

def lines(root, path, start=1, count=50, *, page=False,from_end=False,selection_version=None):
    start = number(start, 1, 10000000)
    count = number(count, 1, 10000 if selection_version is not None else 200)
    rel = path
    path = resolve(root, rel)
    with checked_open(root, rel) as f:
        if page or selection_version is not None:
            version=source_version(f)
            if selection_version is not None and version!=selection_version:
                raise Notice("文件已变化，请重新选择要复制的行。")
        data=collect_lines(f,path.relative_to(root).as_posix(),start,count,page=page,from_end=from_end,
                           byte_limit=1024*1024 if selection_version is not None else 16000)
        if page:
            data["version"]=version
        if selection_version is not None and len(data["lines"])!=count:
            raise Notice("选区已超出文件范围，请重新选择。")
        return data

@contextmanager
def checked_open(root, rel):
    from workspace import opened, pinned_directory
    path = resolve(root, rel)
    with pinned_directory(path.parent), opened(path) as raw, io.BufferedReader(raw) as f:
        yield f

def literal_pattern(query,*,case_sensitive=False,whole_word=False,multiline=False):
    if not isinstance(query,str) or not query.strip() or len(query)>200 or not multiline and ("\n" in query or "\r" in query):
        raise Notice("请输入 200 字符以内的单行查找文字。")
    if type(case_sensitive) is not bool or type(whole_word) is not bool:
        raise Notice("查找选项无效，请重新选择。")
    pattern=re.escape(query)
    if whole_word:
        pattern=r"(?<!\w)"+pattern+r"(?!\w)"
    return re.compile(pattern,0 if case_sensitive else re.IGNORECASE)

def source_text(root,path,action):
    from file_policy import credential_material
    limit=2*1024*1024
    with checked_open(root,path) as f:
        version=source_version(f)
        raw=f.read(limit+1)
        if len(raw)>limit:
            raise Notice(f"{action}支持最大 2 MiB 的文本文件。")
        if version!=source_version(f):
            raise Notice("文件已变化，请重新查找。")
    if b"\0" in raw or (len(raw)>65536 and any(len(line)>65536 for line in io.BytesIO(raw))):
        raise Notice("二进制文件或单行过长。")
    text=raw.decode("utf-8-sig",errors="replace").replace("\n\ufeff","\n")
    if credential_material(text):
        raise Notice(f"此文件含有凭据内容，已关闭{action}。")
    return text,version

def source_matches(root,path,query,*,case_sensitive=False,whole_word=False):
    pattern=literal_pattern(query,case_sensitive=case_sensitive,whole_word=whole_word)
    text,version=source_text(root,path,"文件内查找")
    matches=[]
    line=1
    previous=column=0
    for match in pattern.finditer(text):
        if len(matches)==2000:
            return dict(matches=matches,truncated=True,version=version)
        offset=match.start()
        breaks=text.count("\n",previous,offset)
        if breaks:
            line+=breaks
            previous=text.rfind("\n",previous,offset)+1
            column=0
        column+=len(text[previous:offset].encode("utf-16-le"))//2
        matches.append((line,column))
        previous=offset
    return dict(matches=matches,truncated=False,version=version)

def skip_source_lines(f,count):
    carried=0
    while count:
        block=f.read(65536)
        if not block:
            return
        breaks=block.count(b"\n")
        if breaks>=count:
            unread=len(block.split(b"\n",count)[-1])
            if unread:
                f.seek(-unread,1)
                block=block[:-unread]
            breaks=count
        first=block.find(b"\n")
        initial=len(block) if first<0 else first+1
        if b"\x00" in block or carried+initial>65536:
            raise Notice("二进制文件或单行过长。")
        carried=carried+len(block) if first<0 else len(block)-block.rfind(b"\n")-1
        count-=breaks

def collect_lines(f, rel, start, count, *, page=False,from_end=False,byte_limit=16000):
    chunks,total=deque(),0
    more=False
    first=1
    if start>1024 and f.seekable():
        skip_source_lines(f,start-1)
        first=start
    for idx in range(first, start + count):
        raw = f.readline(65537)
        if not raw:
            break
        if len(raw) > 65536 or b"\x00" in raw:
            raise Notice("二进制文件或单行过长。")
        if idx >= start:
            if total+len(raw)>byte_limit:
                if not page:
                    raise Notice("结果过大，请缩小读取行数后重读。")
                if chunks and not from_end:
                    more=True
                    break
                while chunks and total+len(raw)>byte_limit:
                    total-=len(chunks.popleft())
                    start+=1
            chunks.append(raw)
            total+=len(raw)
    result=dict(path=rel,start=start,lines=[raw.decode("utf-8-sig",errors="replace").rstrip("\r\n") for raw in chunks])
    if page:
        result["has_more"]=more or bool(f.read(1))
    return result

def entry_name(child):
    try:
        info=child.stat(follow_symlinks=False)
    except OSError:
        return None
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return None
    if stat.S_ISDIR(info.st_mode):
        return child.name+"/"
    return child.name if stat.S_ISREG(info.st_mode) else None


def listing(root, path=".", after=None):
    from workspace import pinned_directory
    directory = resolve(root, path)
    if after is not None and (not isinstance(after,str) or len(after)>256):
        raise Notice("目录位置无效，请重新列出目录。")
    with pinned_directory(directory),os.scandir(directory) as children:
        entries=(entry_name(child) for child in children)
        page=heapq.nsmallest(201,(name for name in entries if name and (after is None or name>after)))
    if len(page)>200:
        return dict(entries=page[:200],truncated=True,after=page[199])
    return dict(entries=page,truncated=False)

def folder_prefix(root,parent):
    relative=parent.relative_to(root)
    return relative.as_posix()+"/" if relative.parts else ""

def visible_entry(prefix,child):
    from file_policy import credential_path
    path=prefix+child.name
    if child.name.casefold()==".git" or credential_path(path):
        return None
    name=entry_name(child)
    return prefix+name if name else None

def directory_page(root,parent,after):
    from workspace import pinned_directory
    if after is not None and (not isinstance(after,str) or len(after)>32768):
        raise Notice("文件列表位置无效，请重新打开目录。")
    def order(path):
        return (not path.endswith("/"),path.casefold(),path)
    cursor=order(after) if after is not None else None
    with pinned_directory(parent),os.scandir(parent) as children:
        prefix=folder_prefix(root,parent)
        entries=(visible_entry(prefix,child) for child in children)
        page=heapq.nsmallest(81,(p for p in entries if p and (cursor is None or order(p)>cursor)),key=order)
    return dict(entries=page[:80],after=page[79] if len(page)>80 else None)

def abbreviation_score(filename,query):
    folded=filename.casefold()
    offset=boundaries=0
    for letter in query:
        index=folded.find(letter,offset)
        if index<0:
            return None
        if (index==0 or not folded[index-1].isalnum()
                or len(folded)==len(filename) and filename[index].isupper() and filename[index-1].islower()):
            boundaries+=1
        offset=index+1
    return -boundaries,offset,len(folded)

def file_suggestions(root, prefix, *, paged=False, after=None,files_only=False):
    from file_policy import credential_path
    from workspace import pinned_directory
    if not isinstance(prefix,str) or len(prefix)>500 or "\\" in prefix:
        raise Notice("请输入工作区相对路径。")
    directory,_,query=prefix.rpartition("/")
    if prefix.startswith("/") or any(part in (".","..",".git") for part in directory.casefold().split("/")) or credential_path(directory):
        raise Notice("请选择工作区内的普通目录。")
    parent=resolve(root,directory or ".")
    query=query.casefold()
    if not query:
        if files_only:
            raise Notice("请在行号前指定文件名。")
        if paged:
            return directory_page(root,parent,after)
        with pinned_directory(parent),os.scandir(parent) as children:
            base=folder_prefix(root,parent)
            visible=(p for child in children if (p:=visible_entry(base,child)))
            return sorted(islice(visible,80),key=lambda path:(not path.endswith("/"),path.casefold()))
    words=query.split()
    abbreviate=len(query)>=3 and query.isalpha()
    limited=False
    def order(path,score=None):
        bare=path.rstrip("/")
        filename=bare.rpartition("/")[2]
        name=filename.casefold()
        folded=path.casefold()
        if name==query: rank=0
        elif name.startswith(query): rank=1
        elif query in name: rank=2
        elif len(words)>1 and all(word in folded for word in words): rank=3
        elif abbreviate and not path.endswith("/"):
            rank=4
            score=score or abbreviation_score(filename,query)
            if not score: return None
        else: return None
        return rank,score or (),bare.count("/"),not path.endswith("/"),folded,path

    cursor=None
    if after is not None:
        if (not paged or not isinstance(after,dict) or after.get("prefix")!=prefix
                or after.get("files_only",False)!=files_only
                or not isinstance(after.get("path"),str) or len(after["path"])>32768):
            raise Notice("文件查找条件已变化，请重新查找。")
        cursor=order(after["path"])
        if cursor is None:
            raise Notice("文件查找位置无效，请重新查找。")
    def ranked():
        nonlocal limited
        pending=deque([parent])
        seen=0
        try_abbreviation=abbreviate and (cursor is None or cursor[0]==4)
        while pending:
            folder=pending.popleft()
            try:
                with pinned_directory(folder),os.scandir(folder) as children:
                    base=folder_prefix(root,folder)
                    for child in children:
                        seen+=1
                        if folder!=parent and seen>4000:
                            limited=True
                            return
                        name=child.name.casefold()
                        descend=len(query)>=2 and seen<=4000
                        score=None
                        if try_abbreviation and query[0] in name and query[-1] in name and query not in name:
                            score=abbreviation_score(child.name,query)
                        if query not in name and len(words)<2 and not score:
                            if not descend:
                                if seen>4000 and len(query)>=2: limited=True
                                continue
                            try:
                                if not child.is_dir(follow_symlinks=False): continue
                            except OSError:
                                continue
                        path=visible_entry(base,child)
                        if path is None:
                            continue
                        is_dir=path.endswith("/")
                        if is_dir and name not in {"node_modules","__pycache__",".venv","venv"}:
                            if descend: pending.append(Path(child.path))
                            elif len(query)>=2: limited=True
                        if is_dir and (files_only or folder!=parent):
                            continue
                        key=order(path,score)
                        if key is None:
                            continue
                        if cursor is not None and (cursor[0]==4)!=(key[0]==4):
                            continue
                        if key[0]!=4:
                            try_abbreviation=False
                        if cursor is None or key>cursor:
                            yield key
            except (OSError,Notice):
                if folder==parent:
                    raise
    matches=heapq.nsmallest(81,ranked())
    if matches and matches[0][0]!=4:
        matches=[item for item in matches if item[0]!=4]
    result=[item[-1] for item in matches[:80]]
    if not paged:
        return result
    next_page=dict(prefix=prefix,path=result[-1]) if len(matches)>80 else None
    if next_page and files_only: next_page["files_only"]=True
    return dict(entries=result,after=next_page,limited=limited,approximate=bool(matches and matches[0][0]==4))

def folded_excerpt(text, needle):
    folded=text.casefold()
    first=folded.find(needle)
    if first<0:
        return None
    offset,end=first,first+len(needle)
    if len(folded)!=len(text):
        total=0
        for index,char in enumerate(text):
            previous=total
            total+=len(char.casefold())
            if previous<=first<total:
                offset=index
            if total>=end:
                end=index+1
                break
    start=max(0,offset-55)
    snippet=text[start:max(start+220,min(end,offset+220))].strip()
    return snippet,offset,end


def literal_excerpt(text,pattern):
    first=pattern.search(text)
    if not first:
        return None
    start=max(0,first.start()-55)
    end=max(start+220,first.end())
    fragment=text[start:end]
    end=max(first.end(),start+len(fragment.rstrip()))
    start=min(first.start(),start+len(fragment)-len(fragment.lstrip()))
    return text[start:end],first.start(),first.end(),start

def preview_spans(text,pattern,excerpt):
    snippet,first,_,start=excerpt
    end=start+len(snippet)
    spans=[]
    previous=start
    offset=0
    for item in pattern.finditer(text,first,end+1):
        if item.end()>end:
            break
        offset+=len(text[previous:item.start()].encode("utf-16-le"))//2
        previous=item.end()
        stop=offset+len(item.group().encode("utf-16-le"))//2
        spans.append((offset,stop))
        offset=stop
    return spans

def search_lines(f,rel,skip,needle,pattern,*,preview=False):
    from file_policy import credential_material
    for i, raw in enumerate(f, 1):
        if b"\0" in raw:
            break
        if i<=skip:
            continue
        s = raw.decode("utf-8-sig", errors="replace")
        excerpt=literal_excerpt(s,pattern) if pattern else folded_excerpt(s,needle)
        if excerpt is None:
            continue
        hit={"path":rel,"line":i,"text":excerpt[0]}
        if credential_material(s):
            if preview:
                continue
            hit["sensitive"]=True
        if preview:
            hit["match"]=s[excerpt[1]:excerpt[2]]
            hit["spans"]=preview_spans(s,pattern,excerpt)
        yield hit


def filename_filter(pattern,directory_prefix):
    if not isinstance(pattern,str) or not pattern.strip() or len(pattern)>240:
        raise Notice("请输入 240 个字符以内的文件匹配规则。")
    parts=pattern.replace("\\","/").removeprefix("./").casefold().split("/")
    if (any(part in {"",".",".."} for part in parts) or len(parts)>32
            or any(ord(char)<32 or char in ':<>|"' for char in pattern)):
        raise Notice("请使用相对目录和文件名，例如 src/**/*.py。")
    def matches(rel,*,folder=False):
        if len(parts)==1:
            return folder or fnmatchcase(rel.rpartition("/")[2].casefold(),parts[0])
        names=rel[len(directory_prefix):].casefold().split("/")
        i=j=0
        star=None
        while i<len(names):
            if j<len(parts) and parts[j]=="**":
                star=j
                resume=i
                j+=1
            elif j<len(parts) and fnmatchcase(names[i],parts[j]):
                i+=1
                j+=1
            elif star is not None:
                resume+=1
                i=resume
                j=star+1
            else:
                return False
        if folder:
            return j<len(parts) or star is not None
        return all(part=="**" for part in parts[j:])
    return matches


def workspace_files(root,directory,prior,*,matches=None,max_size=None,include_prior=False):
    from file_policy import credential_path
    from workspace import pinned_directory
    def order(name):
        return name.casefold(),name
    cursor=None
    if prior is not None:
        if not prior.startswith(folder_prefix(root,directory)):
            raise Notice("目录已变化，请重新搜索。")
        *parents,name=prior.split("/")
        cursor=tuple(map(order,parents)),order(name)
    pending = [directory]
    while pending:
        parent = pending.pop()
        prefix=folder_prefix(root,parent)
        parents=tuple(map(order,parent.relative_to(root).parts))
        with pinned_directory(parent):
            files,children=[],[]
            with os.scandir(parent) as entries:
                for entry in entries:
                    try:
                        info=entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                        continue
                    name=entry.name
                    if stat.S_ISDIR(info.st_mode):
                        if name.casefold() in {".git","node_modules","__pycache__"}:
                            continue
                        if cursor and parents+(order(name),)<cursor[0][:len(parents)+1]:
                            continue
                        if matches and not matches(prefix+name,folder=True):
                            continue
                        if not credential_path(prefix+name):
                            children.append(name)
                    elif stat.S_ISREG(info.st_mode) and (max_size is None or info.st_size<=max_size):
                        if cursor and ((parents,order(name))<cursor or not include_prior and prefix+name==prior):
                            continue
                        if name.casefold()!=".git" and not credential_path(prefix+name):
                            files.append(name)
            pending.extend(parent/name for name in sorted(children,key=order,reverse=True))
            for name in sorted(files,key=order):
                yield prefix+name


def find_files(root,pattern,path=".",after=None):
    from file_policy import credential_path
    from workspace import opened, relative
    directory=resolve(root,path)
    if ".git" in Path(path.casefold()).parts or credential_path(path):
        raise Notice("请选择工作区内的普通目录。")
    matches=filename_filter(pattern,folder_prefix(root,directory))
    if after is not None and (not isinstance(after,str) or len(after)>32768):
        raise Notice("查找位置无效，请重新搜索。")
    prior=relative(after) if after is not None else None
    entries=[]
    with closing(workspace_files(root,directory,prior,matches=matches)) as paths:
        for scanned,rel in enumerate(paths,1):
            if scanned>4000:
                return dict(entries=entries,truncated=True,after=previous,scan_limit=True)
            previous=rel
            if not matches(rel):
                continue
            try:
                with opened(resolve(root,rel)):
                    if len(entries)==80:
                        return dict(entries=entries,truncated=True,after=entries[-1])
                    entries.append(rel)
            except (OSError,ValueError):
                continue
    return dict(entries=entries,truncated=False)


def search(root, query, path=".", *, preview=False, after=None, include=None, case_sensitive=False, whole_word=False):
    from file_policy import credential_path
    from workspace import opened, relative
    if not isinstance(query, str) or not query.strip():
        raise Notice("请输入搜索文本。")
    needle=query.casefold()
    pattern=prior=None
    if preview or case_sensitive is not False or whole_word is not False:
        pattern=literal_pattern(query,case_sensitive=case_sensitive,whole_word=whole_word)
    if preview:
        if ".git" in Path(path.casefold()).parts or credential_path(path):
            raise Notice("此目录不提供工作区预览。")
    directory=resolve(root,path)
    matches=filename_filter(include,folder_prefix(root,directory)) if include is not None else None
    if after is not None:
        if not isinstance(after,dict) or not isinstance(after.get("path"),str) or len(after["path"])>32768:
            raise Notice("查找位置无效，请重新搜索。")
        prior=relative(after["path"])
        resume_line=number(after.get("line"),0,10_000_000)
    hits,seen=[],0
    with closing(workspace_files(root,directory,prior,matches=matches,max_size=512000,include_prior=True)) as paths:
        for scanned,rel in enumerate(paths,1):
            if scanned>4000:
                return dict(matches=hits,truncated=True,after=dict(path=rel,line=0),scan_limit=True)
            if matches and not matches(rel):
                continue
            skip=resume_line if rel==prior else 0
            seen+=1
            if seen>800:
                return dict(matches=hits,truncated=True,after=dict(path=rel,line=0),scan_limit=True)
            try:
                with opened(resolve(root,rel)) as raw_file,io.BufferedReader(raw_file) as f:
                    if os.fstat(f.fileno()).st_size>512000:
                        continue
                    for hit in search_lines(f,rel,skip,needle,pattern,preview=preview):
                        if len(hits)==25:
                            return dict(matches=hits,truncated=True,after=dict(path=rel,line=hit["line"]-1))
                        hits.append(hit)
            except (OSError,ValueError):
                continue
    return {"matches": hits, "truncated": False}



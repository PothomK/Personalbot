import argparse
import base64
import ctypes
import hashlib
import json
import msvcrt
import os
import re
import threading
import time
import webbrowser
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as StandardServer
from pathlib import Path
from file_policy import credential_material,credential_path

import memory
import channels
import agent
import attachments
import operations
import provider
import skills
import extensions
import webtools
import ui_auth
from project import (Notice, checked_open, file_suggestions, find_files, folded_excerpt, lines, literal_excerpt,
                     literal_pattern, number, root_path, search, source_matches, source_version)
from storage import (DATA, LAST_TURN, archive_topic, base_settings, change_history, change_range, change_source, db, defer_large_diffs, delete_topic, initialize, move_topic, history_window, historical_page, topic_effort,
                     last_model_usage,model_editor_revision,model_stamp,model_usage_summary,new_topic, quote_turn, READING_SIZES, recorded_source_line, reference_root, remember_topic, rename_topic, set_access, settings, state, topic)

WEB = Path(__file__).parent / "web"

def workspace_view_root(tid,epoch):
    with db() as c:
        current=topic(c,tid)
        if not current["root"] or current["archived"] or epoch!=current["epoch"]:
            raise Notice("工作区已变化，请重新选择文件。")
        return current["root"]

def match_options(args):
    return dict(case_sensitive=args.get("case_sensitive",False),whole_word=args.get("whole_word",False))

def check_preview_path(path):
    if ".git" in Path(path.casefold()).parts or credential_path(path):
        raise Notice("此文件不提供工作区预览。")

def workspace_markdown(root,path,version):
    check_preview_path(path)
    if Path(path).suffix.lower() not in {".md",".markdown",".mdown",".mkd"}:
        raise Notice("请选择 Markdown 文件。")
    limit=256*1024
    with checked_open(root,path) as source:
        if source_version(source)!=version:
            raise Notice("文件已变化，请重新打开后预览。")
        data=source.read(limit+1)
    if len(data)>limit:
        raise Notice("文档超过 256 KiB，请分段查看源码。")
    try:
        text=data.decode("utf-8-sig").replace("\r\n","\n")
    except UnicodeDecodeError:
        raise Notice("预览需要 UTF-8 编码的 Markdown 文件。") from None
    if "\0" in text or "\r" in text or text.count("\n")>=10000:
        raise Notice("文档行数或编码不适合预览，请分段查看源码。")
    if credential_material(text):
        raise Notice("文档含有凭据内容，已隐藏。")
    return text

def workspace_media(root,path):
    check_preview_path(path)
    name=Path(path).name
    suffix=Path(name).suffix.lower().lstrip(".")
    if suffix not in attachments.IMAGE_TYPES and suffix not in {"pdf","docx"}:
        raise Notice("请选择图片、PDF 或 Word 文档。")
    with checked_open(root,path) as source:
        info=os.fstat(source.fileno())
        if info.st_size>attachments.FILE_LIMIT:
            raise Notice("图片或文档超过 8 MiB，无法预览。")
        data=source.read(attachments.FILE_LIMIT+1)
        if len(data)!=info.st_size:
            raise Notice("文件正在变化，请重新打开。")
    preview=None
    if suffix in attachments.IMAGE_TYPES:
        if not attachments.valid_image(suffix,data):
            raise Notice("图片内容与文件格式不符。")
        mime=attachments.IMAGE_TYPES[suffix]
    else:
        kind,mime,body,note=attachments.parse(name,data,{})
        if credential_material(body):
            raise Notice("文档正文含有凭据内容，已隐藏。")
        preview=attachments.preview_pages(kind,body,note)
    return dict(name=name,mime=mime,data=base64.b64encode(data).decode("ascii"),
                modified=info.st_mtime_ns//1_000_000,preview=preview)

def source_page(root,path,args,start):
    check_preview_path(path)
    if "symbols" in args:
        from source_symbols import outline
        return outline(root,path,args["symbols"])
    if "find" in args:
        return source_matches(root,path,args["find"],**match_options(args))
    before=args.get("before")
    if "range_end" in args:
        start=number(start,1,10_000_000)
        end=number(args["range_end"],start,10_000_000)
        version=args.get("version")
        if not isinstance(version,str) or before is not None:
            raise Notice("请重新打开文件并选择要复制的行。")
        data=lines(root,path,start,end-start+1,selection_version=version)
    elif before is not None:
        end=number(before,2,10_000_000)
        start=max(1,end-27)
        data=lines(root,path,start,end-start,page=True,from_end=True)
    else:
        data=lines(root,path,start,27,page=True)
    if credential_material("\n".join(data["lines"])):
        raise Notice("此段含有凭据内容，已隐藏。")
    if "locate" in args and data["lines"]:
        line=data["lines"][0]
        match=literal_pattern(args["locate"],**match_options(args)).search(line)
        if match:
            data["hit"]=dict(index=len(line[:match.start()].encode("utf-16-le"))//2,text=match.group())
    return data

def compare_source_lines(data,recorded):
    kind,text,needle=recorded
    matches={}
    pattern=literal_pattern(needle["query"],**match_options(needle)) if kind=="literal" else None
    for i,value in enumerate(data["lines"],data["start"]):
        if kind=="line":
            if value==text:
                matches[i]=None
            continue
        excerpt=literal_excerpt(value,pattern) if pattern else folded_excerpt(value,needle) if needle else None
        if excerpt and excerpt[0]==text:
            first,end=excerpt[1:3]
            column=len(value[:first].encode("utf-16-le"))//2
            matches[i]=dict(index=column,text=value[first:end])
        elif not pattern and value.strip()[:220]==text:
            matches[i]=None
    return matches


def revision_receipt(c,tid,turn,submission):
    row=c.execute("""select topic from topic_quotes
                     where source_topic=? and source_turn=? and request_id=? and revised=1""",
                  (tid,turn,submission)).fetchone()
    return row[0] if row else None

def profile_revision(config):
    return hashlib.sha256(json.dumps(config,sort_keys=True,separators=(",",":")).encode()).hexdigest()

def check_model_editor(c,args):
    if "editor_revision" in args and args["editor_revision"]!=model_editor_revision(c):
        raise Notice("模型配置已变化，请重新载入后再操作。")

def advance_model_editor(c,args):
    revision=uuid.uuid4().hex
    c.execute("insert or replace into settings values('model_editor_revision',?)",(revision,))
    return dict(editor_revision=revision) if "editor_revision" in args else True

def selected_profile(c,profile,args):
    row=c.execute("select config from model_profiles where id=?",(profile,)).fetchone()
    if not row:
        raise Notice("这项模型连接已移除，请重新打开模型连接。")
    config=json.loads(row[0])
    if "revision" in args and args["revision"]!=profile_revision(config):
        raise Notice("模型配置已变化，请重新打开模型连接。")
    return config

def picker_state(c,tid):
    selected=c.execute("select profile from topic_models where topic=?",(tid,)).fetchone()
    base=base_settings(c,tid)
    profile=selected[0] if selected else None
    choice=topic_effort(c,tid,base)
    return dict(profile=profile,choice=choice,revision=profile_revision([profile,base,choice]))


def revise_turn(c,tid,args):
    turn=number(args.get("turn"),1,LAST_TURN)
    question=args.get("text")
    if not isinstance(question,str) or not question.strip():
        raise Notice("请输入改写后的提问。")
    question=question.strip()
    if question.startswith("!") or question.startswith("/") and question.split(maxsplit=1)[0]!="/plan":
        raise Notice("改写分支支持普通提问和 /plan 规划。")
    if question=="/plan":
        raise Notice("请在 /plan 后写下要规划的任务。")
    if agent.reply_target(question):
        raise Notice("续写只在原对话中可用，请写出新的规划要求。")
    ids=args.get("attachments",[])
    if (not isinstance(ids,list) or len(ids)>8 or any(type(i) is not int for i in ids) or len(set(ids))!=len(ids)):
        raise Notice("请选择原提问的附件。")
    if args.get("model_stamp")!=model_stamp(settings(c,tid)):
        raise Notice("模型连接已变化，请核对后重新打开改写窗口。")
    child=quote_turn(c,tid,turn,args.get("epoch"),args["submission_id"],branch=True,revise=True)
    agent.start(c,child,question,False,[dict(copy_id=i) for i in ids],revision=True)
    return child


def pick_workspace():
    from ctypes import wintypes as w
    class BrowseInfo(ctypes.Structure):
        _fields_ = [("hwndOwner",w.HWND),("pidlRoot",ctypes.c_void_p),
                    ("pszDisplayName",w.LPWSTR),("lpszTitle",w.LPCWSTR),("ulFlags",w.UINT),
                    ("lpfn",ctypes.c_void_p),("lParam",w.LPARAM),("iImage",ctypes.c_int)]
    ole, shell = ctypes.windll.ole32, ctypes.windll.shell32
    if ole.CoInitializeEx(None,2) not in (0,1):
        raise Notice("无法打开 Windows 目录选择器。")
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    try:
        display = ctypes.create_unicode_buffer(260)
        info = BrowseInfo(pszDisplayName=ctypes.cast(display,w.LPWSTR),
                          lpszTitle="选择 Personalbot 工作区",ulFlags=0x51 | 0x200)
        pidl = shell.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return None
        try:
            path = ctypes.create_unicode_buffer(32768)
            if not shell.SHGetPathFromIDListEx(ctypes.c_void_p(pidl),path,len(path),0):
                raise Notice("请选择本机磁盘上的目录。")
            return root_path(path.value)
        finally:
            ole.CoTaskMemFree(ctypes.c_void_p(pidl))
    finally:
        ole.CoUninitialize()

def change_workspace(c, name, a):
    root = a.get("root")
    if not isinstance(root, str) or not root:
        raise Notice("请选择工作区。")
    members = c.execute("select id,archived from topics where root=? order by id", (root,)).fetchall()
    if not members:
        raise Notice("此工作区已移除。")
    if name == "rename_workspace":
        title = a.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip().splitlines()) != 1:
            raise Notice("请输入非空的单行工作区名称。")
        c.execute("insert or replace into workspace_names(root,title) values(?,?)", (root,title.strip()))
        return True
    if name == "archive_workspace":
        members = [row for row in members if not row["archived"]]
    ids = [row["id"] for row in members]
    if not ids or ids != a.get("topics"):
        raise Notice("工作区内的对话已变更，请刷新后重试。")
    for tid in ids:
        operations.check_idle(c,tid)
        if c.execute("select 1 from turns where topic=? and status='running'",(tid,)).fetchone():
            raise Notice("工作区内有正在运行的对话，请等回复结束后重试。")
    for tid in ids:
        next_id = archive_topic(c,tid,True) if name == "archive_workspace" else delete_topic(c,tid)
    if name == "delete_workspace":
        c.execute("delete from workspace_names where root=?", (root,))
    return next_id

def related_topic_ids(c,tid):
    start=topic(c,tid)["id"]
    rows=c.execute("""with recursive family(id) as (
        values(?)
        union select q.source_topic from topic_quotes q join family f on q.topic=f.id
        union select q.topic from topic_quotes q join family f on q.source_topic=f.id
    ) select t.id from family f join topics t on t.id=f.id""",(start,))
    return [row[0] for row in rows]

def question_index(c,tid,a):
    current=topic(c,tid)
    if current["epoch"]!=a.get("epoch"):
        raise Notice("对话已变化，请重新打开提问记录。")
    kind=a.get("kind","all")
    order=a.get("order","newest")
    query=a.get("query","")
    if order not in ("newest","oldest") or kind not in ("all","local","unfinished","plans"):
        raise Notice("请选择有效的提问类型和顺序。")
    if not isinstance(query,str) or "\0" in query:
        raise Notice("查找文字无效。")
    pattern=literal_pattern(query.strip()) if query.strip() else None
    oldest=order=="oldest"
    cursor=number(a.get("cursor",0 if oldest else LAST_TURN),0,LAST_TURN)
    if kind=="plans":
        rows=agent.completed_plans(c,tid,current["root"],cursor,oldest=oldest)
    else:
        bound,direction=(">","asc") if oldest else ("<","desc")
        condition={"local":"and origin='local'","unfinished":"and status in ('stopped','partial','error')"}.get(kind,"")
        rows=c.execute(f"""select id,question from turns where topic=? and id{bound}? {condition}
            order by id {direction}""",(tid,cursor))
    items=[]
    for row in rows:
        question=row["question"]
        preview=row["answer"] if kind=="plans" else ""
        field="excerpt"
        hit=literal_excerpt(question,pattern) if pattern else None
        if pattern and not hit:
            hit=literal_excerpt(preview,pattern)
            if not hit:
                continue
            field="preview"
        if len(items)==40:
            return dict(items=items,more=True)
        item=dict(id=row["id"],excerpt=question[:160],clipped=len(question)>160)
        if preview:
            item["preview"]=preview[:100]+("…" if len(preview)>100 else "")
        if hit:
            excerpt,start,end,offset=hit
            source=question if field=="excerpt" else preview
            item[field]=("…" if offset else "")+excerpt+("…" if offset+len(excerpt)<len(source) else "")
            if field=="excerpt":
                item["clipped"]=False
            item["highlight"]=dict(field=field,offset=start-offset+bool(offset),length=end-start)
        items.append(item)
    return dict(items=items,more=False)

def search_messages(c,tid,a):
    query = a.get("query")
    if not isinstance(query,str) or "\0" in query or not 1 <= len(query.strip()) <= 200:
        raise Notice("请输入 1 至 200 个字符。")
    field=a.get("field","all")
    if field not in ("all","question","answer","input","clarification","attachment"):
        raise Notice("请选择有效的消息类型。")
    scope=a.get("scope","all")
    before=a.get("before",(1<<63)-1)
    if scope not in ("all","topic","workspace","family") or type(before) is not int or not 0<before<1<<63:
        raise Notice("消息搜索范围或位置无效。")
    text=query.strip()
    options=match_options(a)
    pattern=literal_pattern(text,multiline=True,**options)
    params={"q":text,"before":before}
    fixed=text if options["case_sensitive"] else max("".join(
        ch if ch.lower()==ch.upper() else "\0" for ch in text).split("\0"),key=len)
    exact=fixed==text and not options["whole_word"]
    if not exact:
        def match_position(value):
            hit=pattern.search(value) if isinstance(value,str) else None
            return hit.start()+1 if hit else 0
        c.create_function("message_pos",1,match_position,deterministic=True)
    params["fixed"]=fixed
    def position(column):
        if exact: return f"instr({column},:q)"
        if fixed: return f"case when instr({column},:fixed)>0 then message_pos({column}) else 0 end"
        return f"message_pos({column})"
    condition=""
    if scope=="topic":
        params["topic"]=topic(c,tid)["id"]
        condition+=" and topic=:topic"
    elif scope=="family":
        params["family"]=json.dumps(related_topic_ids(c,tid))
        condition+=" and topic in (select value from json_each(:family))"
    elif scope=="workspace":
        params["root"]=topic(c,tid)["root"]
        if "search_root" in a and a["search_root"]!=params["root"]:
            raise Notice("工作区已变化，请重新搜索。")
        condition+=" and topic in (select id from topics where root is :root)"

    hits={}
    def include(rows):
        for row in rows:
            hits.setdefault(row["id"],dict(row))

    if field in ("all","question","answer"):
        question=position("question") if field!="answer" else "0"
        answer=position("answer") if field!="question" else "0"
        rows = c.execute(f"""select id,topic,
            case when qi>0 then 'question' else 'answer' end as field,
            min(18,(case when qi>0 then qi else ai end)-1) as match_offset,
            case when qi>0 then substr(question,qi,length(:q)) else substr(answer,ai,length(:q)) end as matched,
            case when qi>0 then substr(question,max(1,qi-18),max(96,length(:q)+32))
                 else substr(answer,max(1,ai-18),max(96,length(:q)+32)) end as snippet
            from (select id,topic,question,answer,{question} as qi,
                  {answer} as ai from turns where id<:before {condition})
            where qi>0 or ai>0 order by id desc limit 41""", params)
        include(rows)
    if field in ("all","input"):
        notes=c.execute(f"""select i.turn as id,i.topic,i.id as input_id,'input' as field,
            min(18,{position("i.text")}-1) as match_offset,
            substr(i.text,{position("i.text")},length(:q)) as matched,
            substr(i.text,max(1,{position("i.text")}-18),max(96,length(:q)+32)) as snippet
            from turn_inputs i join (select min(id) as chosen from turn_inputs where turn<:before {condition}
                and {position("text")}>0 group by turn order by turn desc limit 41)
            on i.id=chosen""",params)
        include(notes)
    if field in ("all","clarification"):
        decisions=c.execute(f"""with plans as (
            select id,topic,events from turns where id<:before and substr(question,1,5)='/plan' {condition}
            ), choices as (
            select p.id,p.topic,j.key,j.value ->> '$.prompt_id' as input_id,
                j.value ->> '$.question' as asked,j.value ->> '$.response' as replied
            from plans p,json_each(p.events) j where j.value ->> '$.tool'='request_user_input'
                and json_type(j.value,'$.prompt_id')='text'
            ), found as (
            select *,{position("asked")} as qi,{position("replied")} as ai from choices
            ), ranked as (
            select *,row_number() over (partition by id order by key) as rank,
                case when qi>0 then asked else replied end as body,
                case when qi>0 then qi else ai end as pos from found where qi>0 or ai>0
            )
            select id,topic,input_id,'clarification' as field,min(18,pos-1) as match_offset,substr(body,pos,length(:q)) as matched,
                substr(body,max(1,pos-18),max(96,length(:q)+32)) as snippet
            from ranked where rank=1 order by id desc limit 41""",params)
        include(decisions)
    if field in ("all","attachment"):
        names=c.execute(f"""select a.turn as id,chosen.topic,a.id as input_id,'attachment' as field,
            min(18,{position("a.name")}-1) as match_offset,
            substr(a.name,{position("a.name")},length(:q)) as matched,
            substr(a.name,max(1,{position("a.name")}-18),max(96,length(:q)+32)) as snippet
            from attachments a join (
                select min(f.id) as file_id,t.topic from attachments f join turns t on t.id=f.turn
                where f.turn<:before {condition} and {position("f.name")}>0
                group by f.turn order by f.turn desc limit 41
            ) chosen on a.id=chosen.file_id""",params)
        include(names)
    ordered=sorted(hits,reverse=True)
    return dict(matches=[hits[k] for k in ordered[:40]],more=len(ordered)>40)

def dispatch(name, a):
    tid = a.get("topic")
    if name.startswith("memory_"):
        return memory.dispatch(name,a)
    if name.startswith("channel_"):
        return channels.dispatch(name,a)
    if name.startswith("skills_"):
        return skills.dispatch(name,a)
    if name.startswith("ext_"):
        return extensions.dispatch(name,a)
    if name in webtools.ACTIONS:
        return webtools.dispatch(name,a)
    if name.startswith("terminal_"):
        return operations.terminal_api(name,a)
    if name == "state":
        snapshot = state(tid,a.get("from_turn"),recover_selection=a.get("recover_selection") is True,
                         recent=a.get("recent") is True,include=a.get("include"),read_marks=a.get("read_marks") is True,
                         known_catalog=a.get("known_catalog"),known_queue=a.get("known_queue"),known_tail=a.get("known_tail"),
                         defer_diffs=a.get("defer_diffs") is True,usage_meter=a.get("usage_meter") is True)
        agent.add_stream_preview(snapshot,a.get("known_preview"))
        return dict(snapshot, presets=provider.PRESETS, sandbox=operations.terminal.config())
    if name in ("earlier_turns","history_page"):
        before=a.get("before")
        with db() as c:
            c.execute("begin")
            if type(before) is not int or not c.execute("select 1 from turns where topic=? and id=?", (tid,before)).fetchone():
                raise Notice("对话记录已变化，请刷新后重试。")
            if name=="history_page":
                page=historical_page(c,tid,a.get("anchor"),a.get("direction"),before)
            else:
                turns,earlier=history_window(c,tid,before-1)
                target=a.get("include")
                page=(historical_page(c,tid,target,"around",before)
                      if type(target) is int and turns and target<turns[0]["id"] else dict(turns=turns,has_earlier=earlier))
            return defer_large_diffs(page,topic(c,tid)["root"]) if a.get("defer_diffs") is True else page
    if name=="topic_files":
        with db() as c:
            c.execute("begin")
            if topic(c,tid)["epoch"]!=a.get("epoch"):
                raise Notice("对话已变化，请重新打开文件列表。")
            return attachments.file_index(c,tid,a)
    if name=="question_index":
        with db() as c:
            c.execute("begin")
            return question_index(c,tid,a)
    if name=="search_messages":
        with db() as c:
            c.execute("begin")
            return search_messages(c,tid,a)
    if name in {"file_suggestions","workspace_search","workspace_find"}:
        epoch=a.get("epoch")
        root=workspace_view_root(tid,epoch)
        if name=="file_suggestions":
            entries=file_suggestions(root,a.get("prefix",""),paged=a.get("paged") is True,
                                     after=a.get("after"),files_only=a.get("files_only") is True)
        else:
            from workspace import relative
            folder=a.get("folder","")
            path="." if folder=="" else relative(folder)
            if name=="workspace_find":
                entries=find_files(root,a.get("pattern"),path,after=a.get("after"))
            else:
                entries=search(root,a.get("query"),path,preview=True,after=a.get("after"),include=a.get("include"),**match_options(a))
        if workspace_view_root(tid,epoch)!=root:
            raise Notice("工作区已变化，请重新选择文件。")
        return entries
    if name=="restore_preview":
        with db() as c:
            c.execute("begin")
            result=operations.restore_file(c,tid,a)
        workspace_view_root(tid,a.get("epoch"))
        return result
    if name=="check_recorded_file":
        from workspace import compare_recorded_file,relative
        path=relative(a.get("path"))
        turn=number(a.get("turn"),1,LAST_TURN)
        epoch=a.get("epoch")
        with db() as c:
            c.execute("begin")
            detail=change_history(c,tid,epoch,"",LAST_TURN,turn)
            recorded=next((ch for ch in reversed(detail["changes"]) if ch["path"]==path),None)
            if recorded is None or "after_hash" not in recorded:
                raise Notice("这次变更未记录可供核对的文件指纹。")
            if "expected" in a and recorded["after_hash"]!=a["expected"]:
                raise Notice("这轮对该文件有更新的写回，请重新打开改动。")
            if topic(c,tid)["archived"]:
                raise Notice("请先恢复对话再核对工作区文件。")
        root=detail["source_root"]
        comparison=compare_recorded_file(root,recorded)
        with db() as c:
            current=topic(c,tid)
            if current["archived"] or current["epoch"]!=epoch or current["root"]!=root:
                raise Notice("工作区已变化，请重新打开改动。")
        return comparison
    if name=="change_range":
        first=number(a.get("first"),1,LAST_TURN)
        last=number(a.get("last"),1,LAST_TURN)
        with db() as c:
            c.execute("begin")
            return change_range(c,tid,a.get("epoch"),first,last)
    if name in {"change_history","change_detail"}:
        turn=None
        event_index=None
        if name=="change_detail":
            turn=number(a.get("turn"),1,LAST_TURN)
            if "event" in a:
                event_index=number(a["event"],0,1_000_000)
        with db() as c:
            c.execute("begin")
            if turn is not None and "source_topic" in a:
                source=number(a["source_topic"],1,LAST_TURN)
                destination=change_source(c,tid,a.get("epoch"),source,a.get("source_epoch"))
                detail=change_history(c,source,destination["epoch"],a.get("query",""),a.get("before",LAST_TURN),turn,event_index)
                return dict(detail,source_title=destination["title"],source_epoch=destination["epoch"])
            if name=="change_history" and a.get("workspace") is True:
                return change_history(c,tid,a.get("epoch"),a.get("query",""),a.get("before",LAST_TURN),workspace=True)
            return change_history(c,tid,a.get("epoch"),a.get("query",""),a.get("before",LAST_TURN),turn,event_index)
    if name=="turn_status":
        turn=number(a.get("turn"),1,LAST_TURN)
        with db() as c:
            row=c.execute("""select id,status,started_at,finished_at,source_root,usage
                             from turns where topic=? and id=?""",(tid,turn)).fetchone()
            if not row or row["started_at"]!=a.get("started_at"):
                raise Notice("这次执行已变化，请重新选择。")
            result=dict(row)
            if row["usage"]:
                result["usage"]=json.loads(row["usage"])
                result["usage"].pop("stamp",None)
            return result
    if name=="chat_status":
        with db() as c:
            c.execute("begin")
            t=topic(c,tid)
            turn,_,usage=last_model_usage(c,tid)
            cfg=settings(c,tid)
            return dict(root=t["root"],access=t["access"],model=cfg.get("model"),reasoning_effort=cfg.get("reasoning_effort"),
                        chat_budget=cfg.get("chat_budget",provider.DEFAULT_CHAT_BUDGET),
                        call_limit=cfg.get("call_limit",provider.DEFAULT_CALL_LIMIT),
                        count=c.execute("select count(*) from turns where topic=?",(tid,)).fetchone()[0],
                        turn=turn,usage=usage,usage_summary=model_usage_summary(c,tid))
    if name == "pick_workspace":
        return pick_workspace()
    if name == "approval":
        return operations.decide(tid,a["id"],a["allow"],a.get("paths",[]))
    if name == "download_attachment":
        with db() as c:
            return attachments.download(c,tid,a["id"])
    if name=="preview_attachment":
        with db() as c:
            return attachments.preview_text(c,tid,a["id"],a.get("offset",0))
    if name=="preview_upload":
        return attachments.preview_upload(a)
    if name in {"workspace_preview","workspace_media","workspace_markdown"}:
        from workspace import relative
        path=relative(a.get("path"))
        epoch=a.get("epoch")
        root=workspace_view_root(tid,epoch)
        if name=="workspace_markdown":
            data=workspace_markdown(root,path,a.get("version"))
        elif name=="workspace_media":
            data=workspace_media(root,path)
        else:
            data=source_page(root,path,a,a.get("start",1))
        if workspace_view_root(tid,epoch)!=root:
            raise Notice("工作区已变化，请重新选择文件。")
        return data
    if name == "preview":
        cited=number(a["line"],1,10_000_000)
        with db() as c:
            c.execute("begin")
            epoch=topic(c,tid)["epoch"]
            root = reference_root(c,tid,a.get("turn"),a["path"],a["line"])
            paged=any(key in a for key in ("start","before","range_end","find","symbols"))
            recorded=None if paged else recorded_source_line(c,tid,a["turn"],root,a["path"],a["line"])
        start=a.get("start",max(1,cited-12))
        data=source_page(root,a["path"],a,start)
        if not paged and data["has_more"] and start+len(data["lines"])<=cited:
            start=cited
            data=source_page(root,a["path"],{},start)
        with db() as c:
            c.execute("begin")
            if topic(c,tid)["epoch"]!=epoch or reference_root(c,tid,a.get("turn"),a["path"],cited)!=root:
                raise Notice("对话工作区或权限已变化，请重新打开引用。")
        if paged:
            return data
        present=len(data["lines"])>cited-start
        if not recorded and not present:
            raise Notice("磁盘上的文件已变化，引用行不存在。")
        anchor=cited if present else None
        comparison="unknown"
        if recorded:
            matches=compare_source_lines(data,recorded)
            if cited in matches:
                comparison="same"
            elif len(matches)==1 and len(recorded[1].strip())>=4:
                comparison,anchor="nearby",next(iter(matches))
            else:
                comparison="changed" if present else "removed"
            if matches.get(anchor):
                data["match"]=matches[anchor]
        return dict(data,anchor=anchor,comparison=comparison)
    if name == "test":
        with db() as c:
            c.execute("begin")
            check_model_editor(c,a)
            if "profile" in a:
                profile=number(a["profile"],1,LAST_TURN)
                cfg=selected_profile(c,profile,a)
            else:
                cfg=settings(c)
        if not cfg:
            raise Notice("请先保存模型配置。")
        return provider.probe(cfg)
    if name=="model_profiles":
        with db() as c:
            c.execute("begin")
            profiles=[dict(id=row["id"],config=json.loads(row["config"])) for row in
                      c.execute("select id,config from model_profiles order by model collate nocase,base")]
            if a.get("picker") is True:
                current=topic(c,tid)
                if current["archived"] or current["epoch"]!=a.get("epoch"):
                    raise Notice("此对话已变化，请重新打开选择器。")
                profiles.insert(0,dict(id=None,config=settings(c)))
                for entry in profiles:
                    entry["revision"]=profile_revision(entry["config"])
                return dict(entries=profiles,stamp=model_stamp(settings(c,tid)),**picker_state(c,tid))
            if a.get("usage") is True or a.get("editor") is True:
                topics={}
                for profile,tid in c.execute("select profile,topic from topic_models order by topic desc"):
                    topics.setdefault(profile,[]).append(tid)
                for profile in profiles:
                    profile["topics"]=topics.get(profile["id"],[])
                    profile["revision"]=profile_revision(profile["config"])
            if a.get("editor") is True:
                return dict(profiles=profiles,config=settings(c),editor_revision=model_editor_revision(c))
            return profiles
    if name=="submission_received":
        with db() as c:
            return bool(c.execute("select 1 from local_submissions where topic=? and id=?",(tid,a.get("submission_id"))).fetchone())
    if name=="revision_received":
        with db() as c:
            return revision_receipt(c,tid,a.get("turn"),a.get("submission_id"))
    submission=a.get("submission_id") if name in {"chat","queue_followup","steer_wait","remove_followup","restore_apply","revise_turn"} else None
    if name=="revise_turn" and not submission:
        raise Notice("请重新打开改写窗口。")
    if name=="restore_apply" and not submission:
        raise Notice("请重新打开还原预览。")
    if submission is not None:
        try:
            if not isinstance(submission,str) or str(uuid.UUID(submission))!=submission:
                raise ValueError
        except ValueError:
            raise Notice("发送标识无效，请重新打开话题。") from None
        digest=hashlib.sha256(json.dumps([name,a],sort_keys=True,separators=(",",":")).encode()).hexdigest()
    with db() as c:
        c.execute("begin immediate")
        if submission is not None:
            previous=c.execute("select topic,digest from local_submissions where id=?",(submission,)).fetchone()
            if previous:
                if previous["topic"]!=tid or previous["digest"]!=digest:
                    raise Notice("此发送标识已对应其他内容，请重新确认消息。")
                if name=="revise_turn":
                    child=revision_receipt(c,tid,a.get("turn"),submission)
                    if not child:
                        raise Notice("之前创建的分支已删除。")
                    return child
                return True
            c.execute("insert into local_submissions(id,topic,digest) values(?,?,?)",(submission,tid,digest))
        if name=="revise_turn":
            return revise_turn(c,tid,a)
        if name=="restore_apply":
            return operations.restore_file(c,tid,a,apply=True)
        if name in ("answer_plan_question","stop_turn","stop_wait","steer_wait"):
            interrupted=None
            if name=="stop_turn":
                interrupted=agent.stop_turn(c,tid,a.get("turn"),a.get("attempt"))
            elif name=="stop_wait":
                interrupted=agent.stop_wait(c,tid,a.get("turn"),a.get("token"))
            elif name=="steer_wait":
                interrupted=agent.steer_wait(c,tid,a.get("turn"),a.get("epoch"),a.get("token"),a.get("text"),revision=a.get("revision"))
            else:
                agent.answer_plan_question(c,tid,a.get("turn"),a.get("epoch"),a.get("token"),a.get("text"))
            c.commit()
            if interrupted:
                provider.interrupt_request(interrupted)
            else:
                agent.notify_planners()
            return True
        if name in {"attach","move","access","chat","archive","delete_topic"} and "epoch" in a and topic(c,tid)["epoch"]!=a["epoch"]:
            raise Notice("对话的工作区或权限已变化，请刷新后重试。")
        if name in {"move","archive","access","attach"}:
            operations.check_idle(c,tid)
        if name in {"chat","queue_followup"} and "model_stamp" in a and a["model_stamp"]!=model_stamp(settings(c,tid)):
            raise Notice("此对话的模型连接已变化，请核对当前模型后重新发送。")
        if name in {"settings","save_model_profile"}:
            check_model_editor(c,a)
            cfg = provider.config(a["provider"],a["base"],a["model"],a.get("vision"),a.get("stream",False),
                                  a.get("chat_budget",provider.DEFAULT_CHAT_BUDGET),a.get("reasoning_effort"),a.get("stream_usage",False),
                                  a.get("call_limit",provider.DEFAULT_CALL_LIMIT))
            if name=="settings":
                c.execute("insert or replace into settings values('model',?)",(json.dumps(cfg),))
            else:
                c.execute("""insert into model_profiles(base,model,config) values(?,?,?) on conflict(base,model)
                             do update set config=excluded.config""",(cfg["base"],cfg["model"],json.dumps(cfg)))
            result=advance_model_editor(c,a)
            if a.get("key"):
                provider.put_key(cfg["credential"],a["key"])
            return result
        elif name in ("select_model","set_topic_effort"):
            t=topic(c,tid)
            if t["archived"] or t["epoch"]!=a.get("epoch") or a.get("previous")!=model_stamp(settings(c,tid)):
                raise Notice("此对话或模型连接已变化，请重新打开选择器。")
            if "picker_revision" in a and a["picker_revision"]!=picker_state(c,tid)["revision"]:
                raise Notice("此对话的模型配置已变化，请重新打开选择器。")
            if c.execute("select 1 from turns where topic=? and status='running'",(tid,)).fetchone():
                raise Notice("本轮结束后可以切换模型。")
            operations.check_idle(c,tid)
            if name=="set_topic_effort":
                cfg=base_settings(c,tid)
                if not cfg or a.get("prior_choice")!=topic_effort(c,tid,cfg):
                    raise Notice("对话推理设置已变化，请重新打开选择器。")
                choice=a["choice"]
                if choice is None:
                    c.execute("delete from topic_efforts where topic=?",(tid,))
                elif choice=="" or choice in provider.REASONING_EFFORTS:
                    c.execute("insert or replace into topic_efforts values(?,?,?,?)",(tid,cfg["base"],cfg["model"],choice))
                else:
                    raise Notice("推理强度选项无效。")
                return True
            profile=a.get("profile")
            if profile is None:
                c.execute("delete from topic_models where topic=?",(tid,))
            elif type(profile) is int and c.execute("select 1 from model_profiles where id=?",(profile,)).fetchone():
                c.execute("insert or replace into topic_models values(?,?)",(tid,profile))
            else:
                raise Notice("找不到所选模型连接。")
            if "target_revision" in a and a["target_revision"]!=profile_revision(base_settings(c,tid)):
                raise Notice("所选模型配置已变化，请重新打开选择器。")
            c.execute("delete from topic_efforts where topic=?",(tid,))
        elif name=="delete_model_profile":
            check_model_editor(c,a)
            profile=number(a.get("profile"),1,LAST_TURN)
            if "revision" in a:
                selected_profile(c,profile,a)
            if c.execute("select 1 from topic_models where profile=? limit 1",(profile,)).fetchone():
                raise Notice("仍有对话使用这项配置，请先切换相应对话的模型。")
            c.execute("delete from model_profiles where id=?",(profile,))
            return advance_model_editor(c,a)
        elif name == "settings_section":
            section = a.get("section")
            if section not in ("config","appearance","preferences","archivedChats","webToolsDialog","plugins","channelPanel","localPanel"):
                raise Notice("设置分类无效。")
            c.execute("insert or replace into settings values('settings_section',?)",(section,))
        elif name=="send_shortcut":
            shortcut=a.get("value")
            if shortcut not in ("enter","ctrl_enter"):
                raise Notice("请选择列表中的发送快捷键。")
            c.execute("insert or replace into settings values('send_shortcut',?)",(shortcut,))
        elif name=="reading_size":
            field,size=a.get("field"),a.get("size")
            if field=="reset":
                c.execute("delete from settings where name in ('font_prose','font_code','reading_width','reading_theme')")
            elif field=="theme" and size in ("dark","light","system"):
                c.execute("insert or replace into settings values('reading_theme',?)",(size,))
            elif field=="width" and size in ("standard","wide"):
                c.execute("insert or replace into settings values('reading_width',?)",(size,))
            elif isinstance(field,str) and field in READING_SIZES and type(size) is int and size in READING_SIZES[field][1]:
                c.execute("insert or replace into settings values(?,?)",("font_"+field,str(size)))
            else:
                raise Notice("请选择列表中的阅读选项。")
        elif name=="mark_read":
            turn=number(a.get("turn"),1,LAST_TURN)
            if not c.execute("select 1 from turns where topic=? and id=? and status!='running'",(tid,turn)).fetchone():
                raise Notice("请重新打开这轮对话。")
            c.execute("update topics set read_through=? where id=? and read_through<?",(turn,tid,turn))
        elif name == "new":
            root = root_path(a["root"]) if a.get("root") else None
            if "from_topic" in a:
                source=topic(c,a["from_topic"])
                if source["archived"] or source["epoch"]!=a.get("epoch") or source["root"]!=root:
                    raise Notice("来源对话或工作区已变化，请核对后重新创建。")
            return new_topic(c,root,activate=a.get("activate") is not False)
        elif name in {"quote_turn","branch_turn"}:
            return quote_turn(c,tid,a.get("turn"),a.get("epoch"),a.get("request_id"),branch=name=="branch_turn")
        elif name == "delete_topic":
            return delete_topic(c, tid)
        elif name in {"rename_workspace","archive_workspace","delete_workspace"}:
            return change_workspace(c,name,a)
        elif name == "rename_topic":
            return rename_topic(c,tid,a.get("title"),a.get("previous_title"))
        elif name == "pin_topic":
            pinned = a.get("pinned")
            if type(pinned) is not bool or topic(c,tid)["archived"]:
                raise Notice("只能固定或取消固定当前列表中的对话。")
            c.execute("update topics set pinned=? where id=?", (pinned,tid))
        elif name == "move":
            return move_topic(c,tid,root_path(a["root"]))
        elif name == "archive":
            return archive_topic(c,tid,a["archived"])
        elif name == "access":
            return set_access(c,tid,a["access"])
        elif name == "select":
            destination=topic(c,tid)
            if "history_from" in a:
                origin=a["history_from"]
                change_source(c,number(origin["topic"],1,LAST_TURN),origin.get("epoch"),tid,origin.get("source_epoch"))
            if "search_root" in a and destination["root"]!=a["search_root"]:
                raise Notice("对话已转移到其他工作区，请重新搜索。")
            if "search_family" in a and destination["id"] not in related_topic_ids(c,number(a["search_family"],1,LAST_TURN)):
                raise Notice("对话来源已变化，请重新搜索。")
            remember_topic(c,tid)
        elif name == "attach":
            root = root_path(a["root"])
            old = topic(c,tid)["root"]
            if old and old!=root:
                return new_topic(c,root)
            return move_topic(c,tid,root)
        elif name == "queue_followup":
            agent.queue_followup(c,tid,a.get("turn"),a.get("epoch"),a.get("text"),paused=a.get("paused",False))
        elif name == "set_queue_paused":
            agent.set_queue_paused(c,tid,a.get("epoch"),a.get("queue_stamp"),a.get("paused"))
        elif name == "edit_followup":
            return agent.edit_followup(c,tid,a.get("epoch"),a.get("revision"),a.get("text"),
                                       position=a.get("position"),stamp=a.get("queue_stamp"))
        elif name == "remove_followup":
            if not c.execute("delete from followups where topic=? and revision=?",
                             (tid,a.get("revision"))).rowcount:
                raise Notice("待发消息已变化，请刷新后再操作。")
        elif name == "chat":
            if a.get("retry") and "turn" in a:
                last=c.execute("select max(id) from turns where topic=?",(tid,)).fetchone()[0]
                if last!=a["turn"]:
                    raise Notice("话题的最近轮次已改变，请重新选择要重试的消息。")
            agent.start(c,tid,a.get("text","").strip(),a.get("retry"),a.get("files"),a.get("direct_network",False))
        elif name == "preference":
            owner = memory.scope(c,tid)[0] if tid is not None else "local"
            if a.get("delete"):
                c.execute("delete from prefs where id=? and owner=?",(a["id"],owner))
            else:
                value = a["text"].strip()
                if not 0<len(value)<=800:
                    raise Notice("偏好长度应在 1 至 800 字之间。")
                c.execute("update prefs set text=? where id=? and owner=?",(value,a["id"],owner))
            memory.sync_preferences(c,owner)
        else:
            raise Notice("未知操作。")
    return True

class ThreadingHTTPServer(StandardServer):
    request_queue_size = 64

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.auth = ui_auth.Sessions()
        self.address = "127.0.0.1:" + str(self.server_port)

    def browser_url(self):
        return ui_auth.launch_url("http://" + self.address, self.auth.key)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def reply_json(self,code,payload):
        data=json.dumps(payload,ensure_ascii=False,separators=(",",":")).encode("utf-8","backslashreplace")
        self.reply(code,data,"application/json")
    def reply(self,code,data,kind):
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Opener-Policy","same-origin")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Content-Length",str(len(data)))
        try:
            self.end_headers()
            self.wfile.write(data)
        except (BrokenPipeError,ConnectionResetError,ConnectionAbortedError):
            self.close_connection=True
    def valid_host(self):
        return self.headers.get("Host")==self.server.address
    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        files = {"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
        files["/startup.js"] = "startup.js", "text/javascript"
        files["/marked.umd.js"] = "marked.umd.js", "text/javascript"
        files["/prism.min.js"] = "prism.min.js", "text/javascript"
        for module in ("operations","attachments","skills","extensions","terminal","webtools","apps","markdown","sidebar","channels","settings"):
            for ext,mime in (("js","text/javascript"),("css","text/css")):
                filename = module + "." + ext
                files["/"+filename] = filename,mime
        item = files.get(self.path)
        if not item or not (WEB/item[0]).is_file():
            return self.send_error(404)
        self.reply(200,(WEB/item[0]).read_bytes(),item[1]+"; charset=utf-8")
    def do_POST(self):
        if not (self.valid_host() and self.headers.get("X-Personalbot")=="1" and
                self.headers.get("Origin") in (None,"http://"+self.server.address)):
            return self.send_error(403)
        if self.path != "/api/session" and not self.server.auth.allows(self.headers.get("X-Personalbot-Session")):
            message = {"error":"请重新双击 Personalbot 打开本机工作台。"}
            return self.reply_json(403,message)
        try:
            length = int(self.headers.get("Content-Length","0"))
            limit = attachments.REQUEST_LIMIT if self.path in ("/api/chat","/api/skills_preview") else 100000
            if self.path=="/api/preview_upload":
                limit=4*((attachments.FILE_LIMIT+2)//3)+4096
            if not 0 < length <= limit or not self.path.startswith("/api/"):
                raise Notice("请求无效。")
            args = json.loads(self.rfile.read(length))
            name = self.path[5:]
            if name=="session":
                if length > 512:
                    raise Notice("启动凭据无效。")
                result = self.server.auth.issue("http://" + self.server.address,args.get("ticket"))
            elif name=="quit":
                result = True
                threading.Thread(target=self.server.shutdown,daemon=True).start()
            else:
                result = dispatch(name,args)
            code,payload = 200,{"result":result}
        except Exception as e:
            code,payload = 400,{"error":str(e) if isinstance(e,Notice) else "操作失败，请检查输入或项目是否仍可访问。"}
        self.reply_json(code,payload)

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser",action="store_true")
    args = parser.parse_args()
    DATA.mkdir(parents=True,exist_ok=True)
    address = DATA/"instance.txt"
    lock = (DATA/"instance.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        for _ in range(60):
            try:
                url = address.read_text()
                if not url.startswith("http://127.0.0.1:") or not url[17:].isdigit():
                    raise ValueError()
                browser_url = ui_auth.local_browser_url(DATA,url)
                if not args.no_browser:
                    webbrowser.open(browser_url)
                return
            except (OSError,ValueError):
                time.sleep(0.1)
        raise Notice("已有实例占用当前配置，无法取得本机登录凭据。若旧版仍在运行，请先退出旧版，再双击 Personalbot。")
    initialize()
    channels.start()
    stop_memory = threading.Event()
    threading.Thread(target=memory.idle_scan,args=(stop_memory,),daemon=True).start()
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.address = "127.0.0.1:"+str(server.server_port)
        url = "http://"+server.address
        ui_auth.save_instance(DATA, url, server.auth.key)
        tmp = address.with_suffix(".tmp")
        tmp.write_text(url)
        tmp.replace(address)
        if not args.no_browser:
            threading.Timer(0.15,webbrowser.open,args=[server.browser_url()]).start()
        try:
            server.serve_forever()
        finally:
            stop_memory.set()
            channels.stop()
            address.unlink(missing_ok=True)
            ui_auth.clear_instance(DATA)
    lock.close()

if __name__=="__main__":
    try:
        main()
    except Notice as exc:
        ctypes.windll.user32.MessageBoxW(None,str(exc),"Personalbot",16)
    except Exception:
        ctypes.windll.user32.MessageBoxW(None,"Personalbot 启动失败，请检查用户数据目录是否可写，或稍后重试。","Personalbot",16)

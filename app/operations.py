"""Workspace tool orchestration. Only the browser can redeem a pending approval."""
import os
import json
import io
import zipfile
import base64
import secrets
import stat
import tempfile
import threading
from contextlib import contextmanager, nullcontext
from pathlib import Path

import terminal
from project import Notice
from storage import db, topic
from workspace import Change, commit, pinned_directory, prepare, relative, root_identity, snapshot_file

EDIT = {"type":"function","function":{"name":"edit_files","description":
    "Submit all intended edits together. replace uses unique literal old/new, write uses text, move uses to, delete uses path.",
    "parameters":{"type":"object","properties":{"operations":{"type":"array","items":{"type":"object",
    "properties":{k:{"type":"string"} for k in ("op","path","old","new","text","to")},
    "required":["op","path"],"additionalProperties":False}}},"required":["operations"],"additionalProperties":False}}}
SHELL = {"type":"function","function":{"name":"run_terminal","description":
    "Run a command once in an isolated Windows PowerShell workspace, offline by default. Request network only if necessary. Explain purpose.",
    "parameters":{"type":"object","properties":{"command":{"type":"string"},"purpose":{"type":"string"},
    "network":{"type":"boolean"}},"required":["command","purpose"],"additionalProperties":False}}}

pending = {}
lock = threading.Lock()
# These are reproducible/transient artifacts or repository administration data.
OMIT = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}

class Scope:
    def __init__(self, row):
        self.tid, self.root, self.epoch = row["id"], row["root"], row["epoch"]
        self.identity = root_identity(self.root) if self.root else None

    def check(self, c, write=False):
        row = topic(c, self.tid)
        if row["root"] != self.root or row["epoch"] != self.epoch or row["archived"]:
            raise Notice("话题的工作区或权限已变化，本次工具操作已停止。")
        if write and row["access"] != "write":
            raise Notice("当前工作区为只读。")
        if self.root and self.identity != root_identity(self.root):
            raise Notice("工作区目录已更换，请重新选择。")

    @contextmanager
    def guard(self, write=False):
        with db() as c, pinned_directory(self.root) if self.root else nullcontext():
            c.execute("begin immediate")
            self.check(c, write)
            yield

def decide(tid, token, allow, paths):
    if type(allow) is not bool or not isinstance(paths,list) or any(not isinstance(p,str) for p in paths):
        raise Notice("审批参数无效。")
    with lock:
        entry = pending.get(token)
        if not entry or tid != entry["scope"].tid or entry["ready"].is_set():
            raise Notice("这次审批已失效。")
        if allow and (not set(paths) <= entry["paths"] or
                      entry["kind"] in ("edit","chat_files") and set(paths) != entry["paths"]):
            raise Notice("批准范围与预览不一致。")
        entry["decision"] = list(dict.fromkeys(paths)) if allow else None
        entry["ready"].set()
    return True

def approval(scope, event, save, kind, changes=(), **details):
    token = secrets.token_urlsafe(24)
    paths = {ch.path for ch in changes}
    entry = dict(scope=scope, paths=paths, kind=kind, ready=threading.Event())
    card = dict(id=token, kind=kind, root=scope.root, changes=[ch.preview() for ch in changes], **details)
    with lock:
        pending[token] = entry
    event.update(status="approval",card=card)
    try:
        save()
        while not entry["ready"].wait(0.4):
            with scope.guard(write=kind in ("edit","writeback")):
                pass
        with scope.guard(write=kind in ("edit","writeback")):
            pass
        selected = entry["decision"]
        if selected is None:
            raise Notice("用户已拒绝本次操作。")
        return selected
    finally:
        with lock:
            pending.pop(token, None)
        event.pop("card",None)

def edit(scope, args, event, save, modified):
    ops = args["operations"]
    for attempt in range(3):
        with scope.guard(write=True):
            changes, dangerous = prepare(scope.root, ops)
            existing = {v.path.casefold() for v in changes if v.before is not None}
            dangerous |= bool(existing and modified and existing - modified)
        if dangerous:
            approval(scope,event,save,"edit",changes)
        if changes:
            event.update(status="running",effect=True)
            save()
        with scope.guard(write=True):
            try:
                commit(scope.root, changes)
                break
            except Notice as exc:
                if attempt==2 or "重新生成差异" not in str(exc):
                    raise
                event["detail"] = "文件已变化，请核对重新生成的差异。"
    modified.update(existing)
    event.update(changes=[ch.preview() for ch in changes],effect=bool(changes))
    return {"changed":[ch.path for ch in changes]}

def snapshot(root, destination=None):
    root = Path(root)
    entries, total, visited = {}, 0, 0
    def walk(folder):
        nonlocal total, visited
        with pinned_directory(folder):
            for p in folder.iterdir():
                visited += 1
                if visited > 20000:
                    raise Notice("工作区条目超过 20000 项，请选择更小的工作区。")
                if p.name.casefold() in OMIT:
                    continue
                mode = p.lstat()
                if mode.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    continue
                rel = relative(p.relative_to(root).as_posix())
                if stat.S_ISDIR(mode.st_mode):
                    if destination:
                        (destination/rel).mkdir()
                    walk(p)
                else:
                    data, version = snapshot_file(root, rel)
                    if data is None:
                        raise Notice("创建快照时文件消失，请重试。")
                    total += len(data)
                    if total > 64*1024*1024:
                        raise Notice("工作区快照超过 64 MiB，请选择更小的工作区。")
                    entries[rel] = data, version
                    if destination:
                        (destination/rel).write_bytes(data)
    walk(root)
    return entries

def writeback(scope,event,save,changes):
    for attempt in range(3):
        chosen = approval(scope,event,save,"writeback",changes)
        selected = [ch for ch in changes if ch.path in chosen]
        event.update(status="running")
        save()
        with scope.guard(write=True):
            try:
                commit(scope.root,selected)
                event["changes"] = [ch.preview() for ch in selected]
                return [ch.path for ch in selected]
            except Notice as exc:
                if attempt==2 or "重新生成差异" not in str(exc):
                    raise
                changes = []
                for ch in selected:
                    data, version = snapshot_file(scope.root,ch.path)
                    if data != ch.after:
                        changes.append(Change(ch.path,data,version,ch.after))
                if not changes:
                    return []
                event["detail"] = "真实文件已变化，请核对当前内容与临时稿的差异。"

def check_idle(c, tid):
    with terminal.guard:
        if any(job.tid == tid for job in terminal.live.values()):
            raise Notice("终端任务仍在运行，请先停止或等待结束。")
    row = c.execute("select events from turns where topic=? and status='running'", (tid,)).fetchone()
    if row and any((ev.get("tool") == "run_terminal" or ev.get("tool","").startswith("cli_"))
                   and ev.get("status") in {"running","approval"}
                   for ev in json.loads(row[0])):
        raise Notice("终端任务仍在进行。请先停止、完成审批或等待任务结束。")


def approve_chat_files(scope, changes, event, save):
    if scope.root:
        return
    with db() as c:
        scope.check(c)
        ask = topic(c,scope.tid)["access"]=="read"
    if ask:
        approval(scope,event,save,"chat_files",changes)
        event["status"] = "running"


def save_artifacts(scope,changes):
    outputs = [change for change in changes if change.after is not None]
    if not outputs:
        return None
    with db() as c:
        c.execute("begin immediate")
        scope.check(c)
        turn = c.execute("select id from turns where topic=? and status='running'",(scope.tid,)).fetchone()
        if not turn:
            return None
        c.execute("""create table if not exists terminal_artifacts
                     (id integer primary key, turn integer not null, payload blob not null)""")
        c.execute("""create trigger if not exists delete_terminal_artifacts after delete on turns
                     begin delete from terminal_artifacts where turn=old.id; end""")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf,"w",zipfile.ZIP_DEFLATED) as archive:
            for change in outputs:
                archive.writestr(change.path,change.after)
        return c.execute("insert into terminal_artifacts(turn,payload) values(?,?)",
                         (turn[0],buf.getvalue())).lastrowid


def terminal_api(name, args):
    if name == "terminal_open_client":
        return terminal.open_client()
    if name == "terminal_features":
        return terminal.open_features()
    if name in {"terminal_state", "terminal_qualify", "terminal_retry"}:
        if name == "terminal_state":
            return terminal.config()
        return terminal.qualify(retry=name == "terminal_retry")
    tid = args.get("topic")
    with db() as c:
        row = topic(c,tid)
        root = row["root"]
        if name == "terminal_download":
            if not c.execute("select 1 from sqlite_master where type='table' and name='terminal_artifacts'").fetchone():
                raise Notice("找不到本次任务的产物。")
            blob = c.execute("""select a.payload from terminal_artifacts a join turns t on t.id=a.turn
                                where t.topic=? and a.id=?""",(tid,args.get("id"))).fetchone()
            if not blob:
                raise Notice("找不到本次任务的产物。")
            return base64.b64encode(blob[0]).decode("ascii")
        if args.get("epoch") != row["epoch"] or row["archived"]:
            raise Notice("话题或权限已变化，请刷新。")
    with terminal.guard:
        job = terminal.live.get(args.get("id"))
    if not job or job.tid != tid or job.root != root:
        raise Notice("运行任务已结束或所属话题已改变。")
    if name == "terminal_stop":
        job.stop()
    elif name == "terminal_input":
        job.input(args.get("text"))
    elif name == "terminal_preview":
        from terminal_preview import open_preview
        return open_preview(job,args.get("port"))
    else:
        raise Notice("未知终端操作。")
    return True


def shell(scope, args, event, save, *, skill_files=None):
    def progress(**fields):
        event.update(fields)
        save()
    with terminal.context(scope.root,scope.tid,progress) as job:
        job.scope = scope
        return _shell(scope,args,event,save,skill_files)


def _shell(scope, args, event, save, skill_files):
    command, purpose, network = args["command"], args["purpose"], args.get("network",False)
    if (not isinstance(command,str) or not command.strip() or len(command)>8192 or
        not isinstance(purpose,str) or not purpose.strip() or len(purpose)>1000 or type(network) is not bool):
        raise Notice("终端需要有效的命令、用途和联网方式。")
    terminal.require_available()
    event.update(command=command, purpose=purpose, network=network)
    if network:
        approval(scope,event,save,"network",command=command,purpose=purpose)
    with tempfile.TemporaryDirectory(prefix="personalbot-run-") as tmp:
        dest = Path(tmp)
        if scope.root and dest.is_relative_to(Path(scope.root)):
            raise Notice("临时目录位于工作区内，无法安全创建副本。")
        with scope.guard():
            baseline = snapshot(scope.root,dest) if scope.root else {}
            if skill_files:
                folder = dest / ".personalbot-skills"
                if scope.root and os.path.lexists(Path(scope.root)/folder.name):
                    raise Notice("工作区已有 .personalbot-skills，无法载入技能副本。")
                folder.mkdir()
                for name, data in skill_files.items():
                    path = folder / relative(name)
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with path.open("xb") as f:
                        f.write(data)
        event.update(status="running",effect=True)
        save()
        with scope.guard():
            pass
        result = terminal.run(dest, command, network=network)
        event.update(output=str(result["output"])[:24000],exit_code=result["exit_code"])
        with scope.guard():
            pass
        after = ({k:v for k,v in result["files"].items() if not any(part.casefold() in OMIT for part in k.split("/"))}
                 if "files" in result else snapshot(dest))
        if skill_files:
            after = {k:v for k,v in after.items()
                     if k.split("/",1)[0].casefold() != ".personalbot-skills"}
    changes = []
    # NTFS is usually case-insensitive. Reject ambiguous collisions.
    names = {}
    for name in sorted(baseline.keys() | after.keys()):
        key = name.casefold()
        if key in names:
            raise Notice("临时区有大小写冲突的文件名，无法写回。")
        names[key] = name
        data, version = baseline.get(name,(None,None))
        updated = after.get(name,(None,None))[0]
        if data != updated:
            changes.append(Change(name,data,version,updated))
    written = []
    if changes:
        approve_chat_files(scope,changes,event,save)
        event["artifact_id"] = save_artifacts(scope,changes)
        with db() as c:
            scope.check(c)
            writable = topic(c,scope.tid)["access"]=="write"
        if scope.root and writable:
            written = writeback(scope,event,save,changes)
        elif not scope.root:
            event["detail"] = "本次产物已保存到此话题，可下载。"
        else:
            event["detail"] = "只读话题的临时改动已丢弃。"
    return dict(output=event["output"][:6000],exit_code=result["exit_code"],written=written)


import os
import hmac
import json
import io
import zipfile
import base64
import secrets
import stat
import tempfile
import threading
import time
from contextlib import contextmanager, nullcontext
from pathlib import Path

import terminal
from file_policy import change_risk, command_risks, credential_path, lost_paths
from project import Notice, number
from storage import LAST_TURN, change_history, change_range, db, insert_turn, topic
from workspace import Change, commit, pinned_directory, prepare, relative, restore_change, root_identity, snapshot_file

EDIT = {"type":"function","function":{"name":"edit_files","description":
    "Submit up to 32 edits together. replace uses literal old/new. Multiple replacements per file must match unique, "
    "non-overlapping original spans. write uses text, move uses to, delete uses path. Other operations require distinct paths.",
    "parameters":{"type":"object","properties":{"operations":{"type":"array","items":{"type":"object",
    "properties":{k:{"type":"string"} for k in ("op","path","old","new","text","to")},
    "required":["op","path"],"additionalProperties":False}}},"required":["operations"],"additionalProperties":False}}}
SHELL = {"type":"function","function":{"name":"run_terminal","description":
    "Run a command once in an isolated Windows PowerShell workspace, offline by default. Request network only if necessary. Explain purpose.",
    "parameters":{"type":"object","properties":{"command":{"type":"string"},"purpose":{"type":"string"},
    "network":{"type":"boolean"},"outputs":{"type":"array","items":{"type":"string"},
    "description":"Relative names of changed files explicitly requested as downloads. Omit for routine project work."}},"required":["command","purpose"],"additionalProperties":False}}}

pending = {}
lock = threading.Lock()
restore_key=secrets.token_bytes(32)
OMIT = {".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache"}

class TurnStopped(Notice):
    pass

class Scope:
    def __init__(self, row):
        self.tid, self.root, self.epoch = row["id"], row["root"], row["epoch"]
        self.identity = root_identity(self.root) if self.root else None
        self.losses = set()
        self.attempt=None

    def owns_attempt(self,c,*,allow_stopping=False):
        if not self.attempt:
            return True
        row=c.execute("select requested from turn_control where turn=? and attempt=? and topic=?",
                      (*self.attempt,self.tid)).fetchone()
        return row is not None and (allow_stopping or not row["requested"])

    def check(self, c, write=False):
        if not self.owns_attempt(c):
            raise TurnStopped("本轮已请求停止。")
        row = topic(c, self.tid)
        if row["root"] != self.root or row["epoch"] != self.epoch or row["archived"]:
            raise Notice("话题的工作区或权限已变化，本次工具操作已停止。")
        if write and not self.root:
            raise Notice("当前话题尚未关联项目。")
        if self.root and self.identity != root_identity(self.root):
            raise Notice("工作区目录已更换，请重新选择。")

    @contextmanager
    def read_files(self):
        with pinned_directory(self.root):
            with db() as c:
                self.check(c)
            yield
            with db() as c:
                self.check(c)

    @contextmanager
    def guard(self, write=False):
        with db() as c, pinned_directory(self.root) if self.root else nullcontext():
            c.execute("begin immediate")
            self.check(c, write)
            yield topic(c, self.tid)["access"]

class ApprovalDenied(Notice):
    pass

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
            raise ApprovalDenied("用户已拒绝本次操作。")
        return selected
    finally:
        with lock:
            pending.pop(token, None)
        event.pop("card",None)

def existing_guide(root):
    for name in ("AGENTS.override.md","AGENTS.md"):
        try:
            (Path(root)/name).lstat()
        except FileNotFoundError:
            continue
        return name
    return None

def create_guide(scope,text,event,save):
    change=Change("AGENTS.md",None,None,text.encode())
    event.update(tool="edit_files",path=change.path)
    with scope.guard(write=True) as access:
        if existing_guide(scope.root):
            raise Notice("工作区已有项目约定，请重新查看。")
    if access=="read":
        approval(scope,event,save,"edit",[change],purpose="新建 AGENTS.md，后续对话会载入其中的项目约定。")
    event.update(status="running",effect=True)
    save()
    with scope.guard(write=True):
        if existing_guide(scope.root):
            raise Notice("审批期间出现了项目约定，已取消新建。")
        commit(scope.root,[change])
    event.update(changes=[change.preview(record=True)],status="done")

def edit(scope, args, event, save):
    ops = args["operations"]
    for attempt in range(3):
        with scope.guard(write=True) as access:
            changes = prepare(scope.root, ops)
            risk = change_risk(changes,scope.losses)
        if changes and (access == "read" or risk or attempt):
            approval(scope,event,save,"edit",changes,purpose=risk or event.get("detail", "请核对即将写入的文件变更。"))
        if changes:
            event.update(status="running",effect=True)
            save()
        with scope.guard(write=True):
            try:
                commit(scope.root, changes)
                scope.losses.update(lost_paths(changes))
                break
            except Notice as exc:
                if attempt==2 or "重新生成差异" not in str(exc):
                    raise
                event["detail"] = "文件已变化，请核对重新生成的差异。"
    event.update(changes=[ch.preview(record=True) for ch in changes],effect=bool(changes))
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
                if destination is not None and credential_path(rel):
                    continue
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
        with scope.guard(write=True) as access:
            risk = change_risk(changes,scope.losses)
            if event.get("exit_code"):
                risk = risk or "命令未正常完成，请核对部分变更。"
        selected = changes
        if access == "read" or risk or attempt:
            chosen = approval(scope,event,save,"writeback",changes,purpose=risk or event.get("detail","请选择要应用到真实工作区的变更。"))
            selected = [ch for ch in changes if ch.path in chosen]
        event.update(status="running")
        save()
        with scope.guard(write=True):
            try:
                commit(scope.root,selected)
                scope.losses.update(lost_paths(selected))
                event["changes"] = [ch.preview(record=True) for ch in selected]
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


def restore_file(c,tid,args,*,apply=False):
    from webtools import redact_links
    row=topic(c,tid)
    epoch=args.get("epoch")
    root=row["root"]
    if not root or row["archived"] or type(epoch) is not int or row["epoch"]!=epoch:
        raise Notice("工作区或权限已变化，请重新打开改动。")
    check_idle(c,tid)
    if c.execute("select 1 from turns where topic=? and status='running'",(tid,)).fetchone():
        raise Notice("请等本轮结束后再还原文件。")
    if c.execute("select 1 from followups where topic=? and held!=1",(tid,)).fetchone():
        raise Notice("请先处理待发队列，再还原文件。")
    first=number(args.get("first"),1,LAST_TURN)
    last=number(args.get("last"),first,LAST_TURN)
    batch="paths" in args
    raw=args.get("paths") if batch else [args.get("path")]
    if not isinstance(raw,list) or not 1<=len(raw)<=32 or batch and "path" in args:
        raise Notice("请选择 1 至 32 个文件进行还原。")
    paths=[relative(name) for name in raw]
    if len(set(path.casefold() for path in paths))!=len(paths):
        raise Notice("同一文件只能还原一次。")
    detail=(change_range(c,tid,epoch,first,last) if first!=last else
            change_history(c,tid,epoch,"",LAST_TURN,last))
    records={path:[] for path in paths}
    for item in detail["changes"]:
        if item["path"] in records:
            records[item["path"]].append(item)
    count=sum(map(len,records.values()))
    if count>500 or sum(len(item.get("diff") or "") for group in records.values() for item in group)>8*1024*1024:
        raise Notice("变更记录过大，请缩小还原范围。")
    with pinned_directory(root):
        changes,previews=[],[]
        total=0
        for path in paths:
            try:
                change=restore_change(root,path,records[path])
            except Notice as exc:
                raise Notice(f"「{path}」{exc}" if batch else str(exc)) from None
            total+=len(change.before or b"")+len(change.after or b"")
            if total>16*1024*1024:
                raise Notice("本批还原前后的内容超过 16 MiB，请减少文件数量。")
            preview=change.preview(record=True)
            if "after_hash" not in preview or redact_links(preview)!=preview or change_risk([change]):
                raise Notice("此变更涉及敏感内容或高风险操作，无法从历史直接还原。")
            changes.append(change)
            previews.append(preview)
        losses=[change.path for change in changes if change.after is None or change.before and not change.after]
        confirm_losses=losses if batch and len(paths)>1 else []
        latest=c.execute("select max(id) from turns where topic=?",(tid,)).fetchone()[0]
        identity=(tid,epoch,root,root_identity(root),first,last,latest,batch,
                  [change.version for change in changes],previews)
        token=hmac.digest(restore_key,repr(identity).encode(),"sha256").hex()
        if not apply:
            if batch:
                return dict(changes=previews,token=token,count=count,confirm_losses=confirm_losses)
            return dict(change=previews[0],token=token,count=count)
        expected=args.get("token")
        if not isinstance(expected,str) or not expected.isascii() or not hmac.compare_digest(expected,token):
            raise Notice("还原预览已过期，请重新核对差异。")
        if confirm_losses and args.get("confirm_losses")!=confirm_losses:
            raise Notice("请先核对并确认将被删除或清空的文件。")
        span=str(first) if first==last else f"{first} 至 {last}"
        target=f"「{paths[0]}」" if len(paths)==1 else f"{len(paths)} 个文件"
        turn=insert_turn(c,tid,f"还原第 {span} 轮对{target}的改动","restore","done")
        event=dict(tool="edit_files",status="done",effect=True,changes=previews)
        c.execute("update turns set events=? where id=?",(json.dumps([event],ensure_ascii=False),turn))
        c.execute("update topics set touched=? where id=?",(time.time_ns(),tid))
        commit(root,changes,on_applied=c.commit)
        return True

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
            payload = blob[0]
            if args.get("path") is not None:
                path = relative(args["path"])
                with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                    if path not in archive.namelist():
                        raise Notice("此产物中没有所选文件。")
                    payload = archive.read(path)
            return base64.b64encode(payload).decode("ascii")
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
    outputs = args.get("outputs", [])
    if not isinstance(outputs,list) or len(outputs)>32:
        raise Notice("下载产物清单无效。")
    requested = {relative(name) for name in outputs}
    if (not isinstance(command,str) or not command.strip() or len(command)>8192 or
        not isinstance(purpose,str) or not purpose.strip() or len(purpose)>1000 or type(network) is not bool):
        raise Notice("终端需要有效的命令、用途和联网方式。")
    terminal.require_available()
    event.update(command=command, purpose=purpose, network=network)
    risks = command_risks(command)
    if network or risks:
        reasons = [purpose, *risks]
        if network and scope.root:
            reasons.append("命令及其子进程可能将项目副本中的源码或日志发送到外部服务。")
        approval(scope,event,save,"network" if network else "risk",command=command,purpose="；".join(reasons))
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
        if scope.root:
            written = writeback(scope,event,save,changes)
            event["detail"] = "已写回工作区" if written else "未写回工作区"
            artifacts = [ch for ch in changes if ch.path in requested and ch.path in written and ch.after is not None]
        else:
            artifacts = [ch for ch in changes if ch.after is not None and (ch.path in requested or event.get("direct"))]
            if artifacts:
                approve_chat_files(scope,artifacts,event,save)
        if artifacts:
            event["artifact_id"] = save_artifacts(scope,artifacts)
            event["deliverables"] = [ch.path for ch in artifacts]
            if not scope.root:
                event["detail"] = "本次产物已保存到此话题，可下载。"
    return dict(output=event["output"][:6000],exit_code=result["exit_code"],written=written,downloads=event.get("deliverables",[]))


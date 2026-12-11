import hashlib
import json
import secrets
import threading
import time

import agent
import attachments
import channel_protocols as protocol
import provider
import weixin_files
from project import Notice
from storage import DATA, db, new_topic, settings
from webtools import redact_links

lock = threading.RLock()
workers = {}
delivery_locks = {}
sessions = {}
health = {}
schema = """
create table if not exists channel_accounts(
 id integer primary key, kind text, account text, base text, enabled integer default 0,
 cursor text default '', unique(kind,account));
create table if not exists channel_peers(
 instance integer, sender text, code text, approved integer default 0, primary key(instance,sender));
create table if not exists channel_topics(
 instance integer, chat text, is_group integer, topic integer, primary key(instance,chat,is_group));
create table if not exists channel_requests(
 id integer primary key autoincrement, instance integer, mid text, sender text, thread integer,
 topic integer, question text, turn integer, reply text, sent integer default 0,
 notified integer default 0, offset integer default 0, attempts integer default 0, next_try real default 0,
 unique(instance,mid));
create index if not exists channel_pending on channel_requests(instance,sent,id);
create table if not exists channel_files(
 request integer, topic integer, name text, kind text, mime text, data blob, body text, note text);
create index if not exists channel_files_request on channel_files(request);
create trigger if not exists channel_topic_deleted after delete on topics begin
 delete from channel_topics where topic=old.id;
 update channel_requests set sent=1,question='',reply='',turn=null where topic=old.id;
end;
"""


def target(instance, purpose):
    profile = hashlib.sha256(str(DATA.resolve()).casefold().encode()).hexdigest()[:24]
    return f"Personalbot/channels/{profile}/{instance}/{purpose}"


def prepare_files(instance, msg):
    with db() as c:
        if not c.execute("""select 1 from channel_accounts a join channel_peers p on p.instance=a.id
                where a.id=? and a.enabled and a.kind='weixin' and p.sender=? and p.approved
                and not exists (select 1 from channel_requests where instance=a.id and mid=?)""",
                (instance,msg["sender"],msg["mid"])).fetchone():
            return
        binding=c.execute("select topic from channel_topics where instance=? and chat=? and is_group=0 and discussion=''",
                          (instance,msg["chat"])).fetchone()
        cfg=settings(c,binding[0] if binding else None)
    try:
        remaining = attachments.TOTAL_LIMIT
        prepared = []
        if len(msg["file_items"]) > 8:
            raise Notice("每条消息最多添加 8 个附件。")
        for item in msg["file_items"]:
            name,data = weixin_files.download(item,min(attachments.FILE_LIMIT,remaining))
            remaining -= len(data)
            kind,mime,body,note = attachments.parse(name,data,cfg)
            prepared.append((name,kind,mime,data,body,note))
        msg["prepared"] = prepared
    except Notice as exc:
        msg["file_error"] = str(exc)
    except Exception:
        msg["file_error"] = "微信文件未能读取，请重新发送原文件。"


def receive(instance, msg):
    with db() as c:
        c.execute("begin immediate")
        if not c.execute("select 1 from channel_accounts where id=? and enabled=1 and kind='weixin'",(instance,)).fetchone():
            return
        if c.execute("select 1 from channel_requests where instance=? and mid=?",(instance,msg["mid"])).fetchone():
            return
        if msg["group"]:
            return
        sender = msg["sender"]
        peer = c.execute("select * from channel_peers where instance=? and sender=?",(instance,sender)).fetchone()
        tid = reply = None
        question = ""
        if not peer or not peer["approved"]:
            if not peer:
                code = secrets.token_hex(4).upper()
                c.execute("insert into channel_peers values(?,?,?,0)",(instance,sender,code))
            else:
                code = peer["code"]
            reply = "配对码 "+code+"。请在本机「设置 → 聊天渠道」核对后批准，再发送问题。"
        else:
            binding = (instance,msg["chat"],0,"")
            row = c.execute("select topic from channel_topics where instance=? and chat=? and is_group=? and discussion=?",binding).fetchone()
            tid = row[0] if row else new_topic(c,activate=False)
            if not row:
                c.execute("insert into channel_topics(instance,chat,is_group,discussion,topic) values(?,?,?,?,?)",(*binding,tid))
            question = redact_links(msg["text"])
            if msg.get("file_items") and not msg.get("prepared"):
                reply = msg.get("file_error","请在配对完成后重新发送文件。")
        rid = c.execute("""insert into channel_requests(instance,mid,sender,thread,topic,question,reply,received)
                         values(?,?,?,?,?,?,?,?)""",(instance,msg["mid"],sender,msg["thread"],tid,question,reply,time.time())).lastrowid
        if tid and msg.get("prepared"):
            c.executemany("insert into channel_files values(?,?,?,?,?,?,?,?)",
                          [(rid,tid,*file) for file in msg["prepared"]])
        if msg["context"]:
            provider.put_key(target(instance,f"context/{rid}"),msg["context"])


def advance(c, row):
    if not row["turn"]:
        busy = c.execute("select 1 from turns where topic=? and status='running'",(row["topic"],)).fetchone()
        if not busy:
            try:
                if not row["question"] and c.execute("select 1 from channel_files where request=?",(row["id"],)).fetchone():
                    topic = c.execute("select archived from topics where id=?",(row["topic"],)).fetchone()
                    if not topic or topic["archived"]:
                        raise Notice("请先在本机恢复该话题，再发送文件。")
                    files=c.execute("select name,note from channel_files where request=? order by rowid",(row["id"],)).fetchall()
                    names="、".join(f["name"] for f in files)
                    answer="已收到 "+names+"。可以继续发送问题。"
                    notes=[f["name"]+"："+f["note"] for f in files if f["note"]]
                    if notes:
                        answer+="\n"+"\n".join(notes)
                    turn=c.execute("""insert into turns(topic,question,origin,status,answer)
                                values(?,?,'channel','done',?)""",(row["topic"],"上传文件："+names,answer)).lastrowid
                    attachments.accept_channel_files(c,row["topic"],turn,row["id"])
                    c.execute("update channel_requests set turn=?,reply=? where id=?",(turn,answer,row["id"]))
                    return
                agent.start(c,row["topic"],row["question"],False,origin="channel",request_id=row["id"])
            except Notice as exc:
                c.rollback()
                c.execute("delete from channel_files where request=?",(row["id"],))
                c.execute("update channel_requests set reply=? where id=?",(str(exc),row["id"]))
        return
    turn = c.execute("select status,events,answer,detail from turns where id=? and topic=?",(row["turn"],row["topic"])).fetchone()
    if turn and turn["status"]=="running":
        if not row["notified"] and any(e.get("status")=="approval" for e in json.loads(turn["events"])):
            return "approval","请在本机 WebUI 查看并决定待审批操作。"
        return
    if turn and turn["status"]=="partial":
        answer=turn["answer"]+"\n\n（"+(turn["detail"] or "回复未完整生成。")+"）"
    else:
        answer = turn["answer"] if turn and turn["status"]=="done" else "本轮未完成，请在本机话题查看详情。"
    c.execute("update channel_requests set reply=? where id=?",(answer,row["id"]))


def tick(account,secret,stopped):
    instance = account["id"]
    with db() as c:
        rows = c.execute("""select r.id from channel_requests r where instance=? and sent=0 and delivery in ('pending','failed') and attempts<6
           and next_try<=? and not exists (select 1 from channel_requests p where p.topic=r.topic
             and p.id<r.id and p.sent=0 and p.delivery!='uncertain' and p.attempts<6) order by id limit 100""",(instance,time.time())).fetchall()
    for (rid,) in rows:
        if stopped.is_set():
            return
        with db() as c:
            c.execute("begin immediate")
            row = c.execute("select * from channel_requests where id=? and sent=0",(rid,)).fetchone()
            if not row:
                continue
            if row["part_label"]:
                outgoing = (row["part_label"], row["reply"] or "")
            else:
                outgoing = ("answer",row["reply"]) if row["reply"] is not None else advance(c,row)
        if not outgoing or stopped.is_set():
            continue
        label,answer = outgoing
        ref = target(instance,f"context/{rid}")
        offset = row["offset"] if label=="answer" else 0
        chunk = answer[offset:offset+1600]
        if row["part_label"]:
            chunk = row["part_text"]
        try:
            ctx = provider.key(ref)
            if ctx and time.time()-row["received"]>60:
                try:
                    config = protocol.wx(account["base"],"getconfig",{"ilink_user_id":row["sender"],"context_token":ctx},secret)
                except (Notice,OSError):
                    config = {}
                if config.get("context_token"):
                    ctx = config["context_token"]
                    provider.put_key(ref,ctx)
            with db() as c:
                c.execute("begin immediate")
                if not c.execute("""update channel_requests set delivery='sending',part_label=?,part_text=? where id=? and offset=? and sent=0
                    and notified=? and delivery in ('pending','failed')""",(label,chunk,rid,row['offset'],row['notified'])).rowcount:
                    continue
            protocol.send(account,secret,row,chunk,ctx,label+str(offset))
        except Exception as exc:
            uncertain = not isinstance(exc, Notice)
            with db() as c:
                c.execute("update channel_requests set delivery=?,attempts=attempts+1,next_try=? where id=?",
                          ("uncertain" if uncertain else "failed",time.time()+min(60,2**min(6,row["attempts"]+1)),rid))
            health[instance,"send"] = "送达未确认" if uncertain else ("投递失败，请在此重试" if row["attempts"]>=5 else "投递失败，正在重试")
            continue
        with db() as c:
            if label=="answer" and offset+len(chunk)<len(answer):
                c.execute("update channel_requests set delivery='pending',part_label=null,part_text=null,offset=?,attempts=0,next_try=0 where id=?",(offset+len(chunk),rid))
                continue
            column = "notified" if label=="approval" else "sent"
            c.execute(f"update channel_requests set {column}=1,part_label=null,part_text=null,delivery=?,attempts=0,next_try=0 where id=?",("sent" if label=="answer" else "pending",rid))
        if label=="answer":
            provider.vault.CredDeleteW(ref,1,0)
        health[instance,"send"] = "已发送 "+time.strftime("%H:%M:%S")


def deliver(account,secret,stopped):
    while not stopped.wait(.3):
        try:
            with delivery_locks[account["id"]]:
                if not stopped.is_set():
                    tick(account,secret,stopped)
        except Exception:
            health[account["id"],"send"] = "本机投递队列暂不可用"


def listen(account,secret,stopped):
    instance = account["id"]
    def connected():
        health[instance,"connection"] = "已连接"
    def inbound(msg):
        if msg.get("file_items") and not stopped.is_set():
            prepare_files(instance,msg)
        with lock:
            if not stopped.is_set():
                receive(instance,msg)
                health[instance,"receive"] = "已接收 "+time.strftime("%H:%M:%S")
    delay = 1
    poll_timeout = 45
    while not stopped.is_set():
        try:
            with db() as c:
                cursor = c.execute("select cursor from channel_accounts where id=?",(instance,)).fetchone()[0]
            result = protocol.wx(account["base"],"getupdates",{"get_updates_buf":cursor},secret,timeout=poll_timeout)
            suggested = result.get("longpolling_timeout_ms")
            if isinstance(suggested,int) and suggested>0:
                poll_timeout = max(15,min(180,suggested//1000+10))
            if stopped.is_set():
                return
            connected()
            for raw in result.get("msgs",[]):
                msg = protocol.weixin_message(raw)
                if msg:
                    inbound(msg)
            if result.get("get_updates_buf"):
                with lock, db() as c:
                    if stopped.is_set():
                        return
                    c.execute("update channel_accounts set cursor=? where id=?",(result["get_updates_buf"],instance))
            delay = 1
        except Exception as exc:
            health[instance,"connection"] = (str(exc) if isinstance(exc,Notice) else "连接中断")+"，稍后重连"
            stopped.wait(delay)
            delay = min(60,delay*2)


def launch(account):
    instance = account["id"]
    if instance in workers:
        workers.pop(instance).set()
    if not account["enabled"] or account["kind"] != "weixin":
        return
    delivery_locks.setdefault(instance,threading.Lock())
    stopped = workers[instance] = threading.Event()
    secret = provider.key(target(instance,"login"))
    health[instance,"connection"] = "连接中"
    for fn in (listen,deliver):
        threading.Thread(target=fn,args=(account,secret,stopped),daemon=True).start()


def configure(kind,account,secret,base):
    if kind != "weixin":
        raise Notice("未知聊天渠道。")
    if not account or not secret:
        raise Notice("缺少登录凭据。")
    with lock, db() as c:
        c.execute("begin immediate")
        c.execute("insert or ignore into channel_accounts(kind,account,base) values(?,?,?)",(kind,account,base))
        row = c.execute("select id from channel_accounts where kind=? and account=?",(kind,account)).fetchone()
        instance = row[0]
        provider.put_key(target(instance,"login"),secret)
        c.execute("update channel_accounts set enabled=(id=?) where kind=?",(instance,kind))
        c.execute("update channel_accounts set base=? where id=?",(base,instance))
        c.commit()
        for row in c.execute("select * from channel_accounts where kind=?",(kind,)):
            launch(dict(row))


def dispatch(name,a):
    kind = a.get("kind")
    if name == "channel_state":
        with db() as c:
            accounts = []
            for row in c.execute("select id,kind,account,enabled from channel_accounts where kind='weixin' order by id desc"):
                i = row["id"]
                accounts.append(dict(row,connection=health.get((i,"connection"),"连接中") if row["enabled"] else "已停用",
                    receive=health.get((i,"receive"),"尚无收信"),send=health.get((i,"send"),"尚无回信")))
            peers = [dict(r) for r in c.execute("""select p.*,a.kind from channel_peers p join channel_accounts a
                                                    on a.id=p.instance where a.kind='weixin' and a.enabled=1 and p.approved=0""")]
            failed = [dict(r) for r in c.execute("""select r.id,r.mid,r.delivery,a.kind from channel_requests r
                       join channel_accounts a on a.id=r.instance where r.delivery in ('failed','uncertain') and r.sent=0 and a.kind='weixin' and a.enabled=1""")]
            paired = [dict(r) for r in c.execute("""select p.instance,p.sender,s.sender is not null as is_self
                      from channel_peers p join channel_accounts a on a.id=p.instance
                      left join memory_self s on s.instance=p.instance and s.sender=p.sender
                      where p.approved and a.kind='weixin'""")]
            return dict(accounts=accounts,peers=peers,paired=paired,failed=failed)
    if name=="channel_self":
        with db() as c:
            c.execute("begin immediate")
            peer = (a["instance"],a["sender"])
            if not c.execute("select 1 from channel_peers p join channel_accounts a on a.id=p.instance where p.instance=? and p.sender=? and p.approved and a.kind='weixin'",peer).fetchone():
                raise Notice("请先完成微信配对。")
            c.execute("insert or ignore into memory_self values(?,?)",peer)
        return True
    if name=="channel_retry":
        with db() as c:
            if not c.execute("""update channel_requests set next_try=0,attempts=0,delivery='pending'
                    where id=? and delivery in ('failed','uncertain')
                    and instance in (select id from channel_accounts where kind='weixin' and enabled=1)""",(a["id"],)).rowcount:
                raise Notice("找不到可重发的微信消息。")
        return True
    if name=="channel_approve":
        with db() as c:
            if not c.execute("update channel_peers set approved=1 where instance=? and sender=? and code=? and instance in (select id from channel_accounts where kind='weixin' and enabled=1)",
                             (a["instance"],a["sender"],a["code"])).rowcount:
                raise Notice("配对请求已变化。")
        return True
    if name=="channel_toggle":
        with lock, db() as c:
            row = c.execute("select * from channel_accounts where kind='weixin' and id=?",(a["instance"],)).fetchone()
            if not row:
                raise Notice("找不到渠道。")
            if a["enabled"]:
                c.execute("update channel_accounts set enabled=0 where kind=?",(row["kind"],))
            c.execute("update channel_accounts set enabled=? where id=?",(bool(a["enabled"]),row["id"]))
            c.commit()
            for item in c.execute("select * from channel_accounts where kind=?",(row["kind"],)):
                launch(dict(item))
        return True
    if kind != "weixin":
        raise Notice("请选择聊天渠道。")
    if name=="channel_begin":
        device,url,base = protocol.login_begin()
        sid = secrets.token_urlsafe(18)
        with lock:
            sessions[kind] = dict(id=sid,device=device,base=base,deadline=time.monotonic()+600)
        return dict(session=sid,matrix=protocol.qr_matrix(url))
    if name=="channel_poll":
        with lock:
            session = sessions.get(kind)
            if not session or a["session"]!=session["id"] or time.monotonic()>session["deadline"]:
                raise Notice("二维码已失效，请重新连接。")
        result = protocol.login_poll(session,a.get("verify",""))
        with lock:
            if sessions.get(kind) is not session:
                raise Notice("授权请求已替换。")
            if result:
                configure(kind,*result)
                del sessions[kind]
        return dict(done=bool(result),challenge=session.get("challenge",False))
    raise Notice("未知渠道操作。")


def start():
    with lock, db() as c:
        for row in c.execute("select * from channel_accounts where kind='weixin' and enabled=1"):
            launch(dict(row))


def stop():
    with lock:
        for stopped in workers.values():
            stopped.set()
        workers.clear()


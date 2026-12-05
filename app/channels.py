"""Durable inbox, pairing and reply delivery for the local chat service."""
import hashlib
import json
import secrets
import threading
import time

import agent
import channel_protocols as protocol
import provider
from project import Notice
from storage import DATA, db, new_topic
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
create trigger if not exists channel_topic_deleted after delete on topics begin
 delete from channel_topics where topic=old.id;
 update channel_requests set sent=1,question='',reply='',turn=null where topic=old.id;
end;
"""


def target(instance, purpose):
    profile = hashlib.sha256(str(DATA.resolve()).casefold().encode()).hexdigest()[:24]
    return f"Personalbot/channels/{profile}/{instance}/{purpose}"


def receive(instance, msg):
    with db() as c:
        c.execute("begin immediate")
        if not c.execute("select 1 from channel_accounts where id=? and enabled=1",(instance,)).fetchone():
            return
        if c.execute("select 1 from channel_requests where instance=? and mid=?",(instance,msg["mid"])).fetchone():
            return
        sender = msg["sender"]
        peer = c.execute("select * from channel_peers where instance=? and sender=?",(instance,sender)).fetchone()
        tid = reply = None
        question = ""
        if not peer or not peer["approved"]:
            if msg["group"]:
                return
            if not peer:
                code = secrets.token_hex(4).upper()
                c.execute("insert into channel_peers values(?,?,?,0)",(instance,sender,code))
            else:
                code = peer["code"]
            reply = "配对码 "+code+"。请在本机「设置 → 聊天渠道」核对后批准，再发送问题。"
        else:
            binding = (instance,msg["chat"],int(msg["group"]))
            row = c.execute("select topic from channel_topics where instance=? and chat=? and is_group=?",binding).fetchone()
            tid = row[0] if row else new_topic(c,activate=False)
            if not row:
                c.execute("insert into channel_topics values(?,?,?,?)",(*binding,tid))
            question = redact_links(msg["text"])
        rid = c.execute("""insert into channel_requests(instance,mid,sender,thread,topic,question,reply,received)
                         values(?,?,?,?,?,?,?,?)""",(instance,msg["mid"],sender,msg["thread"],tid,question,reply,time.time())).lastrowid
        if msg["context"]:
            provider.put_key(target(instance,f"context/{rid}"),msg["context"])


def advance(c, row):
    """Reserve the turn in the same transaction as the inbox association."""
    if not row["turn"]:
        busy = c.execute("select 1 from turns where topic=? and status='running'",(row["topic"],)).fetchone()
        if not busy:
            try:
                agent.start(c,row["topic"],row["question"],False,request_id=row["id"])
            except Notice as exc:
                c.rollback()
                c.execute("update channel_requests set reply=? where id=?",(str(exc),row["id"]))
        return
    turn = c.execute("select status,events,answer from turns where id=? and topic=?",(row["turn"],row["topic"])).fetchone()
    if turn and turn["status"]=="running":
        if not row["notified"] and any(e.get("status")=="approval" for e in json.loads(turn["events"])):
            return "approval","请在本机 WebUI 查看并决定待审批操作。"
        return
    answer = turn["answer"] if turn and turn["status"]=="done" else "本轮未完成，请在本机话题查看详情。"
    c.execute("update channel_requests set reply=? where id=?",(answer,row["id"]))


def tick(account,secret,stopped):
    instance = account["id"]
    with db() as c:
        rows = c.execute("""select r.id from channel_requests r where instance=? and sent=0 and attempts<6
           and next_try<=? and not exists (select 1 from channel_requests p where p.topic=r.topic
             and p.id<r.id and p.sent=0 and p.attempts<6) order by id limit 100""",(instance,time.time())).fetchall()
    for (rid,) in rows:
        if stopped.is_set():
            return
        with db() as c:
            c.execute("begin immediate")
            row = c.execute("select * from channel_requests where id=? and sent=0",(rid,)).fetchone()
            if not row:
                continue
            outgoing = ("answer",row["reply"]) if row["reply"] is not None else advance(c,row)
        if not outgoing or stopped.is_set():
            continue
        label,answer = outgoing
        ref = target(instance,f"context/{rid}")
        offset = row["offset"] if label=="answer" else 0
        chunk = answer[offset:offset+(1600 if account["kind"]=="weixin" else 6000)]
        try:
            ctx = provider.key(ref) if account["kind"]=="weixin" else ""
            if ctx and time.time()-row["received"]>60:
                try:
                    config = protocol.wx(account["base"],"getconfig",{"ilink_user_id":row["sender"],"context_token":ctx},secret)
                except (Notice,OSError):
                    config = {}
                if config.get("context_token"):
                    ctx = config["context_token"]
                    provider.put_key(ref,ctx)
            protocol.send(account,secret,row,chunk,ctx,label+str(offset))
        except Exception:
            with db() as c:
                c.execute("update channel_requests set attempts=attempts+1,next_try=? where id=?",
                          (time.time()+min(60,2**min(6,row["attempts"]+1)),rid))
            health[instance,"send"] = "投递失败，请在此重试" if row["attempts"]>=5 else "投递失败，正在重试"
            continue
        with db() as c:
            if label=="answer" and offset+len(chunk)<len(answer):
                c.execute("update channel_requests set offset=?,attempts=0,next_try=0 where id=?",(offset+len(chunk),rid))
                continue
            column = "notified" if label=="approval" else "sent"
            c.execute(f"update channel_requests set {column}=1,attempts=0,next_try=0 where id=?",(rid,))
        if label=="answer" and account["kind"]=="weixin":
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
        with lock:
            if not stopped.is_set():
                receive(instance,msg)
                health[instance,"receive"] = "已接收 "+time.strftime("%H:%M:%S")
    delay = 1
    poll_timeout = 45
    while not stopped.is_set():
        try:
            if account["kind"]=="feishu":
                protocol.feishu_listen(account["account"],secret,stopped,inbound,connected)
            else:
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
    if not account["enabled"]:
        return
    delivery_locks.setdefault(instance,threading.Lock())
    stopped = workers[instance] = threading.Event()
    secret = provider.key(target(instance,"login"))
    health[instance,"connection"] = "连接中"
    for fn in (listen,deliver):
        threading.Thread(target=fn,args=(account,secret,stopped),daemon=True).start()


def configure(kind,account,secret,base):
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
            for row in c.execute("select id,kind,account,enabled from channel_accounts order by id desc"):
                i = row["id"]
                accounts.append(dict(row,connection=health.get((i,"connection"),"连接中") if row["enabled"] else "已停用",
                    receive=health.get((i,"receive"),"尚无收信"),send=health.get((i,"send"),"尚无回信")))
            peers = [dict(r) for r in c.execute("""select p.*,a.kind from channel_peers p join channel_accounts a
                                                    on a.id=p.instance where a.enabled=1 and p.approved=0""")]
            failed = [dict(r) for r in c.execute("""select r.id,r.mid,a.kind from channel_requests r
                       join channel_accounts a on a.id=r.instance where r.attempts>=6 and r.sent=0 and a.enabled=1""")]
            return dict(accounts=accounts,peers=peers,failed=failed)
    if name=="channel_retry":
        with db() as c:
            c.execute("update channel_requests set next_try=0,attempts=0 where id=? and attempts>=6",(a["id"],))
        return True
    if name=="channel_approve":
        with db() as c:
            if not c.execute("update channel_peers set approved=1 where instance=? and sender=? and code=?",
                             (a["instance"],a["sender"],a["code"])).rowcount:
                raise Notice("配对请求已变化。")
        return True
    if name=="channel_toggle":
        with lock, db() as c:
            row = c.execute("select * from channel_accounts where id=?",(a["instance"],)).fetchone()
            if not row:
                raise Notice("找不到渠道。")
            if a["enabled"]:
                c.execute("update channel_accounts set enabled=0 where kind=?",(row["kind"],))
            c.execute("update channel_accounts set enabled=? where id=?",(bool(a["enabled"]),row["id"]))
            c.commit()
            for item in c.execute("select * from channel_accounts where kind=?",(row["kind"],)):
                launch(dict(item))
        return True
    if kind not in ("feishu","weixin"):
        raise Notice("请选择聊天渠道。")
    if name=="channel_save" and kind=="feishu":
        protocol.feishu_token(a["account"],a["secret"])
        configure(kind,a["account"],a["secret"],protocol.FEISHU)
        return True
    if name=="channel_begin":
        device,url,base = protocol.login_begin(kind)
        sid = secrets.token_urlsafe(18)
        with lock:
            sessions[kind] = dict(id=sid,device=device,base=base,deadline=time.monotonic()+600)
        return dict(session=sid,matrix=protocol.qr_matrix(url))
    if name=="channel_poll":
        with lock:
            session = sessions.get(kind)
            if not session or a["session"]!=session["id"] or time.monotonic()>session["deadline"]:
                raise Notice("二维码已失效，请重新连接。")
        result = protocol.login_poll(kind,session,a.get("verify",""))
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
        for row in c.execute("select * from channel_accounts where enabled=1"):
            launch(dict(row))


def stop():
    with lock:
        for stopped in workers.values():
            stopped.set()
        workers.clear()


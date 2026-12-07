import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
import attachments
from project import Notice

DATA = Path(os.environ["LOCALAPPDATA"]) / "Personalbot"

@contextmanager
def db():
    con = sqlite3.connect(DATA / "personalbot.db", timeout=10)
    con.row_factory = sqlite3.Row
    try:
        with con:
            yield con
    finally:
        con.close()

def recover_interrupted(c):
    for turn in c.execute("select id,events from turns where status='running'").fetchall():
        events=json.loads(turn["events"])
        for event in events:
            pending=event.pop("card",None)
            if event["status"] not in ("running","approval"):
                continue
            awaiting=event["status"]=="approval" and pending is not None
            if (event["tool"] in ("edit_files","run_terminal") and not awaiting
                    or awaiting and pending["kind"]=="writeback"):
                event["effect"]=True
            event.update(status="error",detail="服务已重启，此次审批已失效。" if awaiting
                         else "上次执行中断，结果未确认。")
        detail="上次请求已中断，可以重试。"
        if any(event.get("effect") for event in events):
            detail="上次请求已中断，请核对已执行的操作后发送新消息。"
        c.execute("update turns set status='error',events=?,detail=? where id=?",
                  (json.dumps(events,ensure_ascii=False),detail,turn["id"]))

def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS topics(id INTEGER PRIMARY KEY,root TEXT,title TEXT NOT NULL,
            touched INTEGER NOT NULL,summary TEXT DEFAULT '',through_id INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY,topic INTEGER NOT NULL,
            question TEXT NOT NULL,answer TEXT DEFAULT '',events TEXT DEFAULT '[]',
            evidence TEXT DEFAULT '[]',status TEXT NOT NULL,detail TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS turns_topic ON turns(topic,id);
        CREATE TABLE IF NOT EXISTS prefs(id INTEGER PRIMARY KEY,text TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_names(root TEXT PRIMARY KEY,title TEXT NOT NULL);
        """)
        import channels
        c.executescript(channels.schema)
        if "received" not in {r[1] for r in c.execute("pragma table_info(channel_requests)")}:
            c.execute("alter table channel_requests add column received real default 0")
        c.execute("begin immediate")
        for column in ("part_label","part_text"):
            if column not in {r[1] for r in c.execute("pragma table_info(channel_requests)")}:
                c.execute(f"alter table channel_requests add column {column} text")
        if "discussion" not in {r[1] for r in c.execute("pragma table_info(channel_topics)")}:
            c.execute("""create table channel_bindings(instance integer, chat text, is_group integer, discussion text not null,
                       topic integer, primary key(instance,chat,is_group,discussion))""")
            c.execute("insert into channel_bindings select instance,chat,is_group,'',topic from channel_topics")
            c.execute("drop trigger channel_topic_deleted")
            c.execute("drop table channel_topics")
            c.execute("alter table channel_bindings rename to channel_topics")
            c.execute(channels.schema[channels.schema.index("create trigger"):])
        if "delivery" not in {r[1] for r in c.execute("pragma table_info(channel_requests)")}:
            c.execute("alter table channel_requests add column delivery text default 'pending'")
            c.execute("update channel_requests set delivery=case when sent then 'sent' when attempts>0 or reply is not null then 'uncertain' else 'pending' end")
        c.execute("update channel_requests set delivery='uncertain' where delivery='sending'")
        # Older V3 profiles used a separate reader and a different default search provider.
        c.execute("""update settings set value=json_set(value,'$.provider','bing')
                     where name='web_v3' and json_valid(value) and json_extract(value,'$.provider')='duckduckgo'""")
        c.execute("""update settings set value=json_remove(value,'$.jina','$.jina_saved')
                     where name='web_v3' and json_valid(value) and
                     (json_type(value,'$.jina') is not null or json_type(value,'$.jina_saved') is not null)""")
        recover_interrupted(c)
        if "exchange" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column exchange text default '[]'")
        columns = {r[1] for r in c.execute("pragma table_info(topics)")}
        if "custom_title" not in columns:
            c.execute("alter table topics add column custom_title integer not null default 0")
        if "access" not in columns:
            c.execute("alter table topics add column access text not null default 'read'")
        if "epoch" not in columns:
            c.execute("alter table topics add column epoch integer not null default 0")
        if "archived" not in columns:
            c.execute("alter table topics add column archived integer not null default 0")
        if "source_root" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column source_root text")
            c.execute("""update turns set source_root=(select root from topics where id=turns.topic)""")
        c.execute("""create trigger if not exists record_turn_source after insert on turns
                     begin update turns set source_root=(select root from topics where id=new.topic)
                     where id=new.id; end""")
        if "origin" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column origin text not null default 'local'")
        attachments.initialize(c)
        import skills
        skills.initialize(c)
        # Keep IDs stable across deletes, including for databases created before deletion existed.
        c.execute("""insert or ignore into settings(name,value)
                     select 'last_topic_id',coalesce(max(id),0) from topics""")
        if not c.execute("select 1 from topics where archived=0").fetchone():
            new_topic(c)
        # Existing databases resumed the first visible topic in the sidebar.
        c.execute("""insert or ignore into settings(name,value)
                     select 'active_topic',id from topics where archived=0
                     order by touched desc,id desc limit 1""")

def remember_topic(c, tid):
    c.execute("insert or replace into settings(name,value) values('active_topic',?)",(tid,))

def new_topic(c, root=None, *, activate=True):
    c.execute("""update settings set value=max(cast(value as integer),
                 (select coalesce(max(id),0) from topics))+1 where name='last_topic_id'""")
    tid = c.execute("""insert into topics(id,root,title,touched)
                        select value,?,?,? from settings where name='last_topic_id'""",
                     (root,"新话题",time.time_ns())).lastrowid
    if activate:
        remember_topic(c,tid)
    return tid

def rename_topic(c, tid, title, previous_title=None):
    current = topic(c,tid)["title"]
    title = title.strip() if isinstance(title,str) else ""
    if not title or len(title.splitlines()) != 1:
        raise Notice("请输入非空的单行对话名称。")
    if previous_title is not None and current not in (previous_title,title):
        raise Notice("对话名称已变更，请重新打开重命名窗口。")
    c.execute("update topics set title=?,custom_title=1 where id=?", (title,tid))
    return True

def delete_topic(c, tid):
    root = topic(c, tid)["root"]
    if c.execute("select 1 from turns where topic=? and status='running'", (tid,)).fetchone():
        raise Notice("话题正在生成回复，请等回复结束后再删除。")
    c.execute("delete from turns where topic=?", (tid,))
    c.execute("delete from topics where id=?", (tid,))
    return next_after_removal(c,tid,root)

def next_after_removal(c, tid, root):
    next_topic = c.execute("""select id from topics where archived=0
                              order by (root is ?) desc,touched desc,id desc limit 1""",
                           (root,)).fetchone()
    if not next_topic:
        return new_topic(c)
    next_id = next_topic["id"]
    c.execute("update settings set value=? where name='active_topic' and value=?",(next_id,tid))
    return next_id

def archive_topic(c, tid, archived):
    t = topic(c, tid)
    if type(archived) is not bool:
        raise Notice("请选择归档或恢复。")
    if t["archived"] != archived:
        c.execute("update topics set archived=?,epoch=epoch+1,touched=? where id=?",
                  (archived,time.time_ns(),tid))
    if archived:
        return next_after_removal(c,tid,t["root"])
    remember_topic(c,tid)
    return tid

def move_topic(c, tid, root):
    t = topic(c, tid)
    if t["archived"]:
        raise Notice("请先恢复已归档的对话。")
    if t["root"] != root:
        c.execute("update topics set root=?,access='read',epoch=epoch+1,touched=? where id=?",
                  (root,time.time_ns(),tid))
    return tid

def set_access(c, tid, access):
    t = topic(c, tid)
    if t["archived"] or access not in ("read","write"):
        raise Notice("请选择有效的对话文件权限。")
    if t["access"] != access:
        c.execute("update topics set access=?,epoch=epoch+1 where id=?", (access,tid))
    return access

def reference_root(c, tid, turn, path, line):
    root = topic(c,tid)["root"]
    row = c.execute("select evidence,source_root from turns where topic=? and id=?", (tid,turn)).fetchone()
    if not row or f"{path}#L{line}" not in json.loads(row["evidence"]):
        raise Notice("未找到该条消息的源码引用。")
    source = row["source_root"]
    if not root or source != root:
        raise Notice("该引用来自原工作区，当前对话无权打开此来源。")
    return root

def topic(c, tid):
    row = c.execute("select * from topics where id=?", (tid,)).fetchone()
    if not row:
        raise Notice("话题不存在。")
    return dict(row)

def settings(c):
    row = c.execute("select value from settings where name='model'").fetchone()
    return json.loads(row[0]) if row else {}

def prefs(c):
    return [dict(r) for r in c.execute("select * from prefs order by id")]

def state(tid=None):
    with db() as c:
        c.execute("begin")
        topics = [dict(r) for r in c.execute("""select id,title,root,access,epoch,archived from topics
                                               order by archived,touched desc,id desc""")]
        if tid is None:
            saved = c.execute("""select t.id from topics t join settings s on t.id=s.value
                                 where s.name='active_topic'""").fetchone()
            tid = saved["id"] if saved else topics[0]["id"]
        topic(c,tid)
        turns = []
        for row in c.execute("select * from turns where topic=? order by id",(tid,)):
            v = dict(row)
            v.pop("exchange",None)
            for k in ("events","evidence"):
                v[k] = json.loads(v[k])
            v["attachments"] = attachments.metadata(c,tid,v["id"])
            turns.append(v)
        section = c.execute("select value from settings where name='settings_section'").fetchone()
        names = dict(c.execute("select root,title from workspace_names"))
        return dict(workspace_names=names,settings_section=section[0] if section else "config",channels_active=bool(c.execute("select 1 from channel_accounts where kind='weixin' and enabled=1").fetchone()),topics=topics,active=tid,turns=turns,settings=settings(c),prefs=prefs(c))


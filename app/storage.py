import hashlib
import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
import attachments
from project import Notice

DATA = Path(os.environ["LOCALAPPDATA"]) / "Personalbot"
QUEUE_PAUSED = 2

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
    c.execute("update turn_inputs set status='unused' where status in ('pending','ready')")
    for turn in c.execute("select id,events from turns where status='running'").fetchall():
        events=json.loads(turn["events"])
        for event in events:
            pending=event.pop("card",None)
            if event["status"] not in ("running","approval","input"):
                continue
            if event["status"]=="input":
                event.update(status="error",detail="服务已重启，规划提问已结束。")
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
        c.execute("update turns set status='error',events=?,detail=?,model_wait=null where id=?",
                  (json.dumps(events,ensure_ascii=False),detail,turn["id"]))
        c.execute("update turns set finished_at=null where id=?",(turn["id"],))

def activity_rank(events_column):
    return f"""(select coalesce(max(case e.value ->> '$.status' when 'approval' then 2
        when 'input' then (e.value ->> '$.response') is null else 0 end),0)
        from json_each({events_column}) e)"""

def index_change_paths(c):
    if c.execute("select 1 from sqlite_master where type='table' and name='turn_change_paths'").fetchone():
        return
    c.execute("create table turn_change_paths(turn integer primary key,topic integer not null,paths text)")
    c.execute("create index changes_by_topic on turn_change_paths(topic,turn)")

    def project(source):
        return f"""insert into turn_change_paths(turn,topic,paths)
            select t.id,t.topic,case when t.status!='running' then (
              select json_group_array(distinct ch.value ->> '$.path')
              from json_each(t.events) ev, json_each(ev.value,'$.changes') ch
              where ev.type='object' and ev.value ->> '$.status'='done'
                and json_type(ev.value,'$.changes')='array' and ch.type='object'
                and json_type(ch.value,'$.path')='text'
            ) end from turns t where {source} and (t.status='running'
            or instr(t.events,'"changes"')>0 and json_valid(t.events))"""

    c.execute(project("1"))
    c.execute(f"""create trigger index_new_changes after insert on turns
        begin {project("t.id=new.id")}; end""")
    c.execute(f"""create trigger index_edited_changes after update of id,topic,status,events on turns
        begin delete from turn_change_paths where turn=old.id; {project("t.id=new.id")}; end""")
    c.execute("""create trigger delete_change_paths after delete on turns
        begin delete from turn_change_paths where turn=old.id; end""")

def initialize():
    DATA.mkdir(parents=True, exist_ok=True)
    with db() as c:
        c.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS settings(name TEXT PRIMARY KEY,value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS model_profiles(id INTEGER PRIMARY KEY AUTOINCREMENT,base TEXT NOT NULL,
            model TEXT NOT NULL,config TEXT NOT NULL,UNIQUE(base,model));
        CREATE TABLE IF NOT EXISTS topic_models(topic INTEGER PRIMARY KEY,profile INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS topic_efforts(topic INTEGER PRIMARY KEY,base TEXT NOT NULL,model TEXT NOT NULL,effort TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS topics(id INTEGER PRIMARY KEY,root TEXT,title TEXT NOT NULL,
            touched INTEGER NOT NULL,summary TEXT DEFAULT '',through_id INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS turns(id INTEGER PRIMARY KEY,topic INTEGER NOT NULL,
            question TEXT NOT NULL,answer TEXT DEFAULT '',events TEXT DEFAULT '[]',
            evidence TEXT DEFAULT '[]',status TEXT NOT NULL,detail TEXT DEFAULT '');
        CREATE INDEX IF NOT EXISTS turns_topic ON turns(topic,id);
        CREATE INDEX IF NOT EXISTS turns_running ON turns(topic) WHERE status='running';
        CREATE INDEX IF NOT EXISTS turns_plans ON turns(id) WHERE substr(question,1,5)='/plan';
        CREATE TABLE IF NOT EXISTS turn_control(turn INTEGER PRIMARY KEY,topic INTEGER NOT NULL,attempt TEXT NOT NULL,requested INTEGER NOT NULL DEFAULT 0);
        CREATE TRIGGER IF NOT EXISTS finish_turn_control AFTER UPDATE OF status ON turns WHEN new.status!='running'
            BEGIN DELETE FROM turn_control WHERE turn=new.id; END;
        CREATE TRIGGER IF NOT EXISTS delete_turn_control AFTER DELETE ON turns
            BEGIN DELETE FROM turn_control WHERE turn=old.id; END;
        CREATE TABLE IF NOT EXISTS turn_inputs(id integer primary key,topic integer not null,turn integer not null,
            wait text unique not null,text text not null,status text not null);
        CREATE INDEX IF NOT EXISTS turn_inputs_scope ON turn_inputs(topic,turn,id);
        CREATE TRIGGER IF NOT EXISTS delete_turn_inputs AFTER DELETE ON turns
            BEGIN DELETE FROM turn_inputs WHERE turn=old.id AND topic=old.topic; END;
        CREATE TRIGGER IF NOT EXISTS delete_topic_model AFTER DELETE ON topics
            BEGIN DELETE FROM topic_models WHERE topic=old.id; END;
        CREATE TRIGGER IF NOT EXISTS delete_topic_effort AFTER DELETE ON topics
            BEGIN DELETE FROM topic_efforts WHERE topic=old.id; END;
        CREATE TABLE IF NOT EXISTS local_submissions(id text primary key,topic integer not null,digest text not null);
        CREATE INDEX IF NOT EXISTS local_submissions_topic ON local_submissions(topic);
        CREATE TRIGGER IF NOT EXISTS delete_local_submissions AFTER DELETE ON topics
            BEGIN DELETE FROM local_submissions WHERE topic=old.id; END;
        CREATE TABLE IF NOT EXISTS prefs(id INTEGER PRIMARY KEY,text TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS workspace_names(root TEXT PRIMARY KEY,title TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS topic_quotes(topic integer primary key,turn integer not null,source_topic integer not null,
            source_turn integer not null,source_title text not null,instance integer,sender text,request_id text unique not null);
        CREATE INDEX IF NOT EXISTS quotes_by_source ON topic_quotes(source_topic,source_turn);
        CREATE TRIGGER IF NOT EXISTS delete_topic_quote AFTER DELETE ON topics
            BEGIN DELETE FROM topic_quotes WHERE topic=old.id; END;
        """)
        import channels
        c.executescript(channels.schema)
        if "received" not in {r[1] for r in c.execute("pragma table_info(channel_requests)")}:
            c.execute("alter table channel_requests add column received real default 0")
        c.execute("begin immediate")
        control_fields={r[1] for r in c.execute("pragma table_info(turn_control)")}
        for column in ("model_stamp","tool_wait"):
            if column not in control_fields:
                c.execute(f"alter table turn_control add column {column} text")
        if "branched" not in {r[1] for r in c.execute("pragma table_info(topic_quotes)")}:
            c.execute("alter table topic_quotes add column branched integer not null default 0")
        if "revised" not in {r[1] for r in c.execute("pragma table_info(topic_quotes)")}:
            c.execute("alter table topic_quotes add column revised integer not null default 0")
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
        c.execute("""update settings set value=json_set(value,'$.provider','bing')
                     where name='web_v3' and json_valid(value) and json_extract(value,'$.provider')='duckduckgo'""")
        c.execute("""update settings set value=json_remove(value,'$.jina','$.jina_saved')
                     where name='web_v3' and json_valid(value) and
                     (json_type(value,'$.jina') is not null or json_type(value,'$.jina_saved') is not null)""")
        turn_columns={r[1] for r in c.execute("pragma table_info(turns)")}
        if "model_wait" not in turn_columns:
            c.execute("alter table turns add column model_wait text")
        if "usage" not in turn_columns:
            c.execute("alter table turns add column usage text")
        if "retry_at" not in turn_columns:
            c.execute("alter table turns add column retry_at real")
        for field in ("started_at","finished_at"):
            if field not in turn_columns:
                c.execute(f"alter table turns add column {field} real")
        c.execute("""create trigger if not exists record_turn_finish after update of status on turns
            when old.status='running' and new.status!='running' and new.started_at is not null
            begin update turns set finished_at=max(new.started_at,(julianday('now')-2440587.5)*86400)
            where id=new.id; end""")
        c.execute("drop index if exists turns_usage")
        c.execute("create index if not exists turns_usage_data on turns(topic,id,usage) where usage is not null")
        recover_interrupted(c)
        followup_columns = {r[1] for r in c.execute("pragma table_info(followups)")}
        legacy_queue=bool(followup_columns) and "id" not in followup_columns
        if legacy_queue:
            c.execute("drop trigger if exists delete_followup")
            c.execute("alter table followups rename to previous_followups")
        c.execute("""create table if not exists followups(id integer primary key,topic integer not null,
            after_turn integer not null,epoch integer not null,model text not null,text text not null,
            held integer not null default 0,revision text not null,reason text not null default '',
            position integer not null default 1,pause_version integer not null default 0)""")
        if legacy_queue:
            revision="coalesce(revision,lower(hex(randomblob(16))))" if "revision" in followup_columns else "lower(hex(randomblob(16)))"
            reason="reason" if "reason" in followup_columns else "''"
            c.execute(f"""insert into followups(topic,after_turn,epoch,model,text,held,revision,reason)
                          select topic,after_turn,epoch,model,text,held,{revision},{reason} from previous_followups""")
            c.execute("drop table previous_followups")
        elif followup_columns and "position" not in followup_columns:
            c.execute("alter table followups add column position integer not null default 1")
            c.execute("update followups set position=id")
            c.execute("drop index if exists followups_order")
        if followup_columns and not legacy_queue and "pause_version" not in followup_columns:
            c.execute("alter table followups add column pause_version integer not null default 0")
        c.execute("create index if not exists followups_order on followups(topic,position,id)")
        c.execute("""create trigger if not exists delete_followup after delete on topics
                     begin delete from followups where topic=old.id; end""")
        c.execute("update followups set held=1,reason='服务已重启' where held!=1")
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
        if "pinned" not in columns:
            c.execute("alter table topics add column pinned integer not null default 0")
        if "body_stamp" not in columns:
            c.execute("alter table topics add column body_stamp text")
            c.execute("update topics set body_stamp=lower(hex(randomblob(16)))")
        if "read_through" not in columns:
            c.execute("alter table topics add column read_through integer not null default 0")
            c.execute("""update topics set read_through=coalesce(
                (select id from turns where topic=topics.id and status!='running' order by id desc limit 1),0)""")
        c.execute("create table if not exists topic_catalog(id integer primary key check(id=1),stamp text not null)")
        c.execute("insert or ignore into topic_catalog values(1,lower(hex(randomblob(16))))")
        c.execute("drop trigger if exists catalog_turn_activity")
        for trigger,event in (
            ("topic_insert","after insert on topics"),
            ("topic_delete","after delete on topics"),
            ("topic_update","after update of id,title,root,access,epoch,archived,pinned,touched,read_through on topics"),
            ("turn_insert","after insert on turns"),
            ("turn_delete","after delete on turns"),
            ("turn_state","after update of topic,id,status on turns"),
            ("turn_waiting","after update of events on turns when new.status='running' and old.events is not new.events and "
             +activity_rank("old.events")+" != "+activity_rank("new.events")),
        ):
            c.execute(f"""create trigger if not exists catalog_{trigger} {event}
                          begin update topic_catalog set stamp=lower(hex(randomblob(16))) where id=1; end""")
        if "source_root" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column source_root text")
            c.execute("""update turns set source_root=(select root from topics where id=turns.topic)""")
        c.execute("""create trigger if not exists record_turn_source after insert on turns
                     begin update turns set source_root=(select root from topics where id=new.topic)
                     where id=new.id; end""")
        if "origin" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column origin text not null default 'local'")
        index_change_paths(c)
        for name,event in (("insert","insert"),("change","update of question,answer,events,evidence,detail,source_root,id,topic")):
            c.execute(f"""create trigger if not exists turn_body_{name} after {event} on turns
                         begin update topics set body_stamp=lower(hex(randomblob(16))) where id=new.topic; end""")
        import memory
        memory.initialize(c)
        attachments.initialize(c)
        import skills
        skills.initialize(c)
        c.execute("""insert or ignore into settings(name,value)
                     select 'last_topic_id',coalesce(max(id),0) from topics""")
        if not c.execute("select 1 from topics where archived=0").fetchone():
            new_topic(c)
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

def insert_turn(c,tid,question,origin,status):
    return c.execute("""insert into turns(id,topic,question,origin,status)
                    select max(coalesce((select max(id) from turns),0),
                               coalesce((select max(turn) from memory_floor),0))+1,?,?,?,?""",
                     (tid,question,origin,status)).lastrowid

def request_with_inputs(c,tid,turn,question):
    notes=c.execute("select text from turn_inputs where topic=? and turn=? and status='included' order by id",(tid,turn))
    return question+"".join("\n\n用户补充："+row["text"] for row in notes)

def confirmed_questions(c,turn):
    rows=c.execute("""select j.value from turns t,json_each(t.events) j where t.id=?
        and j.value ->> '$.tool'='request_user_input' and json_type(j.value,'$.response')='text'
        and length(j.value ->> '$.response')>0 order by j.key""",(turn,))
    return [json.loads(row[0]) for row in rows]

def quote_turn(c,tid,turn,epoch,request_id,*,branch=False,revise=False):
    import memory
    parent=topic(c,tid)
    if not isinstance(request_id,str) or not 16<=len(request_id)<=64 or type(turn) is not int:
        raise Notice("新对话请求无效。")
    previous=c.execute("select topic,source_topic,source_turn,branched,revised from topic_quotes where request_id=?",(request_id,)).fetchone()
    if previous:
        if (previous["source_topic"]!=tid or previous["source_turn"]!=turn or bool(previous["branched"])!=branch
                or previous["revised"] or revise):
            raise Notice("请重新选择要引用的回复。")
        return previous["topic"]
    if parent["epoch"]!=epoch:
        raise Notice("工作区或权限已变化，请刷新后重新选择回复。")
    eligible="status='done' and answer!='' and origin!='restore' and (origin!='local' or substr(question,1,1)!='!')"
    original=c.execute(f"select source_root,origin,question from turns where topic=? and id=? and {eligible}",(tid,turn)).fetchone()
    if not original:
        raise Notice("请选择此对话中已完成的问答。")
    root=parent["root"] if not parent["archived"] and original["source_root"]==parent["root"] else None
    if revise:
        command=original["question"].strip().split(maxsplit=1)
        if (not branch or original["origin"]!="local" or parent["archived"] or original["source_root"]!=parent["root"]
                or not command or command[0].startswith("!") or command[0].startswith("/") and command[0]!="/plan"):
            raise Notice("请选择当前工作区里已完成的本机提问或规划。")
    child=new_topic(c,root,activate=False)
    c.execute("insert into topic_models(topic,profile) select ?,profile from topic_models where topic=?",(child,tid))
    c.execute("insert into topic_efforts(topic,base,model,effort) select ?,base,model,effort from topic_efforts where topic=?",(child,tid))
    title=" ".join(parent["title"].splitlines()).removeprefix("续聊 · ").removeprefix("分支 · ")
    rename_topic(c,child,("分支 · " if branch else "续聊 · ")+title[:48])
    rows=c.execute(f"""select id,question,answer,evidence,source_root from turns where topic=?
                    and id between ? and ? and {eligible} order by id""",(tid,0 if branch else turn,turn-1 if revise else turn))
    seed=0
    for row in rows:
        question=request_with_inputs(c,tid,row["id"],row["question"])
        if row["question"].startswith("/plan"):
            for event in confirmed_questions(c,row["id"]):
                question+="\n\n规划提问："+event["question"]+"\n用户回答："+event["response"]
        seed=insert_turn(c,child,question,"quote","done")
        c.execute("update turns set answer=?,evidence=?,source_root=? where id=?",
                  (row["answer"],row["evidence"],row["source_root"],seed))
    peer=memory.topic_peer(c,tid)
    c.execute("""insert into topic_quotes(topic,turn,source_topic,source_turn,source_title,instance,sender,request_id,branched,revised)
                 values(?,?,?,?,?,?,?,?,?,?)""",(child,0 if revise else seed,tid,turn,parent["title"],
                 *(tuple(peer) if peer else (None,None)),request_id,branch,revise))
    return child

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

def completed_changes(events, event_index=None):
    if isinstance(events,str):
        events=json.loads(events)
    if event_index is not None:
        events=events[event_index:event_index+1]
    return [ch for event in events if event.get("status")=="done"
            for ch in event.get("changes",[]) if isinstance(ch,dict) and isinstance(ch.get("path"),str)]

def change_range(c,tid,epoch,first,last):
    current=topic(c,tid)
    if not current["root"] or current["epoch"]!=epoch or first>=last:
        raise Notice("请选择当前工作区内不同的两轮改动。")
    rows=c.execute("""select t.id,t.events,t.status,t.origin,substr(t.question,1,1) as first_char from turn_change_paths p
        join turns t on t.topic=p.topic and t.id=p.turn
        where p.topic=? and p.turn between ? and ? and t.source_root=?
        order by p.turn""",(tid,first,last,current["root"]))
    changes=[]
    reviewable=True
    size=count=0
    for row in rows:
        if row["status"]=="running":
            raise Notice("所选范围包含正在执行的轮次，请等它结束再查看。")
        events=json.loads(row["events"])
        entries=completed_changes(events)
        if not entries:
            continue
        if row["origin"]!="local" or row["first_char"]=="!" or any(ev.get("direct") for ev in events):
            reviewable=False
        count+=1
        for entry in entries:
            size+=len(json.dumps(entry,ensure_ascii=False).encode())
            if size>8*1024*1024 or len(changes)>=500:
                raise Notice("本次对比超过 8 MiB 或 500 项写回，请缩小轮次范围。")
            changes.append(dict(entry,origin_turn=row["id"]))
    if not changes or changes[0]["origin_turn"]!=first or changes[-1]["origin_turn"]!=last:
        raise Notice("所选轮次已变化，请重新打开对话改动。")
    return dict(topic=tid,id=last,first_turn=first,changed_turns=count,source_root=current["root"],
                reviewable=reviewable,changes=changes)

def change_source(c,tid,epoch,source,source_epoch):
    import memory
    current=topic(c,tid)
    destination=topic(c,source)
    if (not current["root"] or current["archived"] or current["epoch"]!=epoch
            or destination["archived"] or destination["epoch"]!=source_epoch
            or memory.scope(c,tid)!=memory.scope(c,source)):
        raise Notice("改动来源已变化，请重新查看工作区改动。")
    return destination

def change_history(c,tid,epoch,query,before,turn=None,event_index=None,*,workspace=False):
    current=topic(c,tid)
    if not current["root"] or epoch!=current["epoch"]:
        raise Notice("工作区已变化，请重新打开对话改动。")
    if not isinstance(query,str) or len(query)>32769 or type(before) is not int or not 0<before<=LAST_TURN:
        raise Notice("请输入有效的文件路径或轮次位置。")
    query=query.strip().replace("\\","/")
    if len(query)>=2 and query.startswith('"') and query.endswith('"'):
        exact=query[1:-1].lower()
        def includes(path):
            return path.lower()==exact
    else:
        folded=query.casefold()
        def includes(path):
            return folded in path.casefold()
    if turn is not None:
        row=c.execute("""select origin,substr(question,1,1) as first_char,events from turns
            where id=? and topic=? and source_root=? and id<?""",(turn,tid,current["root"],before)).fetchone()
        changes=completed_changes(row["events"],event_index) if row else []
        if not any(includes(ch["path"]) for ch in changes):
            raise Notice("当前工作区中找不到这轮已写回的改动。")
        direct=row["origin"]=="local" and row["first_char"]=="!"
        return dict(topic=tid,id=turn,source_root=current["root"],origin=row["origin"],direct=direct,changes=changes)
    if workspace:
        import memory
        if current["archived"]:
            raise Notice("请从未归档的对话查看工作区改动。")
        identity=memory.scope(c,tid)
        allowed={tid:True}
        rows=c.execute("""select p.turn,p.topic,p.paths,t.title,t.epoch from turn_change_paths p
            join topics t on t.id=p.topic where t.root=? and t.archived=0 and p.turn<? order by p.turn desc""",
            (current["root"],before))
    else:
        rows=c.execute("""select turn,topic,paths from turn_change_paths
            where topic=? and turn<? order by turn desc""",(tid,before))
    matches=[]
    for row in rows:
        paths=None
        if row["paths"] is not None:
            paths=[path for path in json.loads(row["paths"]) if includes(path)]
            if not paths:
                continue
        source=row["topic"]
        if workspace:
            if source not in allowed:
                allowed[source]=memory.scope(c,source)==identity
            if not allowed[source]:
                continue
        entry=c.execute("""select origin,substr(question,1,120) as excerpt,
                       case when status='running' then events end as live_events
                       from turns where id=? and topic=? and source_root=?""",
                        (row["turn"],source,current["root"])).fetchone()
        if not entry:
            continue
        if paths is None:
            paths=list(dict.fromkeys(ch["path"] for ch in completed_changes(entry["live_events"])
                                     if includes(ch["path"])))
            if not paths:
                continue
        if len(matches)==20:
            return dict(matches=matches,more=True)
        direct=entry["origin"]=="local" and entry["excerpt"].startswith("!")
        record=dict(turn=row["turn"],direct=direct,paths=paths,excerpt="" if direct else entry["excerpt"])
        if workspace:
            record.update(source_topic=source,source_epoch=row["epoch"],source_title=row["title"])
        matches.append(record)
    return dict(matches=matches,more=False)

def reference_root(c, tid, turn, path, line):
    root = topic(c,tid)["root"]
    row = c.execute("select evidence,source_root from turns where topic=? and id=?", (tid,turn)).fetchone()
    if not row or f"{path}#L{line}" not in json.loads(row["evidence"]):
        raise Notice("未找到该条消息的源码引用。")
    source = row["source_root"]
    if not root or source != root:
        raise Notice("该引用来自原工作区，当前对话无权打开此来源。")
    return root

def recorded_source_line(c,tid,turn,root,path,line):
    rows=c.execute("""select exchange from turns where id in
        (select id from turns where topic=? and id<=? and source_root=? order by id desc limit 32)
        and exchange!='[]' and exists(select 1 from json_each(evidence) where value=?)
        order by id desc""",(tid,turn,root,f"{path}#L{line}"))
    for row in rows:
        calls={}
        found=None
        for message in json.loads(row[0]):
            if message.get("role")=="assistant":
                calls={call.get("id"):call.get("function",{}) for call in message.get("tool_calls") or []}
                continue
            function=calls.get(message.get("tool_call_id"),{})
            name=function.get("name")
            if message.get("role")!="tool" or name not in ("read_file","search_text"):
                continue
            try:
                result=json.loads(message["content"])
                if name=="read_file" and result.get("path")==path and type(result.get("start")) is int:
                    index=line-result["start"]
                    if 0<=index<len(result["lines"]):
                        found=("line",result["lines"][index],None)
                elif name=="search_text":
                    for hit in result.get("matches",[]):
                        if hit["path"]==path and hit["line"]==line:
                            found=("snippet",hit["text"],None)
                            args=json.loads(function.get("arguments","{}"))
                            query=args.get("query")
                            if isinstance(query,str) and query.strip():
                                if args.get("case_sensitive") or args.get("whole_word"):
                                    found=("literal",hit["text"],args)
                                else:
                                    found=("snippet",hit["text"],query.casefold())
            except (ValueError,KeyError,TypeError,AttributeError):
                continue
        if found and isinstance(found[1],str):
            return None if "[已隐藏敏感链接]" in found[1] else found
    return None

def topic(c, tid):
    row = c.execute("select * from topics where id=?", (tid,)).fetchone()
    if not row:
        raise Notice("话题不存在。")
    return dict(row)

def base_settings(c,tid=None):
    if tid is not None:
        row=c.execute("select config from model_profiles p join topic_models t on t.profile=p.id where t.topic=?",(tid,)).fetchone()
        if row:
            return json.loads(row[0])
    row = c.execute("select value from settings where name='model'").fetchone()
    return json.loads(row[0]) if row else {}

def topic_effort(c,tid,config):
    row=c.execute("select effort from topic_efforts where topic=? and base=? and model=?",
                  (tid,config.get("base"),config.get("model"))).fetchone()
    return row[0] if row else None

def with_effort(config,choice):
    if choice is None:
        return config
    effective=dict(config)
    if choice: effective["reasoning_effort"]=choice
    else: effective.pop("reasoning_effort",None)
    return effective

def settings(c,tid=None):
    cfg=base_settings(c,tid)
    return with_effort(cfg,topic_effort(c,tid,cfg)) if tid is not None else cfg

def model_editor_revision(c):
    row=c.execute("select value from settings where name='model_editor_revision'").fetchone()
    return row[0] if row else "initial"

def model_stamp(cfg):
    route=[cfg.get("base"),cfg.get("model")]
    if cfg.get("reasoning_effort"):
        route.append(cfg["reasoning_effort"])
    if "call_limit" in cfg:
        route.append(cfg["call_limit"])
    return hashlib.sha256(json.dumps(route,separators=(",",":")).encode()).hexdigest()

def prefs(c):
    import memory
    return memory.preferences(c,"local")

READING_SIZES={"prose":(15,(14,15,16,18,20,22)),"code":(14,(12,13,14,16,18,20))}

def reading_sizes(c):
    sizes={key:default for key,(default,_) in READING_SIZES.items()}
    for name,value in c.execute("select name,value from settings where name in ('font_prose','font_code')"):
        key=name[5:]
        if value in {str(n) for n in READING_SIZES[key][1]}:
            sizes[key]=int(value)
    return sizes

LAST_TURN = (1<<63)-1

def defer_large_diffs(page,root):
    for turn in page["turns"]:
        if not root or turn["source_root"]!=root:
            continue
        for index,event in enumerate(turn.get("events",())):
            changes=event.get("changes")
            if (event.get("status")!="done" or not isinstance(changes,list)
                    or not all(isinstance(ch,dict) and isinstance(ch.get("path"),str) for ch in changes)):
                continue
            if sum(len(ch["diff"]) for ch in changes if isinstance(ch.get("diff"),str))>4096:
                event["changes"]=[{k:v for k,v in ch.items() if k!="diff"} for ch in changes]
                event["diff_event"]=index
    return page

def turn_range(c, tid, first, last, *, omit_body=False):
    files = {}
    inputs={}
    for row in c.execute("select id,turn,text,status from turn_inputs where topic=? and turn between ? and ? order by turn,id",(tid,first,last)):
        inputs.setdefault(row["turn"],[]).append(dict(id=row["id"],text=row["text"],status=row["status"]))
    for row in c.execute("select a.turn,"+attachments.FIELDS+attachments.JOIN+
                         "and a.turn between ? and ? order by a.turn,a.id", (tid,first,last)):
        file = dict(row)
        files.setdefault(file.pop("turn"), []).append(file)
    turns = []
    fields="" if omit_body else ",question,answer,events,evidence,detail"
    for row in c.execute(f"""select id,topic,status,source_root,origin,model_wait,retry_at,
                            started_at,finished_at,usage is not null as has_usage{fields}
                            from turns where topic=? and id between ? and ? order by id""",(tid,first,last)):
        item = dict(row)
        for key in ("retry_at","started_at","finished_at","has_usage"):
            if not item[key]:
                del item[key]
        if not omit_body:
            for field in ("events","evidence"):
                item[field] = json.loads(item[field])
        item["attachments"] = files.get(item["id"], [])
        if item["id"] in inputs:
            item["inputs"]=inputs[item["id"]]
        if item["status"]=="running":
            control=c.execute("""select ctl.attempt,ctl.requested,ctl.model_stamp,ctl.tool_wait,t.usage
                from turn_control ctl join turns t on t.id=ctl.turn and t.topic=ctl.topic
                where ctl.turn=? and ctl.topic=?""",(item["id"],tid)).fetchone()
            if control:
                item["attempt"]=control["attempt"]
                item["stopping"]=bool(control["requested"])
                item["model_stamp"]=control["model_stamp"]
                if control["tool_wait"] and not item["stopping"]:
                    item["tool_wait"]=control["tool_wait"]
                if control["usage"]:
                    usage=json.loads(control["usage"])
                    if "call_limit" in usage:
                        item["call_progress"]=dict(completed=usage["calls"],limit=usage["call_limit"])
        turns.append(item)
    return turns

def history_window(c,tid,last,include=None):
    ids = c.execute("select id from turns where topic=? and id<=? order by id desc limit 51",(tid,last)).fetchall()
    first = ids[min(49,len(ids)-1)][0] if ids else 0
    if type(include) is int and 0<include<first and c.execute("select 1 from turns where topic=? and id=?",(tid,include)).fetchone():
        first = include
    earlier = len(ids)>50 and bool(c.execute("select 1 from turns where topic=? and id<? limit 1",(tid,first)).fetchone())
    return turn_range(c,tid,first,last),earlier

def historical_page(c,tid,anchor,direction,before):
    if (type(anchor) is not int or type(before) is not int or anchor>=before
            or not c.execute("select 1 from turns where topic=? and id=?",(tid,anchor)).fetchone()):
        raise Notice("此历史位置已失效，请重新搜索。")
    if direction=="before":
        turns,earlier=history_window(c,tid,anchor-1)
    else:
        if direction=="around":
            previous=c.execute("select id from turns where topic=? and id<=? order by id desc limit 21",
                               (tid,anchor)).fetchall()
            start=previous[-1][0]
        elif direction=="after":
            start=anchor+1
        else:
            raise Notice("翻页方向无效。")
        ids=c.execute("select id from turns where topic=? and id>=? and id<? order by id limit 50",
                      (tid,start,before)).fetchall()
        turns=turn_range(c,tid,ids[0][0],ids[-1][0]) if ids else []
        earlier=bool(turns and c.execute("select 1 from turns where topic=? and id<? limit 1",
                                         (tid,turns[0]["id"])).fetchone())
    later=bool(turns and c.execute("select 1 from turns where topic=? and id>? and id<? limit 1",
                                   (tid,turns[-1]["id"],before)).fetchone())
    return dict(turns=turns,has_earlier=earlier,has_later=later,historical=True)

def topic_catalog(c,read_marks):
    topics = [dict(r) for r in c.execute("""select id,title,root,access,epoch,archived,pinned from topics
                                           order by archived,touched desc,id desc""")]
    origins={row["topic"]:dict(source_topic=row["source_topic"],source_turn=row["source_turn"],
                               turn=row["turn"],branched=row["branched"],revised=row["revised"]) for row in c.execute(
        "select topic,source_topic,source_turn,turn,branched,revised from topic_quotes")}
    if read_marks:
        latest=dict(c.execute("""select topics.id,(select turns.id from turns where turns.topic=topics.id
            and turns.id>topics.read_through and turns.status!='running' order by turns.id desc limit 1)
            from topics"""))
        for item in topics:
            if latest[item["id"]] is not None:
                item["unread_turn"]=latest[item["id"]]
    activity=dict(c.execute("select topic,"+activity_rank("turns.events")+" from turns where status='running'"))
    for item in topics:
        if item["id"] in origins:
            item["origin"]=origins[item["id"]]
        if item["id"] in activity:
            item["activity"]=("running","input","approval")[activity[item["id"]]]
    return topics

def last_model_usage(c,tid):
    row=c.execute("select id,source_root,usage from turns where topic=? and usage is not null order by id desc limit 1",(tid,)).fetchone()
    return (row["id"],row["source_root"],json.loads(row["usage"])) if row else (None,None,None)

def model_usage_summary(c,tid):
    fields=("calls","reported","input_tokens","output_tokens","reasoning_reported","reasoning_tokens")
    models={}
    for row in c.execute("select usage from turns where topic=? and usage is not null order by id desc",(tid,)):
        usage=json.loads(row["usage"])
        name=usage.get("model") or "未知模型"
        if name not in models:
            models[name]=dict.fromkeys(fields,0)
            models[name].update(model=name,turns=0)
        group=models[name]
        group["turns"]+=1
        for key in fields:
            group[key]+=usage.get(key,0)
    totals={key:sum(item[key] for item in models.values()) for key in (*fields,"turns")}
    return dict(totals,models=list(models.values()))

def queue_stamp(c,tid):
    rows=c.execute("""select revision,after_turn,held,reason,pause_version
                      from followups where topic=? order by position,id""",(tid,))
    items=[tuple(row) for row in rows]
    return hashlib.sha256(json.dumps([tid,items]).encode()).hexdigest() if items else None

def add_queue(c,tid,result,known_queue):
    stamp=queue_stamp(c,tid)
    if not stamp:
        result["followup"]=None
        return
    result["queue_stamp"]=stamp
    if known_queue==stamp:
        return
    pending=[dict(row) for row in c.execute("""select after_turn,text,held,revision,reason from followups
                                               where topic=? order by position,id""",(tid,))]
    for item in pending:
        if item["held"]==QUEUE_PAUSED:
            item["paused"]=True
    result["followup"]=pending[0]
    if len(pending)>1:
        result["remaining_followups"]=pending[1:]

def state(tid=None, from_turn=None, *, recover_selection=False, recent=False, include=None,
          read_marks=False, known_catalog=None, known_queue=None, known_tail=None, defer_diffs=False, usage_meter=False):
    with db() as c:
        c.execute("begin")
        stamp = c.execute("select stamp from topic_catalog where id=1").fetchone()[0] + (".read" if read_marks else ".all")
        if tid is None or (recover_selection and not c.execute("select 1 from topics where id=?",(tid,)).fetchone()):
            saved = c.execute("""select t.id from topics t join settings s on t.id=s.value
                                 where s.name='active_topic'""").fetchone()
            tid = saved["id"] if saved else c.execute("select id from topics order by archived,touched desc,id desc limit 1").fetchone()[0]
        current=topic(c,tid)
        anchor = None
        if type(from_turn) is int and c.execute("select 1 from turns where topic=? and id=?", (tid,from_turn)).fetchone():
            anchor = from_turn
        def tail_stamp(turn):
            return f"{tid}.{turn}.{current['epoch']}.{int(defer_diffs)}.{current['body_stamp']}"
        reuse=bool(anchor is not None and current["body_stamp"] and known_tail==tail_stamp(anchor) and
                   not c.execute("select 1 from turns where topic=? and id>? limit 1",(tid,anchor)).fetchone())
        earlier = False
        if recent and anchor is None:
            turns,earlier = history_window(c,tid,LAST_TURN,include)
        else:
            turns = turn_range(c,tid,anchor or 0,LAST_TURN,omit_body=reuse)
        import memory
        section = c.execute("select value from settings where name='settings_section'").fetchone()
        names = dict(c.execute("select root,title from workspace_names"))
        result = dict(workspace_names=names,settings_section=section[0] if section else "config",channels_active=bool(c.execute("select 1 from channel_accounts where kind='weixin' and enabled=1").fetchone()),active=tid,turns=turns,settings=settings(c),prefs=memory.preferences(c,memory.scope(c,tid)[0]))
        result["catalog_stamp"]=stamp
        result["model_editor_revision"]=model_editor_revision(c)
        result["has_attachments"]=bool(c.execute("""select 1 from turns t join attachments a on a.turn=t.id
            where t.topic=? order by t.id desc limit 1""",(tid,)).fetchone())
        if turns:
            result["tail_stamp"]=tail_stamp(turns[-1]["id"])
        if known_catalog!=stamp:
            result["topics"]=topic_catalog(c,read_marks)
        result["reading_sizes"]=reading_sizes(c)
        view=dict(c.execute("select name,value from settings where name in ('reading_width','reading_theme','send_shortcut')"))
        result["reading_width"]="wide" if view.get("reading_width")=="wide" else "standard"
        theme=view.get("reading_theme")
        result["reading_theme"]=theme if theme in ("light","system") else "dark"
        result["send_shortcut"]="ctrl_enter" if view.get("send_shortcut")=="ctrl_enter" else "enter"
        selected=c.execute("select profile from topic_models where topic=?",(tid,)).fetchone()
        base=base_settings(c,tid) if selected else result["settings"]
        choice=topic_effort(c,tid,base)
        effective=with_effort(base,choice)
        result["connection"]=dict(config=effective,stamp=model_stamp(effective),profile=selected[0] if selected else None,
                                  effort_choice=choice)
        if usage_meter:
            from provider import DEFAULT_CHAT_BUDGET
            turn,root,usage=last_model_usage(c,tid)
            if (usage and root==current["root"] and usage.get("stamp")==result["connection"]["stamp"]
                    and usage.get("budget")==effective.get("chat_budget",DEFAULT_CHAT_BUDGET)):
                result["context_usage"]=dict(turn=turn,used=usage["last_bytes"],budget=usage["budget"])
        if anchor is not None:
            result["from_turn"] = anchor
        elif recent:
            result["has_earlier"] = earlier
        add_queue(c,tid,result,known_queue)
        quote=c.execute("select turn,source_topic,source_turn,source_title,branched,revised from topic_quotes where topic=?",(tid,)).fetchone()
        if quote:
            result["quote"]=dict(quote)
        return defer_large_diffs(result,current["root"]) if defer_diffs else result


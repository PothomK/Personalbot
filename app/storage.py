import json
import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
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
        UPDATE turns SET status='error', detail='上次请求已中断，可以重试。' WHERE status='running';
        """)
        if "exchange" not in {r[1] for r in c.execute("pragma table_info(turns)")}:
            c.execute("alter table turns add column exchange text default '[]'")
        if not c.execute("select 1 from topics").fetchone():
            new_topic(c)

def new_topic(c, root=None):
    return c.execute("insert into topics(root,title,touched) values(?,?,?)",
                     (root,"新话题",time.time_ns())).lastrowid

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
        topics = [dict(r) for r in c.execute("select id,title,root from topics order by touched desc,id desc")]
        tid = tid or topics[0]["id"]
        topic(c,tid)
        turns = []
        for row in c.execute("select * from turns where topic=? order by id",(tid,)):
            v = dict(row)
            v.pop("exchange",None)
            for k in ("events","evidence"):
                v[k] = json.loads(v[k])
            turns.append(v)
        return dict(topics=topics,active=tid,turns=turns,settings=settings(c),prefs=prefs(c))


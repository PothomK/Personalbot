"""Independent backend checks in a disposable LOCALAPPDATA."""
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))

def verify(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"data")
    from server import dispatch, initialize
    from project import Notice, listing, lines, search
    import agent
    from storage import db, topic, state
    initialize()
    one, two = tmp/"项目甲",tmp/"项目乙"
    one.mkdir();two.mkdir()
    (two/"outside.txt").write_text("sensitive-outside")
    (one/"source.txt").write_text("needle\n"+"x"*120+"\n",encoding="utf8")
    subprocess.run(["cmd","/c","mklink","/J",str(one/"junction"),str(two)],check=True,stdout=subprocess.DEVNULL)
    def blocked(fn):
        try:fn()
        except (OSError,Notice):return
        raise AssertionError("boundary did not reject")
    tid=state()["active"]
    blocked(lambda:dispatch("preview",dict(topic=tid,path="source.txt",line=1)))
    def finish(t):
        for _ in range(200):
            r=state(t)["turns"][-1]
            if r["status"]!="running":return r
            time.sleep(.02)
        raise AssertionError("agent timeout")
    dispatch("chat",dict(topic=tid,text="请记住：回答用中文"))
    assert finish(tid)["answer"]=="已保存全局偏好：回答用中文"
    assert dispatch("attach",dict(topic=tid,root=str(one)))==tid
    assert state(tid)["turns"][0]["question"].startswith("请记住")
    other=dispatch("attach",dict(topic=tid,root=str(two)))
    assert other!=tid and state(tid)["topics"][0]["id"]==other
    another=dispatch("new",dict(root=str(one)))
    assert not state(another)["turns"]
    assert state(other)["prefs"][0]["text"]=="回答用中文"
    pref=state()["prefs"][0]["id"]
    dispatch("preference",dict(id=pref,text="简短"))
    assert "简短" in agent.history(other,100,[],[])[0]["content"]
    dispatch("preference",dict(id=pref,delete=True))
    assert not state()["prefs"]
    dispatch("select",dict(topic=tid))
    assert state()["active"]==tid
    r=str(one.resolve())
    assert listing(r)["entries"]==["source.txt"]
    assert search(r,"needle")["matches"][0]["line"]==1
    assert not search(r,"sensitive-outside")["matches"]
    for path in ("../项目乙/outside.txt","junction/outside.txt",str(two/"outside.txt")):
        blocked(lambda:lines(r,path))
        blocked(lambda:dispatch("preview",dict(topic=tid,path=path,line=1)))
    blocked(lambda:search(r,"outside","junction"))
    blocked(lambda:listing(r,"junction"))
    (one/"large.txt").write_text(("x"*400+"\n")*60)
    blocked(lambda:lines(r,"large.txt"))
    assert len(lines(r,"large.txt",2,1)["lines"])==1
    with db() as c:
        for i in range(20):
            c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",(tid,str(i),"答"*800))
        assert not topic(c,tid)["summary"]
    tail=[{"role":"user","content":"new input"}]
    msg=agent.history(tid,9999,[],tail)
    assert msg[-1]==tail[0] and agent.size([[],msg])<=agent.BUDGET
    assert len(state(tid)["turns"])==21
    with db() as c:assert topic(c,tid)["summary"]
    dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    dispatch("chat",dict(topic=another,text="retry me"))
    assert finish(another)["status"]=="error"
    agent.completion=lambda *args:{"role":"assistant","content":"重试成功"}
    dispatch("chat",dict(topic=another,retry=True))
    assert finish(another)["answer"]=="重试成功" and len(state(another)["turns"])==1
    initialize()
    assert state(tid)["turns"][0]["answer"]=="已保存全局偏好：回答用中文"
    with db() as c:
        c.execute("insert into turns(topic,question,status) values(?,?,'running')",(tid,"pending"))
    blocked(lambda:dispatch("delete_topic",dict(topic=tid)))
    assert len(state(tid)["turns"])==22
    with db() as c:
        c.execute("update turns set status='done' where topic=?",(tid,))
    assert dispatch("delete_topic",dict(topic=tid))==another
    initialize()
    with db() as c:
        assert not c.execute("select 1 from turns where topic=?",(tid,)).fetchone()
        assert not c.execute("select 1 from topics where id=?",(tid,)).fetchone()
    blocked(lambda:dispatch("delete_topic",dict(topic=tid)))
    assert state(another)["turns"][0]["answer"]=="重试成功"
    print("PASS ordinary/attached permissions, junction and traversal, literal search, oversized read, topics, preferences, compression, retry and reopen")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d:verify(Path(d))


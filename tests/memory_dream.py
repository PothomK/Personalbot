import json
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))

def exercise(tmp):
    os.environ["LOCALAPPDATA"] = tmp
    import memory
    from storage import initialize,db,new_topic,move_topic
    from project import Notice
    initialize()
    def api(action,tid,**args):
        return memory.dispatch("memory_"+action,dict(topic=tid,**args))
    def blocked(fn):
        try:
            fn()
        except Notice:
            return
        raise AssertionError("out-of-scope or stale write accepted")
    ids = {}
    with db() as c:
        c.execute("insert into settings values('model','{}')")
        c.execute("update settings set value=? where name='model'",(json.dumps(dict(model="fixture")),))
        for sender in ("A","B"):
            for root in ("X","Y"):
                tid = new_topic(c,root)
                ids[sender,root] = tid
                c.execute("insert into channel_topics values(1,?,0,?,?)",(sender,root,tid))
                c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",(tid,sender+root,"OK"))
    for (sender,root),tid in ids.items():
        fact = sender+root
        with patch.object(memory.provider,"completion",return_value={"content":fact}):
            assert memory.compact(tid,100)==1
        def model(cfg,msg,tools):
            data=json.loads(msg[-1]["content"])
            assert data["summaries"][0]["summary"]==fact
            assert [s[1] for r in data["summaries"] for s in r["statements"]]==[fact]
            return {"content":json.dumps({"MEMORY.md":fact,"wiki/decision.md":fact})}
        with patch.object(memory.provider,"completion",model):
            api("dream",tid)
        assert api("read",tid,name="wiki/decision.md")["body"]==fact
        assert not api("read",tid,name="USER.md")["body"]
    tid=ids["A","X"]
    vid=api("list",tid)["versions"][0]["id"]
    assert "wiki/decision.md" in memory.command(tid,f"/dream-log {vid}")
    assert f"#{vid}" in memory.command(tid,"/dream-restore")
    assert "确认恢复" in memory.command(tid,f"/dream-restore {vid}")
    assert memory.command(tid,"/dream-prompt init")==memory.DREAM
    assert api("read",tid,name="dream-prompt.md")["body"]==memory.DREAM
    preview=api("preview",tid,id=vid)
    for other in set(ids.values())-{tid}:
        blocked(lambda:api("preview",other,id=vid))
        blocked(lambda:api("restore",other,id=vid,token=preview["token"]))
    api("save",tid,name="MEMORY.md",rev=1,body="corrected")
    blocked(lambda:api("restore",tid,id=vid,token=preview["token"]))
    preview=api("preview",tid,id=vid)
    assert "corrected" in preview["pages"]["MEMORY.md"]["later"]
    api("restore",tid,id=vid,token=preview["token"])
    assert all(not api("read",tid,name=n)["body"] for n in ("MEMORY.md","wiki/decision.md"))
    undo=api("list",tid)["versions"][0]["id"]
    api("restore",tid,id=undo,token=api("preview",tid,id=undo)["token"])
    assert api("read",tid,name="MEMORY.md")["body"]=="corrected"
    with db() as c:
        c.execute("delete from memory_cursor")
    with patch.object(memory.provider,"completion",side_effect=AssertionError("replayed corrected source")):
        api("dream",tid)
        assert "没有新增" in api("dream",tid)
    with db() as c:
        c.execute("insert into turns(topic,question,answer,status) values(?,'new candidate','OK','done')",(tid,))
    with patch.object(memory.provider,"completion",return_value={"content":"summary"}):
        memory.compact(tid,100)
    def edit_during_dream(*_):
        api("save",tid,name="MEMORY.md",rev=api("read",tid,name="MEMORY.md")["rev"],body="human edit")
        return {"content":'{"MEMORY.md":"stale model reply"}'}
    with patch.object(memory.provider,"completion",edit_during_dream):
        blocked(lambda:api("dream",tid))
    assert api("read",tid,name="MEMORY.md")["body"]=="human edit"
    api("dream",tid)
    assert "没有新增" in api("dream",tid)
    with db() as c:
        move_topic(c,tid,"Y")
        assert c.execute("select area from memory_segments where topic=?",(tid,)).fetchone()[0]=="X"
    blocked(lambda:api("preview",tid,id=vid))
    assert api("read",tid,name="MEMORY.md")["body"]=="AY"
    with db() as c:
        c.execute("insert into turns(topic,question,answer,status) values(?,'no new facts','OK','done')",(tid,))
    with patch.object(memory.provider,"completion",return_value={"content":"summary"}):
        memory.compact(tid,100)
    with patch.object(memory.provider,"completion",return_value={"content":"{}"}) as model:
        assert "无变更" in api("dream",tid)
        assert "没有新增" in api("dream",tid) and model.call_count==1
    print("PASS four peer/project scopes, scoped Dream, diffs, stale preview, restore/undo, replay and move")
if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(tmp)

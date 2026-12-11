import os
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory() as tmp:
    os.environ["LOCALAPPDATA"] = tmp
    with ZipFile(ROOT/"dist/Personalbot-weixin-Windows-x64.zip") as archive:
        archive.extractall(tmp)
    program = r"""
from storage import initialize,db
initialize()
with db() as c:
    c.execute("insert into prefs(text) values('简短')")
    c.execute("insert into turns(topic,question,answer,evidence,status) values(1,'问题','回答','[\"a#L1\"]','done')")
    c.execute("update topics set summary='旧摘录',through_id=1")
    c.execute("insert into attachments(turn,name,kind,mime,data,body) values(1,'a.txt','text','text/plain',X'4142','AB')")
"""
    subprocess.run([str(Path(tmp)/"Personalbot/runtime/python.exe"),"-c",program],check=True)
    sys.path.insert(0,str(ROOT/"app"))
    import memory
    from storage import initialize,db,new_topic,state
    from server import dispatch
    for _ in range(2):
        initialize()
        assert all("unread_turn" not in t for t in state(1,read_marks=True)["topics"])
        with db() as c:
            assert tuple(c.execute("select summary,through_id from topics where id=1").fetchone())==("旧摘录",1)
            assert tuple(c.execute("select name,data,body from attachments").fetchone())==("a.txt",b"AB","AB")
        assert state(1)["prefs"]==[dict(id=1,text="简短")]
        assert state(1)["turns"][0]["evidence"]==["a#L1"]
    with db() as c:
        c.execute("insert into channel_accounts(id,kind,account) values(1,'weixin','fixture')")
        peers = []
        for sender in ("甲","乙"):
            tid = new_topic(c)
            c.execute("insert into channel_peers values(1,?,'',1)",(sender,))
            c.execute("insert into channel_topics values(1,?,0,'',?)",(sender,tid))
            peers.append(tid)
    assert all(not state(t)["prefs"] for t in peers)
    dispatch("channel_self",dict(instance=1,sender="甲"))
    assert state(peers[0])["prefs"]==state(1)["prefs"] and not state(peers[1])["prefs"]
    dispatch("preference",dict(topic=1,id=1,text="详细"))
    assert state(peers[0])["prefs"][0]["text"]=="详细"
    with db() as c:
        fresh = new_topic(c)
        c.execute("insert into channel_topics values(1,'甲',0,'next',?)",(fresh,))
    import agent
    assert "详细" in agent.history(fresh,100,[],[])[0]["content"]
    assert "详细" not in agent.history(peers[1],100,[],[])[0]["content"]
    dispatch("preference",dict(topic=1,id=1,delete=True))
    assert not state(1)["prefs"]
    print("PASS packaged legacy upgrade twice, reference, attachment, preference edit/delete, paired identity")

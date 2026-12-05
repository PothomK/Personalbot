"""Exercise three text routes with real SQLite/Agent and deterministic transport/model doubles."""
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def exercise(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp)
    import agent
    import channels as ch
    import channel_protocols as p
    import server
    from storage import db,state,initialize

    initialize()
    local = state()["active"]
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with db() as c:
        c.executemany("insert into channel_accounts(id,kind,account,enabled) values(?,?,?,1)",
                      [(1,"feishu","app"),(2,"weixin","bot")])
        accounts = [dict(row) for row in c.execute("select * from channel_accounts")]
    stop = threading.Event()
    sent,calls,tool_runs = [],[],[]
    vault = {}
    fail = True

    def send(account,secret,row,text,ctx,label):
        nonlocal fail
        if account["kind"]=="weixin":
            assert ctx=="TOKEN-"+row["mid"]
        if row["mid"]=="f1" and fail:
            fail=False
            raise OSError("test delivery failure")
        sent.append((row["mid"],label,text))

    def model(cfg,messages,tools):
        q = next(m["content"] for m in reversed(messages) if m["role"]=="user")
        if messages[-1]["role"]=="user":
            calls.append(q)
            if q=="!external":
                return {"role":"assistant","tool_calls":[{"id":"call","type":"function",
                        "function":{"name":"read_file","arguments":'{"path":"sample.txt"}'}}]}
            if q=="delete":
                args = {"operations":[{"op":"delete","path":"sample.txt"}]}
                return {"role":"assistant","tool_calls":[{"id":"del","type":"function",
                        "function":{"name":"edit_files","arguments":json.dumps(args)}}]}
        if q=="continue":
            assert any(m["content"]=="!external" for m in messages)
        return {"role":"assistant","content":"answer "+q}

    def read(*args,**kw):
        tool_runs.append("read")
        return original(*args,**kw)

    def f(mid,text,group=False,mention="bot",sender="u"):
        return p.feishu_message({"header":{"event_type":"im.message.receive_v1"},"event":{
            "sender":{"sender_type":"user","sender_id":{"open_id":sender}},
            "message":{"message_id":mid,"message_type":"text","chat_id":"room" if group else "dm",
            "chat_type":"group" if group else "p2p","thread_id":"thread" if group else "",
            "mentions":[{"key":"@m","id":{"open_id":mention}}] if group else [],
            "content":json.dumps({"text":("@m " if group else "")+text})}}},"bot")

    def w(mid,text):
        return p.weixin_message(dict(message_id=mid,message_type=1,from_user_id="u",context_token="TOKEN-"+mid,
                                item_list=[dict(type=1,text_item={"text":text})]))

    def until(check):
        deadline=time.monotonic()+12
        while time.monotonic()<deadline:
            for a in accounts:
                ch.tick(a,"secret",stop)
            if check():
                return
            time.sleep(.02)
        raise AssertionError((sent,calls))

    original = agent.RUNNERS["read_file"]
    with patch.object(p,"send",send), patch.object(agent,"completion",model), patch.dict(agent.RUNNERS,read_file=read), \
         patch.object(ch.provider,"put_key",vault.__setitem__), patch.object(ch.provider,"key",vault.__getitem__), \
         patch.object(ch.provider.vault,"CredDeleteW",return_value=True):
        assert not f("ignored","q",True,"other")
        ch.receive(1,f("unauthorized","q",True))
        ch.receive(1,f("pair","hello"))
        ch.receive(2,w("pair","hello"))
        until(lambda:len(sent)==2)
        assert not calls and not state()["turns"]
        for peer in ch.dispatch("channel_state",{})["peers"]:
            assert peer["code"] in " ".join(text for _,_,text in sent)
            ch.dispatch("channel_approve",peer)

        for item in [f("f1","!external"),f("f1","!external"),f("f2","second")]:
            ch.receive(1,item)
        for i in (1,2):
            ch.receive(1,f("g"+str(i),"group"+str(i),True))
            ch.receive(2,w("w"+str(i),"wechat"+str(i)))
        with db() as c:
            bindings = list(c.execute("select topic from channel_topics"))
            tid = c.execute("select topic from channel_requests where mid='f1'").fetchone()[0]
        assert len(set(r[0] for r in bindings))==3 and state()["active"]==local
        assert all(not t["root"] for t in state()["topics"])
        (tmp/"sample.txt").write_text("hello")
        server.dispatch("attach",dict(topic=tid,root=str(tmp)))
        server.dispatch("access",dict(topic=tid,access="write"))
        until(lambda:not fail)
        with db() as c:
            c.execute("update channel_requests set next_try=? where mid='f1'",(time.time()+600,))
        until(lambda:all(any(item[0]==mid for item in sent) for mid in ("g2","w2")))
        initialize()  # crash after completed turn, before successful delivery
        with db() as c:
            c.execute("update channel_requests set next_try=0 where mid='f1'")
        ch.receive(1,f("f1","!external"))
        until(lambda:len(sent)==8)
        assert tool_runs==["read"] and calls.count("!external")==1
        for prefix in ("f","g","w"):
            assert [mid for mid,_,_ in sent if mid.startswith(prefix)]==[prefix+"1",prefix+"2"]
        assert {mid:text for mid,_,text in sent if mid!="pair"}=={
            "f1":"answer !external","f2":"answer second","g1":"answer group1","g2":"answer group2",
            "w1":"answer wechat1","w2":"answer wechat2"}
        assert [t["question"] for t in state(tid)["turns"]]==["!external","second"]

        server.dispatch("chat",dict(topic=tid,text="continue"))
        until(lambda:state(tid)["turns"][-1]["status"]=="done")
        assert len(sent)==8 and state(tid)["turns"][-1]["answer"]=="answer continue"
        ch.receive(1,f("approval","delete"))
        until(lambda:any(label.startswith("approval") for _,label,_ in sent))
        turn = state(tid)["turns"][-1]
        card = turn["events"][-1]["card"]
        assert (tmp/"sample.txt").exists() and card["id"] not in str(sent)
        server.dispatch("approval",dict(topic=tid,id=card["id"],allow=False))
        until(lambda:sent[-1][0]=="approval" and sent[-1][1].startswith("answer"))
        assert (tmp/"sample.txt").exists()
        ch.receive(1,f("interrupted","must never run again"))
        with db() as c:
            turn_id = c.execute("""insert into turns(topic,question,origin,status,events)
                                values(?,'must never run again','channel','running',?)""",
                                (tid,json.dumps([{"tool":"edit_files","status":"running"}]))).lastrowid
            c.execute("update channel_requests set turn=? where mid='interrupted'",(turn_id,))
        initialize()
        ch.receive(1,f("interrupted","must never run again"))
        until(lambda:sent[-1][0]=="interrupted")
        assert "must never run again" not in calls and state(tid)["turns"][-1]["status"]=="error"
        assert all(b"TOKEN-" not in file.read_bytes() for file in ch.DATA.glob("personalbot.db*"))
    print("PASS private/group/WeChat pairing, ordered turns, persisted dedup after send failure and restart, tool once, browser continuation, literal bang, local-only approval")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        exercise(Path(folder))


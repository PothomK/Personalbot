"""Transport-level tests using recorded protocol shapes and in-memory peers."""
import json
import os
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def exercise(folder):
    os.environ["LOCALAPPDATA"]=folder
    import channel_protocols as p
    import channels
    from storage import initialize,db
    from lark_oapi.ws.pb.pbbp2_pb2 import Frame
    from websockets.sync import client

    stop = threading.Event()
    event = {"header":{"event_type":"im.message.receive_v1"},"event":{
        "sender":{"sender_type":"user","sender_id":{"open_id":"u"}},"message":{
        "message_type":"text","message_id":"m","chat_id":"c","chat_type":"group",
        "mentions":[{"key":"@_user_1","id":{"open_id":"robot"}}],"thread_id":"thread",
        "content":json.dumps({"text":"@_user_1 Hello"})}}}
    payload = json.dumps(event).encode()
    frames = []
    for i,chunk in enumerate([payload[:50],payload[50:]]):
        f=Frame(SeqID=4,LogID=2,service=10,method=1,payload=chunk)
        for k,v in dict(type="event",sum="2",seq=str(i),message_id="e").items():
            f.headers.add(key=k,value=v)
        frames.append(f.SerializeToString())

    class Peer:
        def __enter__(self): return self
        def __exit__(self,*exc): pass
        def recv(self,timeout): return frames.pop(0)
        def send(self,data):
            f = Frame.FromString(data)
            if f.method == 1:
                assert json.loads(f.payload)["code"]==200 and len(messages)==1 and not frames
                stop.set()

    messages=[]
    replies = [{"tenant_access_token":"test"},{"data":{"bot":{"open_id":"robot"}}},
               {"data":{"URL":"wss://example.invalid/ws?service_id=10"}}]
    with patch.object(client,"connect",return_value=Peer()),patch.object(p,"http",side_effect=replies):
        p.feishu_listen("id","test",stop,messages.append,lambda:None)
    assert messages[0]["thread"]=="thread" and messages[0]["text"]=="Hello"
    with patch.object(p,"http",side_effect=[{"tenant_access_token":"test"},{}]) as calls:
        p.send({"kind":"feishu","account":"id"},"secret",dict(id=1,**messages[0]),"answer","","answer0")
        url,body,_ = calls.call_args.args
        assert url.endswith("/messages/m/reply") and body["reply_in_thread"]

    initialize()
    with db() as c:
        c.execute("insert into channel_accounts(id,kind,account,enabled) values(1,'weixin','i',1)")
        account = dict(c.execute("select * from channel_accounts").fetchone())
    stop.clear()
    seen=[]
    msg = dict(from_user_id="u",message_type=1,message_id="wx1",context_token="token",
               item_list=[{"type":1,"text_item":{"text":"pair"}}])
    def poll(base,path,body,secret,timeout):
        seen.append(body["get_updates_buf"])
        if len(seen)==1: raise OSError("disconnect")
        if len(seen)==3: stop.set()
        return {"msgs":[msg,msg],"get_updates_buf":"saved-cursor"}
    with patch.object(p,"wx",side_effect=poll),patch.object(channels.provider,"put_key") as vault:
        channels.listen(account,"test",stop)
        assert seen==["","","saved-cursor"] and vault.call_count==1
    with db() as c:
        assert c.execute("select count(*) from channel_requests").fetchone()[0]==1
        assert c.execute("select cursor from channel_accounts").fetchone()[0]=="saved-cursor"
    with patch.object(p,"http",return_value={} ) as post:
        p.send(account|{"base":p.WEIXIN},"secret",dict(id=2,mid="wx1",sender="u"),"text","token","answer0")
        _,body,headers=post.call_args.args[:3]
        assert body["msg"]["context_token"]=="token" and body["msg"]["to_user_id"]=="u"
        assert headers["Authorization"]=="Bearer secret"
    print("PASS Feishu fragmented event, durable-before-ack callback and threaded reply; iLink reconnect, repeated event, cursor and context routing")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        exercise(folder)


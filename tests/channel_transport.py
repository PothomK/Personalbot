"""Transport-level tests using recorded protocol shapes and in-memory peers."""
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
    stop = threading.Event()
    initialize()
    with db() as c:
        c.execute("insert into channel_accounts(id,kind,account,enabled) values(1,'weixin','i',1)")
        account = dict(c.execute("select * from channel_accounts").fetchone())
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
    print("PASS iLink reconnect, repeated event, cursor and context routing")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        exercise(folder)


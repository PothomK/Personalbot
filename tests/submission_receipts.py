import json
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import threading
import uuid
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    tid=server.dispatch("state",{})["active"]
    release=threading.Event()
    def model(cfg,messages,tools):
        if "等待测试" in str(messages[-1]["content"]):
            assert release.wait(15)
        return dict(role="assistant",content="已收到")
    with patch.object(agent,"completion",model),open_ui(tmp,server,None) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def send(text):
            js("$('question').value="+json.dumps(text)+"; $('question').dispatchEvent(new Event('input')); $('composer').requestSubmit()")
        def drop_ack(action,block_lookup):
            js("""window.actualFetch??=window.fetch; window.fetch=async(url,opts)=>{
              if(url==='/api/submission_received' && """+json.dumps(block_lookup)+""") throw TypeError('offline');
              const response=await actualFetch(url,opts);
              if(url==='/api/"""+action+"""' && response.ok) throw TypeError('lost response');
              return response;
            }""")
        def turns():
            with server.db() as c:
                return c.execute("select count(*) from turns where topic=?",(tid,)).fetchone()[0]
        drop_ack("chat",True)
        send("检查第一条")
        wait(lambda:js("$('notice').textContent.includes('尚未确认') && !$('question').readOnly"))
        assert turns()==1
        tab.call("Page.reload")
        wait(lambda:js("typeof state!=='undefined' && state?.turns.at(-1)?.status==='done' && $('question').value==='检查第一条'"))
        js("$('composer').requestSubmit()")
        wait(lambda:js("$('question').value==='' && !$('question').readOnly"))
        assert turns()==1
        send("检查第一条")
        wait(lambda:js("state.turns.length===2 && state.turns.at(-1).status==='done'"))
        assert turns()==2
        drop_ack("chat",False)
        js("""const data=new DataTransfer();data.items.add(new File(['sample'],'sample.txt'));
          $('question').dispatchEvent(new ClipboardEvent('paste',{clipboardData:data}))""")
        send("阅读附件")
        wait(lambda:js("state.turns.length===3 && state.turns.at(-1).status==='done'"))
        assert js("state.turns.at(-1).attachments.length===1 && !$('pendingFiles').children.length")
        js("window.fetch=actualFetch")
        send("等待测试")
        wait(lambda:js("!!state.turns.at(-1).model_wait && !$('question').readOnly"))
        try:
            drop_ack("queue_followup",True)
            send("排队一次")
            wait(lambda:js("!$('question').readOnly && $('question').value==='排队一次' && !!sessionStorage.getItem(submissionPrefix+active)"))
        finally:
            release.set()
        wait(lambda:turns()==5)
        tab.call("Page.reload")
        wait(lambda:js("typeof state!=='undefined' && state?.turns.length===5 && state.turns.at(-1).status==='done'"))
        js("$('composer').requestSubmit()")
        wait(lambda:js("$('question').value==='' && !$('question').readOnly"))
        assert turns()==5
        body=dict(topic=tid,epoch=0,submission_id=str(uuid.uuid4()),text="并发测试")
        with ThreadPoolExecutor(max_workers=2) as pool:
            assert list(pool.map(lambda _:server.dispatch("chat",body),range(2)))==[True,True]
        assert turns()==6
        assert server.dispatch("submission_received",body)
        assert not server.dispatch("submission_received",dict(body,topic=tid+1))
        try:
            server.dispatch("chat",dict(body,text="不同的消息"))
        except server.Notice:
            pass
        else:
            raise AssertionError("a different payload reused the receipt")
        invalid=dict(body,text="",submission_id=str(uuid.uuid4()))
        try:
            server.dispatch("chat",invalid)
        except server.Notice:
            pass
        assert not server.dispatch("submission_received",invalid)
    print("PASS lost acknowledgement, reload, intentional repeat, one attachment, consumed queue, concurrent duplicates and rollback")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

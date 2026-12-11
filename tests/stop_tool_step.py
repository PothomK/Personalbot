import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    root=tmp/"project"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    release=threading.Event()
    reading=threading.Event()
    calls=[]
    def edit(path):
        return tools_message("edit_files",operations=[dict(op="write",path=path,text="verified")])
    def model(cfg,messages,tools):
        prompt=messages[-1]["content"]
        calls.append(prompt)
        if prompt=="分两步":
            return edit("first.txt")
        if prompt=="读取期间取消":
            request=tools_message("read_file",path="first.txt")
            later=edit("late.txt")["tool_calls"][0]
            later["id"]="second"
            request["tool_calls"].append(later)
            return request
        assert messages[-1]["role"]=="tool"
        return edit("second.txt")
    read=agent.RUNNERS["read_file"]
    def slow(*args,**kwargs):
        reading.set()
        assert release.wait(15)
        return read(*args,**kwargs)
    with patch.object(agent,"completion",model),patch.dict(agent.RUNNERS,read_file=slow),open_ui(tmp,server,None) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def stop():
            js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='停止本轮').click()")
        js("$('question').value='分两步';$('composer').requestSubmit()")
        wait(lambda:js("document.querySelector('.approval-card')?.textContent.includes('first.txt')"))
        js("document.querySelector('.approval-card .approval-actions button').click()")
        wait(lambda:js("document.querySelector('.approval-card')?.textContent.includes('second.txt')"))
        before=js("state.turns.at(-1)")
        js("$('question').value='留在待发区';$('composer').requestSubmit()")
        wait(lambda:js("!!state.followup"))
        stop()
        wait(lambda:js("state.turns.at(-1)?.status==='stopped'"))
        assert js("state.followup.held && !document.querySelector('.approval-card') && state.turns[0].events[0].status==='done'")
        assert len(calls)==2 and (root/"first.txt").read_text()=="verified" and not (root/"second.txt").exists()
        try:
            server.dispatch("stop_turn",dict(topic=tid,turn=before["id"],attempt=before["attempt"]))
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted a stale stop")
        js("$('cancelQueued').click()")
        wait(lambda:js("!state.followup"))
        js("$('question').value='读取期间取消';$('composer').requestSubmit()")
        try:
            assert reading.wait(10)
            wait(lambda:js("[...$('chat').querySelectorAll('button')].some(b=>b.textContent==='停止本轮')"))
            stop()
            wait(lambda:js("!!state.turns.at(-1)?.stopping"))
            assert js("state.turns.at(-1).status==='running'")
        finally:
            release.set()
        wait(lambda:js("state.turns.at(-1)?.status==='stopped'"))
        assert not (root/"late.txt").exists() and len(calls)==3
        assert js("state.turns[1].events.length===1 && state.turns[1].events[0].status==='error'")
    print("PASS real approved write retained, pending second approval canceled, active read stopped before the next tool and queued input held")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

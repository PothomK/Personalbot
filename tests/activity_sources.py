import argparse
import json
import os
from pathlib import Path
import tempfile
import threading

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    repo=tmp/"project"
    repo.mkdir()
    source=repo/"说明.txt"
    source.write_text("heading\nmatch first\nread start\nread end\nmatch last",encoding="utf8")
    tid=server.dispatch("new",dict(root=str(repo)))
    release=threading.Event()
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="user":
            reply=tools_message("read_file",path="./说明.txt",start=3,count=2)
            search=tools_message("search_text",query="match")["tool_calls"][0]
            search["id"]="search"
            reply["tool_calls"].append(search)
            return reply
        assert len(json.loads(messages[-1]["content"])["matches"])==2
        assert release.wait(15)
        return dict(role="assistant",content="已经找到两处匹配。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        js("$('question').value='检查说明';$('composer').requestSubmit()")
        try:
            wait(lambda:js("state.turns[0]?.events.some(e=>e.locations?.length===2)"))
            js("document.querySelector('.agent-activity summary').click()")
            wait(lambda:js("document.querySelectorAll('.agent-activity .operation').length===2"))
            assert not js("!!document.querySelector('.activity-source')")
        finally:
            release.set()
        wait(lambda:js("document.querySelectorAll('.activity-source').length===3"))
        assert js("[...document.querySelectorAll('.activity-source')].map(b=>b.textContent)")==[
            "第 3–4 行","说明.txt:2","说明.txt:5"]
        assert not js("JSON.stringify(state.turns[0].events).includes('match first')")
        js("document.querySelector('.activity-source').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('sourcePath').textContent==='说明.txt · L3'"))
        assert js("$('source').querySelector('.line').textContent.includes('read start')")
        js("$('closeSource').click()")
        assert js("document.activeElement.matches('.activity-source')")
        tab.call("Page.reload")
        wait(lambda:js("!!document.querySelector('.agent-activity')"))
        js("document.querySelector('.agent-activity summary').click()")
        wait(lambda:js("!!document.querySelector('.activity-hits')"))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=760,deviceScaleFactor=1,mobile=True)
        source.write_text("inserted\n"+source.read_text(encoding="utf8"),encoding="utf8")
        js("document.querySelector('.activity-hits summary').click();document.querySelector('.activity-hits button:last-child').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('sourceComparison').textContent.includes('第 6 行')"))
        assert js("$('sourcePath').textContent==='说明.txt · L5' && $('source').querySelector('.line').textContent.includes('match last')")
        js("$('closeSource').click()")
        other=tmp/"other"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        js("refresh(active)")
        js("document.querySelector('.agent-activity').open=true")
        wait(lambda:js("document.querySelectorAll('.agent-activity .operation').length===2"))
        assert not js("!!document.querySelector('.activity-source')")
    print("PASS verified read and search positions, live refresh, mobile relocation, workspace isolation")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

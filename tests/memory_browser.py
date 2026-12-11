import json
import sqlite3
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from browser_flow import wait
from local_session import browser_url
from release_upgrade import release
from sidebar_selection import browser

class Model(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def do_POST(self):
        m=json.loads(self.rfile.read(int(self.headers["Content-Length"])))["messages"]
        assert "COMMAND_CANARY" not in str(m)
        if "JSON 对象" in m[0]["content"]:
            assert "蓝色" in m[-1]["content"]
            answer=json.dumps({"MEMORY.md":"决定用蓝色","wiki/颜色.md":"蓝色"})
        elif m[-1].get("content")=="读取 Wiki 颜色":
            assert "wiki/颜色.md" in m[0]["content"]
            msg=dict(role="assistant",content=None,tool_calls=[dict(id="wiki",type="function",function=dict(
                     name="read_memory_wiki",arguments=json.dumps({"name":"wiki/颜色.md"})))])
            answer=None
        elif m[-1]["role"]=="tool":
            assert "蓝色" in m[-1]["content"]
            answer="Wiki 正文为蓝色。"
        elif "事实摘要" in m[0]["content"]:
            answer="决定用蓝色" if "蓝色" in str(m) else "讨论进度"
        else:
            assert "用短句" in m[0]["content"]
            if "早期决定" in m[-1]["content"]:
                assert "蓝色" in str(m[:-1])
            answer="用短句。早期决定用蓝色。"
        if answer is not None:
            msg=dict(role="assistant",content=answer)
        body=json.dumps({"choices":[{"message":msg}]}).encode()
        self.send_response(200);self.end_headers();self.wfile.write(body)

def exercise(tmp,package,base):
    data=tmp/"data"
    with release(package,tmp/"app",data) as (api,url), browser(browser_url(url,data/"Personalbot"),tmp/"chrome") as tab:
        js=tab.js
        click=lambda k:js("$("+json.dumps(k)+").click()")
        def until(expr):
            try:
                wait(lambda:js(expr),40)
            except AssertionError:
                print(expr,js("document.body.innerText.slice(-1500)"),flush=True)
                raise
        def say(q):
            js("document.querySelector('#question').value="+json.dumps(q)+"; $('question').dispatchEvent(new Event('input')); $('composer').requestSubmit()")
            until("state.turns.at(-1)?.question==="+json.dumps(q)+" && state.turns.at(-1)?.status==='done'")
        js("$('provider').value='自定义';$('provider').onchange();$('base').value="+json.dumps(base)+";$('model').value='fixture';$('configForm').requestSubmit()")
        until("state.settings.model==='fixture'")
        click("settingsBack")
        say("请记住：用短句")
        old=js("active")
        click("new");until(f"active!=={old}")
        say("项目决定用蓝色")
        tid=js("active")
        with sqlite3.connect(data/"Personalbot/personalbot.db") as c:
            c.execute("insert into turns(topic,question,answer,status) values(?,'!cmd','COMMAND_CANARY','done')",(tid,))
            for i in range(14):
                c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",(tid,str(i),"讨论"*600))
        click("openSettingsMenu");click("preferencesOpen")
        until("$('memoryBody').value==='用短句'")
        js("$('memoryBody').value='还未保存的草稿'; $('memoryBody').dispatchEvent(new Event('input'))")
        js("$('memoryName').value='MEMORY.md'; $('memoryName').dispatchEvent(new Event('change'))")
        until("memoryPage?.name==='MEMORY.md'")
        click("settingsBack");click("openSettingsMenu")
        until("memoryPage?.name==='USER.md' && $('memoryBody').value==='还未保存的草稿'")
        assert not js("$('memoryDraftInfo').hidden")
        click("discardMemoryDraft")
        until("$('memoryBody').value==='用短句' && $('memoryDraftInfo').hidden")
        click("memoryCompact");until("$('memoryStatus').textContent.includes('已压缩')")
        js("$('summaryPanel').open=true")
        until("$('summaryList').textContent.includes('蓝色') && $('summaryList').textContent.includes('轮次')")
        click("settingsBack")
        say("早期决定是什么？")
        click("openSettingsMenu")
        click("memoryDream");until("$('memoryBody').value.includes('蓝色')")
        click("settingsBack")
        say("读取 Wiki 颜色")
        click("openSettingsMenu")
        until("$('memoryVersions').options.length>0")
        click("memoryPreview");until("$('memoryDiff').textContent.includes('wiki/颜色.md')")
        js("$('memoryName').value='MEMORY.md';$('memoryName').dispatchEvent(new Event('change'))")
        until("memoryPage?.name==='MEMORY.md' && $('memoryBody').value.includes('蓝色')")
        vid=js("$('memoryVersions').value")
        js("$('memoryBody').value='纠正为绿色'");click("memorySave")
        until("$('memoryStatus').textContent==='页面已保存。'")
        js("$('memoryVersions').value="+json.dumps(vid));click("memoryPreview")
        until("$('memoryDiff').textContent.includes('纠正为绿色')")
        click("memoryRestore")
        until("$('memoryStatus').textContent.includes('已恢复')")
        assert "wiki/颜色.md" not in js("[...$('memoryName').options].map(o=>o.value)")
        js("$('memoryName').value='MEMORY.md';$('memoryName').dispatchEvent(new Event('change'))")
        until("memoryPage?.name==='MEMORY.md' && $('memoryBody').value===''")
    print("PASS packaged Chrome preference, new topic, compaction, recall, Dream, diff, correction and restore")

if __name__=="__main__":
    model=ThreadingHTTPServer(("127.0.0.1",0),Model)
    threading.Thread(target=model.serve_forever,daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            exercise(Path(tmp),Path(sys.argv[1]).resolve(),f"http://127.0.0.1:{model.server_port}/v1")
    finally:
        model.shutdown()

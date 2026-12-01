"""Windows E2E: isolated app data, headless Chrome, actual HTTP tools, scripted model.
Run with Python and the websockets package. Optional argument: extracted Personalbot.exe.
"""
import ctypes
import hashlib
import secrets
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]

class Model(BaseHTTPRequestHandler):
    requests = []
    route = "/"+secrets.token_hex(10)+"/v1"
    secret = secrets.token_hex(20)
    def log_message(self,*args):
        pass
    def do_POST(self):
        assert self.path == self.route+"/chat/completions"
        assert self.headers["Authorization"]=="Bearer "+self.secret
        b=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.requests.append(b)
        m=b["messages"]
        names=[x["function"]["name"] for x in b.get("tools",[])]
        if m[-1]["role"]=="tool":
            result=m[-1]["content"]
            if "local_probe" in names:
                answer=result
            else:
                r=json.loads(result)
                assert "error" not in r, r
                answer="项目说明 [[README.md#L1]]" if r["path"]=="README.md" else "入口 [[main.py#L2]]"
                assert "sample" in str(r["lines"]),r
            msg={"role":"assistant","content":answer}
        else:
            followup=m[-1]["content"]=="入口在哪里"
            if followup:
                assert any(x["role"]=="assistant" and "README" in (x["content"] or "") for x in m)
            name="local_probe" if "local_probe" in names else "read_file"
            args={} if name=="local_probe" else {"path":"main.py" if followup else "README.md"}
            msg={"role":"assistant","content":None,"tool_calls":[{"id":"test_call","type":"function",
                 "function":{"name":name,"arguments":json.dumps(args)}}]}
        raw=json.dumps({"choices":[{"message":msg}]}).encode()
        self.send_response(200);self.end_headers();self.wfile.write(raw)

def wait(fn, seconds=15):
    end=time.monotonic()+seconds
    while time.monotonic()<end:
        try:
            v=fn()
            if v:return v
        except (OSError,ValueError,IndexError):
            pass
        time.sleep(.12)
    raise AssertionError("timed out: "+str(fn))

def exercise(tmp):
    project=tmp/"示例";project.mkdir()
    (project/"README.md").write_text("sample project",encoding="utf8")
    (project/"main.py").write_text("# sample\nprint('sample')",encoding="utf8")
    model=ThreadingHTTPServer(("127.0.0.1",0),Model)
    threading.Thread(target=model.serve_forever,daemon=True).start()
    env=dict(os.environ,LOCALAPPDATA=str(tmp/"data"))
    cmd=[sys.argv[1]] if len(sys.argv)>1 else [sys.executable,str(ROOT/"app/server.py")]
    release=len(sys.argv)>1 and Path(sys.argv[1]).suffix==".zip"
    if release:
        with ZipFile(sys.argv[1]) as z:
            for folder in ("first","upgraded"):
                z.extractall(tmp/folder)
        cmd=[str(tmp/"first/Personalbot/Personalbot.exe")]
        env.update(PATH=os.environ["SystemRoot"]+"/System32",PYTHONHOME="invalid",PYTHONPATH="invalid")
    base=f"http://127.0.0.1:{model.server_port}"+Model.route
    app=subprocess.Popen(cmd+["--no-browser"],env=env,cwd=tmp)
    chrome=None
    try:
        address=tmp/"data/Personalbot/instance.txt"
        url=wait(lambda:address.read_text())
        profile=tmp/"chrome"
        chrome=subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "--headless=new","--disable-gpu","--disable-extensions","--no-first-run",
            "--disable-background-networking","--remote-debugging-port=0",
            "--user-data-dir="+str(profile),url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
        target=wait(lambda:next((v for v in json.load(urllib.request.urlopen("http://127.0.0.1:"+port+"/json/list")) if v["url"]==url+"/"),None))
        with connect(target["webSocketDebuggerUrl"],proxy=None) as ws:
            seq=0
            def js(expr):
                nonlocal seq
                seq+=1
                ws.send(json.dumps(dict(id=seq,method="Runtime.evaluate",params=dict(expression=expr,returnByValue=True))))
                while True:
                    r=json.loads(ws.recv(timeout=10))
                    if r.get("id")==seq:break
                if "exceptionDetails" in r["result"]:raise AssertionError(r["result"]["exceptionDetails"])
                return r["result"]["result"].get("value")
            wait(lambda:js("document.querySelector('#config')?.open"))
            js("$('provider').value='自定义';$('provider').onchange();$('model').value='fixture';$('base').value="+json.dumps(base)+";$('key').value="+json.dumps(Model.secret)+";$('test').click()")
            wait(lambda:js("$('testResult').textContent.includes('往返成功')"))
            js("$('config').querySelector('[data-close]').click();$('attach').click();$('path').value="+json.dumps(str(project))+";$('projectForm').requestSubmit()")
            wait(lambda:js("$('root').textContent.includes('示例')"))
            for i,(question,ref) in enumerate([("这个项目是做什么的","README.md:1"),("入口在哪里","main.py:2")]):
                js("$('question').value="+json.dumps(question)+";$('composer').requestSubmit()")
                wait(lambda:js("document.querySelectorAll('.cite').length")==i+1)
                assert js("document.querySelectorAll('.cite')["+str(i)+"].textContent")==ref
                js("document.querySelectorAll('.cite')["+str(i)+"].click()")
                wait(lambda:js("$('sourcePath').textContent.includes("+json.dumps(ref.split(':')[0])+")"))
                assert "sample" in js("$('source').querySelector('.line').textContent")
                assert "已完成" in js("$('chat').textContent")
            (project/"main.py").write_text("# sample\nprint('edited on disk')",encoding="utf8")
            js("document.querySelectorAll('.cite')[1].click()")
            wait(lambda:js("$('source').textContent.includes('edited on disk')"))
            js("$('question').value='请记住：回答用中文';$('composer').requestSubmit()")
            wait(lambda:js("$('chat').textContent.includes('已保存全局偏好：回答用中文')"))
            js("$('new').click()")
            wait(lambda:js("state.turns.length===0 && !!state.topics.find(t=>t.id===active).root"))
            js("$('settings').click()")
            assert js("document.querySelector('.pref input').value")=="回答用中文"
            js("document.querySelector('.pref input').value='先给结论';document.querySelector('.pref button').click()")
            wait(lambda:js("state.prefs[0]?.text==='先给结论'"))
            js("document.querySelectorAll('.pref button')[1].click()")
            wait(lambda:js("state.prefs.length===0"))
            js("$('config').querySelector('[data-close]').click();$('ordinary').click()")
            wait(lambda:js("!state.topics.find(t=>t.id===active).root"))
            js("$('projects').querySelector('button').click()")
            wait(lambda:js("!!state.topics.find(t=>t.id===active).root && state.turns.length===0"))
            js("Array.from($('topics').children).find(b=>b.textContent==='这个项目是做什么的').click()")
            wait(lambda:js("state.turns.length===3"))
            print("PASS live source reread, new project topic, ordinary topic, recent project and preference edit/delete in Chrome")
            assert len(Model.requests)==6
            print("PASS browser settings, nonce probe, attach, two chat rounds, tools, two clickable source lines")
            if release:
                subprocess.run(cmd+["--no-browser"],env=env,cwd=tmp,check=True)
                time.sleep(.7)
                assert address.read_text()==url
            js("$('quit').click()")
            wait(lambda:not address.exists())
        if release:
            subprocess.run([str(tmp/"upgraded/Personalbot/Personalbot.exe"),"--no-browser"],cwd=tmp,env=env,check=True)
            url=wait(lambda:address.read_text())
            def api(name):
                req=urllib.request.Request(url+"/api/"+name,data=b"{}",headers={"X-Personalbot":"1"})
                return json.load(urllib.request.urlopen(req))["result"]
            try:
                s=api("state")
                assert s["turns"][1]["question"]=="入口在哪里" and s["settings"]["base"]==base
                assert api("test")=="工具调用往返成功"
                print("PASS packaged runtime isolated PATH, duplicate launch, new extraction restored topic and credential, secret absent from data files")
            finally:
                api("quit")
                wait(lambda:not address.exists())
            for f in address.parent.glob("personalbot.db*"):
                assert Model.secret.encode() not in f.read_bytes()
    finally:
        if chrome:chrome.terminate();chrome.wait(timeout=10)
        if app.poll() is None:
            try:app.wait(timeout=2)
            except subprocess.TimeoutExpired:app.terminate();app.wait()
        if address.exists():
            try:
                req=urllib.request.Request(address.read_text()+"/api/quit",data=b"{}",headers={"X-Personalbot":"1"})
                urllib.request.urlopen(req,timeout=2).close()
            except OSError:pass
        credential="Personalbot/"+hashlib.sha256(base.encode()).hexdigest()
        ctypes.windll.advapi32.CredDeleteW(ctypes.c_wchar_p(credential),1,0)
        model.shutdown()

if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:exercise(Path(d))


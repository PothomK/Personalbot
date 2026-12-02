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
from local_session import api_headers, browser_url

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

def choose_native_directory(url, path):
    """Drive the real SHBrowseForFolder dialog owned by this test's HTTP server."""
    from ctypes import wintypes as w
    address=url.removeprefix("http://")
    entries=subprocess.check_output(["netstat","-ano","-p","TCP"],text=True,errors="replace")
    pid=next(int(cols[-1]) for row in entries.splitlines() if len(cols:=row.split())==5
             and cols[1]==address and cols[2]=="0.0.0.0:0")
    user=ctypes.windll.user32
    callback=ctypes.WINFUNCTYPE(w.BOOL,w.HWND,w.LPARAM)
    def locate():
        found=[]
        @callback
        def inspect(hwnd,_):
            owner=w.DWORD()
            user.GetWindowThreadProcessId(w.HWND(hwnd),ctypes.byref(owner))
            if owner.value==pid and user.IsWindowVisible(w.HWND(hwnd)):
                cls=ctypes.create_unicode_buffer(128)
                user.GetClassNameW(w.HWND(hwnd),cls,len(cls))
                if cls.value=="#32770":
                    found.append(hwnd)
            return True
        user.EnumWindows(inspect,0)
        return found[0] if found else None
    hwnd=w.HWND(wait(locate))
    edits=[]
    @callback
    def find_edit(child,_):
        cls=ctypes.create_unicode_buffer(128)
        user.GetClassNameW(w.HWND(child),cls,len(cls))
        if cls.value=='Edit' and user.IsWindowVisible(w.HWND(child)):
            edits.append(child)
        return True
    user.EnumChildWindows(hwnd,find_edit,0)
    assert len(edits)==1,"expected an editable directory field"
    # WM_SETTEXT is marshalled by Windows for the dialog's edit control.
    user.SendMessageW(w.HWND(edits[0]),0x000c,0,ctypes.c_wchar_p(str(path)))
    user.PostMessageW(hwnd,0x111,1,0)

def exercise(tmp):
    tmp=tmp.resolve()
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
        secured = not release or (tmp/"first/Personalbot/app/ui_auth.py").exists()
        def headers():
            return api_headers(url,address.parent) if secured else {"X-Personalbot":"1"}
        session_headers = headers()
        profile=tmp/"chrome"
        chrome=subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            "--headless=new","--disable-gpu","--disable-extensions","--no-first-run",
            "--disable-background-networking","--window-size=1400,1000","--remote-debugging-port=0",
            "--user-data-dir="+str(profile),browser_url(url,address.parent) if secured else url],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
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
            js("$('config').querySelector('[data-close]').click()")
            initial = js("active")
            def menu(selector, label):
                js("document.querySelector("+json.dumps(selector)+").dispatchEvent(new MouseEvent('contextmenu',{bubbles:true,cancelable:true}))")
                js("Array.from($('topicMenu').querySelectorAll('button')).find(b=>b.textContent==="+json.dumps(label)+").click()")
            menu('.topic-row button','删除')
            js("$('deleteDialog').querySelector('[data-close]').click()")
            assert js("active")==initial and not js("$('deleteDialog').open")
            menu('.topic-row button','删除')
            js("$('confirmDelete').click()")
            wait(lambda:js("active")!=initial)
            assert js("state.topics.length===1 && state.turns.length===0")
            # The first selection uses Windows' native dialog. A later transfer uses recent directories.
            second=tmp/"other"/project.name
            second.mkdir(parents=True)
            (second/"README.md").write_text("unrelated file",encoding="utf8")
            def api(name, args=None):
                req=urllib.request.Request(url+"/api/"+name,data=json.dumps(args or {}).encode(),headers=session_headers)
                return json.load(urllib.request.urlopen(req))["result"]
            seeds=[api("new",{"root":str(root)}) for root in (project,second)]
            js("refresh(active)")
            wait(lambda:js("document.querySelectorAll('.workspace').length===2"))
            js("$('plus').click()")
            assert js("!$('addMenu').hidden && $('addFile').textContent==='添加文件'")
            js("$('chooseWorkspace').click()")
            def destination(root):
                js("Array.from($('recentWorkspaces').querySelectorAll('button')).find(b=>b.textContent==="+json.dumps(str(root))+").click()")
            js("$('browse').click()")
            choose_native_directory(url,project)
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
            kept=js("active")
            def group_toggle(root):
                return "Array.from(document.querySelectorAll('button.group-toggle')).find(b=>b.title==="+json.dumps(str(root))+")"
            def click_group(root, cls):
                target = group_toggle(root)+".closest('.group-heading').querySelector("+json.dumps("."+cls)+")"
                js("(()=>{const el="+target+";el.scrollIntoView({block:'nearest'});const r=el.getBoundingClientRect();"
                   "const hit=document.elementFromPoint(r.x+r.width/2,r.y+r.height/2);"
                   "if(!r.width || !r.height || hit?.closest('button')!==el.closest('button')) "
                   "throw Error('Sidebar click missed '+el.className+' at viewport '+innerWidth+'x'+innerHeight+'; bounds '+JSON.stringify(r));"
                   "hit.click()})()")
            click_group(project,'group-add')
            wait(lambda:js("state.turns.length===0 && !!state.topics.find(t=>t.id===active).root"))
            child=js("active")
            js("$('settings').click()")
            assert js("document.querySelector('.pref input').value")=="回答用中文"
            js("document.querySelector('.pref input').value='先给结论';document.querySelector('.pref button').click()")
            wait(lambda:js("state.prefs[0]?.text==='先给结论'"))
            js("document.querySelectorAll('.pref button')[1].click()")
            wait(lambda:js("state.prefs.length===0"))
            js("$('config').querySelector('[data-close]').click();$('new').click()")
            wait(lambda:js("!state.topics.find(t=>t.id===active).root"))
            independent=js("active")
            js("$('question').value='未发送的草稿'")
            for part in ('group-name','fold-icon'):
                for expanded in (False,True):
                    click_group(project,part)
                    assert js(group_toggle(project)+".getAttribute('aria-expanded')")==str(expanded).lower()
                    assert js("!!document.querySelector('[data-topic=\""+str(child)+"\"]')")==expanded
                    assert js(group_toggle(second)+".getAttribute('aria-expanded')")=="true"
                    assert js("active")==independent and js("$('question').value")=="未发送的草稿"
            def row(tid):
                return '[data-topic="'+str(tid)+'"] button'
            def open_row(tid):
                js("document.querySelector("+json.dumps(row(tid))+").click()")
                wait(lambda:js("active")==tid)
            open_row(kept)
            wait(lambda:js("state.turns.length===3"))
            js("$('question').value='草稿'")
            def sidebar_order():
                return js("[...document.querySelectorAll('.topic-row')].map(r=>r.dataset.topic)")
            def row_title(tid):
                return js("document.querySelector("+json.dumps(row(tid))+").textContent")
            def set_title(value):
                js("$('renameInput').value="+json.dumps(value)+";$('renameInput').dispatchEvent(new Event('input',{bubbles:true}));$('renameForm').requestSubmit()")
            positions = sidebar_order()
            history = js("$('chat').textContent")
            original = row_title(kept)
            renamed = '项目阅读笔记'
            menu(row(kept),'重命名')
            assert js("$('renameDialog').open && $('renameInput').value")==original
            js("$('renameInput').value='取消的标题';$('renameDialog').querySelector('[data-close]').click()")
            assert row_title(kept)==original and not js("$('renameDialog').open")
            for tid,title in ((child,'未打开的子对话'),(kept,renamed)):
                menu(row(tid),'重命名')
                old_title = row_title(tid)
                assert js("$('renameInput').value")==old_title
                if tid==child:
                    set_title('   ')
                    assert js("$('renameDialog').open") and row_title(tid)==old_title
                set_title(title)
                wait(lambda:not js("$('renameDialog').open") and row_title(tid)==title)
                assert js("$('title').textContent")==(renamed if tid==kept else original)
                assert js("active")==kept and js("$('question').value")=="草稿"
                assert js("document.querySelector('.topic-row [aria-current=page]').parentElement.dataset.topic")==str(kept)
                assert sidebar_order()==positions and js("$('chat').textContent")==history
            print("PASS Chrome context-menu rename: prefill, cancel, blank validation, active/inactive titles, preserved order, draft and history")
            menu(row(child),'删除')
            js("$('confirmDelete').click()")
            wait(lambda:js("!state.topics.some(t=>t.id==="+str(child)+")"))
            assert js("active")==kept and js("$('question').value")=="草稿"
            click_group(project,'group-name')
            click_group(project,'group-add')
            wait(lambda:js("active")!=kept)
            assert js(group_toggle(project)+".getAttribute('aria-expanded')")=="true"
            assert js("state.topics.find(t=>t.id===active).root")==str(project)
            menu('.topic-row .active','删除')
            js("$('confirmDelete').click()")
            wait(lambda:js("active")==kept)
            assert js("state.turns.length===3")
            js("$('access').value='write';$('access').dispatchEvent(new Event('change'))")
            wait(lambda:js("state.topics.find(t=>t.id===active).access==='write'"))
            menu(row(kept),'移至其他工作区')
            destination(second)
            assert str(second) in js("$('transferDetail').textContent")
            js("$('confirmTransfer').click()")
            wait(lambda:js("$('root').textContent")==str(second))
            assert js("active")==kept and js("state.turns.length===3 && $('access').value==='read'")
            assert str(project) in js("document.querySelector('.cite').textContent")
            js("document.querySelector('.cite').click()")
            wait(lambda:js("$('notice').textContent.includes('原工作区')"))
            assert js("document.querySelector('aside').hidden")
            menu(row(kept),'归档')
            wait(lambda:js("active")!=kept)
            js("$('archiveSection').open=true")
            open_row(kept)
            assert js("$('composer').hidden && state.turns.length===3")
            js("$('restore').click()")
            wait(lambda:js("!$('composer').hidden && !state.topics.find(t=>t.id===active).archived"))
            print("PASS Chrome workspace name and arrow fold/expand with draft and active topic preserved; independent groups and group new")
            print("PASS Chrome context-menu delete, active/inactive drafts, archive/restore, transfer confirmation, history and source-root refusal")
            print("PASS Chrome live source reread, permission reset and preference edit/delete")
            assert len(Model.requests)==6
            print("PASS browser settings, nonce probe, Windows native folder picker, two chat rounds, tools, two clickable source lines")
            if release:
                subprocess.run(cmd+["--no-browser"],env=env,cwd=tmp,check=True)
                time.sleep(.7)
                assert address.read_text()==url
            js("$('quit').click()")
            wait(lambda:not address.exists())
        if release:
            subprocess.run([str(tmp/"upgraded/Personalbot/Personalbot.exe"),"--no-browser"],cwd=tmp,env=env,check=True)
            url=wait(lambda:address.read_text())
            session_headers=headers()
            def api(name):
                req=urllib.request.Request(url+"/api/"+name,data=b"{}",headers=session_headers)
                return json.load(urllib.request.urlopen(req))["result"]
            try:
                s=api("state")
                assert s["turns"][1]["question"]=="入口在哪里" and s["settings"]["base"]==base
                assert s["active"]==kept and next(t["title"] for t in s["topics"] if t["id"]==kept)==renamed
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
                req=urllib.request.Request(address.read_text()+"/api/quit",data=b"{}",headers=headers())
                urllib.request.urlopen(req,timeout=2).close()
            except OSError:pass
        credential="Personalbot/"+hashlib.sha256(base.encode()).hexdigest()
        ctypes.windll.advapi32.CredDeleteW(ctypes.c_wchar_p(credential),1,0)
        model.shutdown()

if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:exercise(Path(d))


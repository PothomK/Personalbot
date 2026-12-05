"""Chrome + real HTTP, SQLite and file I/O; deterministic in-process model and terminal doubles."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from unittest.mock import patch

from browser_flow import connect, wait

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))

def tools_message(name, **args):
    return {"role":"assistant","content":None,"tool_calls":[{
        "id":"call","type":"function","function":{"name":name,"arguments":json.dumps(args)}}]}

def model(cfg, messages, tools):
    q = next(i for i in reversed(range(len(messages))) if messages[i]["role"]=="user")
    prompt = messages[q]["content"]
    answers = [json.loads(m["content"]) for m in messages[q+1:] if m["role"]=="tool"]
    if answers and "error" in answers[-1]:
        return {"role":"assistant","content":answers[-1]["error"]}
    if prompt=="repair" and len(answers)==0:
        return tools_message("read_file",path="source.py")
    if prompt=="repair" and len(answers)==1:
        assert answers[-1]["lines"]==["value = 0"]
        return tools_message("edit_files",operations=[dict(op="replace",path="source.py",old="0",new="1")])
    if (prompt=="repair" and len(answers)==2) or (prompt in ("format","offline","online","disabled") and not answers):
        return tools_message("run_terminal",command=prompt,purpose="check fixture",network=prompt=="online")
    if prompt in ("overwrite","delete","stale","transfer","batch") and not answers:
        ops = [dict(op="delete",path="a.txt")] if prompt=="delete" else [dict(op="write",path="a.txt",text="overwritten")]
        if prompt=="batch":
            ops = [dict(op="replace",path=name,old="old",new="new") for name in ("a.txt","b.txt")]
        return tools_message("edit_files",operations=ops)
    return {"role":"assistant","content":"fixture finished"}

def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"data")
    import agent
    import server
    import terminal
    repo, other = tmp/"project", tmp/"other"
    repo.mkdir()
    other.mkdir()
    (repo/"source.py").write_bytes(b"value = 0\n")
    for p in ("a.txt","b.txt","c.txt"):
        (repo/p).write_text("old "+p)
    ran = []
    def run(dest, command, *, network=False):
        assert dest != repo and not dest.is_relative_to(repo)
        assert (dest/"source.py").read_bytes()==b"value = 1\n"
        ran.append((command,network))
        if command=="format":
            for p in ("a.txt","b.txt","c.txt"):
                (dest/p).write_text("formatted "+p)
        return dict(output="fixture checked value = 1",exit_code=0)
    server.initialize()
    tid = server.dispatch("new",dict(root=str(repo)))
    server.dispatch("access",dict(topic=tid,access="write"))
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="simulated"))
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
        http.address = "127.0.0.1:"+str(http.server_port)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        url = "http://"+http.address+"/"
        profile = tmp/"chrome"
        chrome = subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe","--headless=new",
            "--no-first-run","--disable-gpu","--disable-extensions","--disable-background-networking",
            "--remote-debugging-port=0","--user-data-dir="+str(profile),http.browser_url()],
            stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
            target=wait(lambda:next((v for v in json.load(urllib.request.urlopen("http://127.0.0.1:"+port+"/json/list")) if v["url"]==url),None))
            with connect(target["webSocketDebuggerUrl"],proxy=None) as ws, patch.object(agent,"completion",model):
                seq=0
                def js(expr):
                    nonlocal seq
                    seq+=1
                    ws.send(json.dumps(dict(id=seq,method="Runtime.evaluate",params=dict(expression=expr,returnByValue=True))))
                    while True:
                        r=json.loads(ws.recv(timeout=10))
                        if r.get("id")==seq:
                            if "exceptionDetails" in r["result"]:
                                raise AssertionError(r["result"]["exceptionDetails"])
                            return r["result"]["result"].get("value")
                wait(lambda:js("typeof state!=='undefined' && state?.active")==tid)
                def send(prompt):
                    js("$('question').value="+json.dumps(prompt)+";$('composer').requestSubmit()")
                    wait(lambda:js("state.turns.at(-1)?.question")==prompt)
                def done():
                    wait(lambda:js("state.turns.at(-1)?.status!=='running'"))
                def card():
                    wait(lambda:js("!!document.querySelector('.approval-card h3')"))
                def click(i):
                    js(f"document.querySelectorAll('.approval-actions button')[{i}].click()")
                def token():
                    return js("state.turns.at(-1).events.at(-1).card.id")
                with patch.object(terminal,"probe",side_effect=server.Notice("测试环境未启用沙盒")):
                    send("disabled")
                    done()
                assert "已停止本次本地执行" in js("$('chat').textContent")
                with patch.object(terminal,"require_available",lambda:None), patch.object(terminal,"run",run), \
                     patch("operations.approval", wraps=agent.operations.approval) as approvals:
                    send("repair")
                    done()
                    assert approvals.call_count==0 and (repo/"source.py").read_bytes()==b"value = 1\n"
                    assert ran==[("repair",False)] and "fixture checked" in js("$('chat').textContent")
                    assert "fixture checked" not in js("$('chat').innerText")
                    assert not js("document.querySelector('.agent-activity[open]')!==null")
                    assert "下载本次产物" not in js("$('chat').innerText")
                    js("$('access').value='read';$('access').dispatchEvent(new Event('change'))")
                    wait(lambda:js("state.topics.find(t=>t.id===active).access")=="read")
                    send("format")
                    card()
                    assert js("[...document.querySelectorAll('.approval-card label')].map(n=>n.textContent.trim())")==[
                        "修改 · a.txt","修改 · b.txt","修改 · c.txt"]
                    js("document.querySelectorAll('.approval-card input')[1].click()")
                    time.sleep(.7)
                    assert not js("document.querySelectorAll('.approval-card input')[1].checked")
                    click(0)
                    done()
                    assert [(repo/p).read_text() for p in ("a.txt","b.txt","c.txt")]==["formatted a.txt","old b.txt","formatted c.txt"]
                    send("online")
                    card()
                    assert ran[-1][0]=="format" and "check fixture" in js("document.querySelector('.approval-card').textContent")
                    click(0)
                    done()
                    send("offline")
                    done()
                    assert ran[-2:]==[("online",True),("offline",False)]
                    print("PASS Chrome: zero-approval read/repair/fixture run, three diffs and selective writeback, one-command network approval")
                (repo/"a.txt").write_text("old a")
                send("batch")
                card()
                assert js("document.querySelectorAll('.approval-card pre').length")==2
                click(1)
                done()
                assert (repo/"a.txt").read_text()=="old a" and (repo/"b.txt").read_text()=="old b.txt"
                send("delete")
                card()
                assert (repo/"a.txt").exists()
                click(1)
                done()
                send("stale")
                card()
                first=token()
                (repo/"a.txt").write_text("changed externally")
                click(0)
                wait(lambda:js("state.turns.at(-1)?.events.at(-1)?.card?.id || ''") not in ("",first))
                assert (repo/"a.txt").read_text()=="changed externally"
                card()
                assert "changed externally" in js("document.querySelector('.approval-card').textContent")
                click(0)
                done()
                assert (repo/"a.txt").read_text()=="overwritten"
                (repo/"a.txt").write_text("kept")
                send("transfer")
                card()
                old=token()
                server.dispatch("move",dict(topic=tid,root=str(other)))
                done()
                try:
                    server.dispatch("approval",dict(topic=tid,id=old,allow=True,paths=["a.txt"]))
                except server.Notice:
                    pass
                else:
                    raise AssertionError("accepted stale approval")
                assert (repo/"a.txt").read_text()=="kept" and not list(other.iterdir())
                print("PASS Chrome: batch and delete refusal, stale version regenerated, move invalidated approval and stopped turn")
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)
            http.shutdown()

if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as d:
        exercise(Path(d))


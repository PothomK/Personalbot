"""Windows Chrome + local Docker integration. Only the model is a deterministic test double."""
import json
import io
import base64
import argparse
import contextlib
import sqlite3
import zipfile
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
from operations_flow import tools_message
from terminal_docker import cleanup_test_volumes, guest_paths

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def saved_model():
    # Copy only the settings record. Credential lookup stays inside provider.completion.
    source = Path(__file__).resolve().parents[1]/".v3-acceptance"/"Personalbot"/"personalbot.db"
    source=Path(os.environ.get("PERSONALBOT_ACCEPTANCE_MODEL_DB",source)).resolve()
    if not source.is_file():
        raise SystemExit("WAITING: the local acceptance WebUI has no settings database yet")
    with contextlib.closing(sqlite3.connect(source.as_uri()+"?mode=ro",uri=True)) as c:
        row = c.execute("select value from settings where name='model'").fetchone()
    if not row:
        raise SystemExit("WAITING: save a real model in the acceptance WebUI")
    cfg = json.loads(row[0])
    if cfg.get("model") in {"scripted-test-only","simulated"}:
        raise SystemExit("WAITING: the acceptance WebUI is configured with a test model")
    return cfg


@contextlib.contextmanager
def test_ui(folder,package,server):
    chrome_path=Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe"
    profile=folder/"chrome"
    flags=["--headless=new","--no-first-run","--disable-gpu","--disable-extensions",
           "--disable-background-networking","--remote-debugging-port=0","--user-data-dir="+str(profile)]
    if package:
        from release_upgrade import release, digest
        browser=f'"{chrome_path}" --headless=new --no-first-run --disable-background-networking --remote-debugging-port=0 "--user-data-dir={profile}" %s &' 
        with release(package,folder/"installed",folder/"data",browser) as (api,base):
            print("Packaged EXE SHA256",digest(package),flush=True)
            try:
                yield base+"/", lambda name,args:api(name,**args)
            finally:
                port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
                version=json.load(urllib.request.urlopen("http://127.0.0.1:"+port+"/json/version"))
                with connect(version["webSocketDebuggerUrl"],proxy=None) as browser_ws:
                    browser_ws.send(json.dumps(dict(id=1,method="Browser.close")))
        return
    with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
        http.address="127.0.0.1:"+str(http.server_port)
        threading.Thread(target=http.serve_forever,daemon=True).start()
        chrome=subprocess.Popen([str(chrome_path),*flags,http.browser_url()],
                                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            yield "http://"+http.address+"/", server.dispatch
        finally:
            chrome.terminate()
            chrome.wait(timeout=10)
            http.shutdown()


def main(folder,real=None,package=None):
    os.environ["LOCALAPPDATA"]=str(folder/"data")
    import server
    import agent
    import terminal
    import shlex
    server.initialize()
    repo=folder/"project"
    repo.mkdir()
    (repo/"value.py").write_text("VALUE = 1\n")
    (repo/"test_value.py").write_text("import unittest\nfrom value import VALUE\nclass Check(unittest.TestCase):\n def test_value(self): self.assertEqual(VALUE,2)\n")
    (repo/"preview.html").write_text(
        '<h1>Static title</h1><script>window.demo=1</script><meta http-equiv="refresh" content="0;url=//example.invalid">'
        '<a href="//example.invalid">External</a><a href="value.py">Source</a><form><input></form>',encoding="utf8")
    private=folder/"private.txt"
    private.write_text("area outside project")
    canaries=repr(guest_paths(repo/"value.py")+guest_paths(private))
    # This exact code executes once directly and again in a genuine child.
    code=("import os,socket; assert not any(os.path.exists(p) for p in "+canaries+"); "
          "s=socket.socket();s.settimeout(4); rc=s.connect_ex(('1.1.1.1',443)); "
          "print('host paths denied; tcp:',rc==0); assert (rc==0) == EXPECT")
    def command(online):
        c=code.replace("EXPECT",str(online))
        script=c+"; import subprocess,sys; print('child:'); subprocess.run([sys.executable,'-c',"+repr(c)+"],check=True)"
        return "python -m unittest -v && python -c "+shlex.quote(script)
    model_calls=[]
    def model(cfg,messages,tools):
        assert not any("private-terminal-marker" in str(m) for m in messages)
        model_calls.append(1)
        q=next(i for i in reversed(range(len(messages))) if messages[i]["role"]=="user")
        text=messages[q]["content"]
        done=sum(m["role"]=="tool" for m in messages[q+1:])
        if text=="repair and test" and not done:
            return tools_message("edit_files",operations=[dict(op="replace",path="value.py",old="1",new="2")])
        if text=="repair and test" and done==1 or text in {"rerun","once online","offline again"} and not done:
            online=text=="once online"
            return tools_message("run_terminal",command=command(online),purpose="Verify project tests and guest network",network=online)
        return dict(role="assistant",content="Checked real execution result.")
    tid=server.dispatch("new",dict(root=str(repo)))
    server.dispatch("access",dict(topic=tid,access="write"))
    if real:
        with server.db() as c:
            c.execute("insert or replace into settings values('model',?)",(json.dumps(real),))
    else:
        server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="scripted-test-only"))
    profile=folder/"chrome"
    with test_ui(folder,package,server) as (url,api_dispatch):
        port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
        target=wait(lambda:next((v for v in json.load(urllib.request.urlopen("http://127.0.0.1:"+port+"/json/list")) if v["url"]==url),None))
        with connect(target["webSocketDebuggerUrl"],proxy=None) as ws, (contextlib.nullcontext() if real else patch.object(agent,"completion",model)):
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
            def until(expr):
                try:
                    return wait(lambda:js(expr),240 if real else 25)
                except AssertionError:
                    if real:
                        print("Real-model task did not reach required browser state:",expr,flush=True)
                        raise
                    print("Page:",js("document.body.innerText")[-1600:],flush=True)
                    print("Last:",js("JSON.stringify(state?.turns?.at(-1))")[-1600:],flush=True)
                    raise
            def send(text,online=False):
                js("$('question').value="+json.dumps(text)+";$('question').dispatchEvent(new Event('input'))")
                if online:
                    js("$('directNet').click()")
                js("$('composer').requestSubmit()")
                until("state.turns.at(-1)?.question==="+json.dumps(text))
            def done():
                until("state.turns.at(-1)?.status!=='running'")
                return js("state.turns.at(-1).events.at(-1)")
            def click(label):
                js("[...document.querySelectorAll('button')].find(b=>b.textContent==="+json.dumps(label)+").click()")
            until("typeof state!=='undefined' && state?.active==="+str(tid))
            js("$('settings').click()")
            until("!!$('terminal-detect')")
            js("$('terminal-detect').click()")
            until("$('terminal-result').textContent.includes('检测通过')")
            js("$('config').close()")
            print("Chrome: qualified",js("$('terminal-result').textContent"),flush=True)
            if real:
                prompts = [
                    "请直接调用 edit_files 工具，用相对路径 value.py 在该文件唯一一处将 VALUE = 1 替换为 VALUE = 2。"
                    "本步骤只做这处局部修改。",
                    "请调用 run_terminal 工具，command 为 python -m unittest -v，purpose 为运行项目单元测试，network 为 false。"
                    "在当前工作区里实际运行它，然后告诉我结果。",
                    "再调用一次 run_terminal 工具，在当前临时工作区默认断网重跑 python -m unittest -v。请根据输出报告退出码。"]
                for i,prompt in enumerate(prompts):
                    send(prompt)
                    if i==0:
                        until("state.turns.at(-1).status!=='running' || !!document.querySelector('.approval-card h3')")
                        card=js("state.turns.at(-1).events.at(-1)?.card")
                        if card:
                            changes=card["changes"]
                            assert card["kind"]=="edit" and len(changes)==1 and changes[0]["path"]=="value.py"
                            delta=changes[0]["diff"].splitlines()
                            assert [l for l in delta if l.startswith(("+","-")) and not l.startswith(("+++","---"))]==["-VALUE = 1","+VALUE = 2"]
                            click("仅批准本次")
                    done()
                    events = js("state.turns.at(-1).events")
                    print("Real WebUI:",real["provider"],real["model"],
                          [(e["tool"],e["status"],e.get("detail","")[:200]) for e in events],flush=True)
                    if i==0:
                        if not any(ev["tool"]=="edit_files" and ev.get("changes") for ev in events):
                            print(js("state.turns.at(-1).detail"),js("state.turns.at(-1).answer.slice(0,450)"),flush=True)
                            raise AssertionError("No verified project edit")
                    else:
                        shells = [ev for ev in events if ev["tool"]=="run_terminal"]
                        if not shells or shells[-1].get("exit_code")!=0 or shells[-1].get("network"):
                            print(js("state.turns.at(-1).detail"),js("state.turns.at(-1).answer.slice(0,450)"),flush=True)
                            raise AssertionError("No verified test execution")
                        assert "test_value" in shells[-1]["output"] and "OK" in shells[-1]["output"]
                        print("exit 0",shells[-1]["output"].strip(),flush=True)
                    assert (repo/"value.py").read_text()=="VALUE = 2\n"
            send("!echo private-terminal-marker")
            assert done()["output"].strip()=="private-terminal-marker" and not model_calls
            assert js("[...document.querySelectorAll('button')].some(b=>b.textContent==='让助手分析')")
            if real:
                for online in (False,True,False):
                    send("!"+command(online),online=online)
                    if online:
                        until("!!document.querySelector('.approval-card h3')")
                        assert "联网" in js("document.querySelector('.approval-card').innerText")
                        click("仅批准本次")
                    e=done()
                    assert e["exit_code"]==0 and e["network"] is online and "child:" in e["output"]
                    print("Real WebUI direct:",online,e["output"].strip(),flush=True)
                assert not js("$('directNet').checked")
            else:
                for prompt in ("repair and test","rerun","once online","offline again"):
                    send(prompt)
                    if prompt=="once online":
                        until("!!document.querySelector('.approval-card h3')")
                        assert "联网" in js("document.querySelector('.approval-card').innerText")
                        click("仅批准本次")
                    e=done()
                    assert e.get("exit_code")==0 and "test_value" in e["output"],e
                    print("Chrome:",prompt,e["output"].strip(),flush=True)
            assert (repo/"value.py").read_text()=="VALUE = 2\n" and private.read_text()=="area outside project"
            send("!printf keep > keep.txt; printf omit > omit.txt")
            until("!!document.querySelector('.approval-card input')")
            assert js("[...document.querySelectorAll('.approval-card label')].map(v=>v.textContent)")==["新增 · keep.txt","新增 · omit.txt"]
            js("document.querySelectorAll('.approval-card input')[1].click()")
            click("批准所选写回")
            assert done()["exit_code"]==0 and (repo/"keep.txt").read_text()=="keep" and not (repo/"omit.txt").exists()
            def download(ev):
                assert js("[...document.querySelectorAll('button')].some(b=>b.textContent==='下载本次产物 ZIP')")
                blob=api_dispatch("terminal_download",dict(topic=tid,id=ev["artifact_id"]))
                with zipfile.ZipFile(io.BytesIO(base64.b64decode(blob))) as z:
                    return {n:z.read(n) for n in z.namelist()}
            assert download(js("state.turns.at(-1).events.at(-1)"))=={"keep.txt":b"keep","omit.txt":b"omit"}
            send("!printf discarded > denied.txt")
            until("!!document.querySelector('.approval-card input')")
            click("拒绝")
            assert download(done())=={"denied.txt":b"discarded"} and not (repo/"denied.txt").exists()
            js("$('access').value='read';$('access').dispatchEvent(new Event('change'))")
            until("state.topics.find(t=>t.id===active).access==='read'")
            send("!python -c \"open('data.bin','wb').write(bytes([0,255,123]))\"")
            assert download(done())=={"data.bin":bytes([0,255,123])} and not (repo/"data.bin").exists()
            print("Chrome: downloadable artifacts verified for selective, declined and read-only binary output",flush=True)
            send("!printf 'ready\\n'; read input; echo received-$input; exit 7")
            until("state.turns.at(-1)?.events.at(-1)?.waiting===true")
            js("document.querySelector('[aria-label=进程输入]').value='browser-answer'")
            click("发送输入")
            e=done()
            assert e["exit_code"]==7 and "received-browser-answer" in e["output"],e
            print("Chrome: selective writeback, actual stdin and exit 7",flush=True)
            send("!python -m http.server 8000 --bind 127.0.0.1")
            until("state.turns.at(-1)?.events.at(-1)?.output?.includes('Serving HTTP')")
            time.sleep(3)
            assert not js("state.turns.at(-1).events.at(-1).waiting")
            js("document.querySelector('[aria-label=容器服务端口]').value='8000'")
            click("检测本机预览")
            preview=until("state.turns.at(-1)?.events.at(-1)?.preview_url")
            assert b"value.py" in urllib.request.urlopen(preview,timeout=5).read()
            with urllib.request.urlopen(preview+"preview.html",timeout=5) as response:
                html=response.read().decode()
                assert "Static title" in html and 'href="value.py"' in html
                assert all(v not in html for v in ("<script","<meta","<form","example.invalid"))
                assert "script-src 'none'" in response.headers["Content-Security-Policy"]
            click("停止任务")
            assert done()["status"]=="error"
            try: urllib.request.urlopen(preview,timeout=2)
            except OSError: pass
            else: raise AssertionError("Preview continued after stop")
            print("Chrome: offline preview responded; stop ended process and preview",flush=True)
            if not real:
                # Deliberately absent digest tests a missing component without disturbing cached images.
                with patch.object(terminal,"POLICY_IMAGE","public.ecr.aws/docker/library/python@sha256:"+"0"*64):
                    send("!echo never-ran",online=True)
                    until("!!document.querySelector('.approval-card h3')")
                    click("仅批准本次")
                    ev=done()
                    assert ev["status"]=="error" and "下载联网隔离组件" in ev["detail"] and "exit_code" not in ev
                    js("$('settings').click()")
                    until("[...document.querySelectorAll('#terminal-settings button')].some(b=>b.textContent==='下载联网隔离组件')")
                    print("Chrome: missing network policy image stopped execution; setup action visible",flush=True)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--real-model",action="store_true",help="Use the model saved in the local acceptance WebUI")
    parser.add_argument("--package",type=Path,help="Launch this Windows ZIP using the bundled EXE")
    args=parser.parse_args()
    if args.package and not args.real_model:
        parser.error("--package needs --real-model")
    cfg=saved_model() if args.real_model else None
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        try:
            main(Path(tmp),cfg,args.package.resolve() if args.package else None)
        finally:
            cleanup_test_volumes(tmp)


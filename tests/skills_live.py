"""Opt-in Windows/Chrome integration test. Real marketplace, MCP and web services.

By default ONLY the model is scripted. --configured-model uses an existing model
configuration saved in the acceptance WebUI and the same user's credential vault.
"""
import argparse
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile

from browser_flow import wait, connect
from apps_dialog import grant_search_tool

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"app"))
QUERY = "site:docs.python.org unittest"


def scripted_model(cfg, messages, tools):
    start = max(i for i,m in enumerate(messages) if m["role"]=="user")
    results = [json.loads(m["content"]) for m in messages[start+1:] if m["role"]=="tool"]
    if results and "error" in results[-1]:
        raise AssertionError(results[-1]["error"])
    names = [t["function"]["name"] for t in tools]
    step = len(results)
    if step == 0:
        name, args = "read_file", {"path":"README.md"}
    elif step == 1:
        name = next(n for n in names if n.startswith("mcp_") and "microsoft_docs_search" in n)
        args = {"query":"Python unit testing"}
    elif step == 2:
        name, args = "web_search", {"query":QUERY}
    elif step == 3:
        url = next(s["url"] for s in results[-1]["sources"] if s["url"].startswith("https://docs.python.org/") and "unittest" in s["url"])
        name, args = "web_read", {"url":url}
    else:
        assert results[0]["lines"] and results[1]["text"] and results[2]["kind"]=="snippet" and results[3]["kind"]=="body"
        return {"role":"assistant","content":"脚本模型已收到项目说明 [[README.md#L1]]、MCP 结果、搜索摘要和正文。"}
    return {"role":"assistant","content":None,"tool_calls":[{"id":str(step),"type":"function",
        "function":{"name":name,"arguments":json.dumps(args)}}]}


@contextmanager
def open_ui(tmp,server,package_path):
    if package_path:
        from local_session import browser_url, api_headers
        with ZipFile(package_path) as z:
            z.extractall(tmp/"unpacked")
        install = tmp/"unpacked/Personalbot"
        env = dict(os.environ,PATH=os.environ["SystemRoot"]+"/System32",PYTHONPATH="unavailable",PYTHONHOME="unavailable")
        subprocess.run([str(install/"Personalbot.exe"),"--no-browser"],cwd=tmp,env=env,check=True)
        profile = tmp/"profile/Personalbot"
        base = wait(lambda:(profile/"instance.txt").read_text())
        try:
            yield base+"/",browser_url(base,profile)
        finally:
            req = Request(base+"/api/quit",b"{}",api_headers(base,profile))
            urlopen(req,timeout=5).close()
            wait(lambda:not (profile/"instance.txt").exists())
    else:
        with server.ThreadingHTTPServer(("127.0.0.1",0),server.Handler) as http:
            http.address = "127.0.0.1:"+str(http.server_port)
            threading.Thread(target=http.serve_forever,daemon=True).start()
            try:
                yield "http://"+http.address+"/",http.browser_url()
            finally:
                http.shutdown()


def exercise(tmp, configured, package_path=None):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import agent
    import server
    from storage import db
    project = tmp/"sample"
    project.mkdir()
    (project/"README.md").write_text("This project runs its Python tests with python -m unittest discover.",encoding="utf-8")
    server.initialize()
    server.dispatch("new",{"root":str(project)})
    if configured:
        source = Path(os.environ.get("PERSONALBOT_ACCEPTANCE_MODEL_DB", ROOT/".v3-acceptance/Personalbot/personalbot.db"))
        uri = source.resolve().as_uri()+"?mode=ro"
        with sqlite3.connect(uri,uri=True) as original:
            row = original.execute("select value from settings where name='model'").fetchone()
        if not row:
            raise RuntimeError("请在验收 WebUI 中配置模型。")
        with db() as c:
            c.execute("insert into settings values('model',?)",row)
        print("Using WebUI model:",json.loads(row[0])["model"],flush=True)
        raw_completion = agent.completion
        def trace(cfg,messages,tools):
            msg = raw_completion(cfg,messages,tools)
            print("Real model:",[(call["function"]["name"],call["function"]["arguments"][:280]) for call in msg.get("tool_calls") or []],(msg.get("content") or "")[:300],flush=True)
            return msg
        agent.completion = trace
    else:
        server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="scripted-regression"))
        agent.completion = scripted_model
    package = tmp/"project-docs.zip"
    with ZipFile(package,"w") as z:
        z.writestr("plugin.json",json.dumps(dict(skills=["skills/project-docs"],mcpServers={
            "ms-learn":{"url":"https://learn.microsoft.com/api/mcp"}})))
        z.writestr("skills/project-docs/SKILL.md","---\nname: project-docs\n---\nRead the project README. Search and read the official documentation. Cite the sources separately.")
        z.writestr("skills/project-docs/templates/note.md","# Documentation note")
    with open_ui(tmp,server,package_path) as (url,entry):
        profile = tmp/"chrome"
        chrome = subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe","--headless=new",
            "--no-first-run","--disable-extensions","--disable-background-networking","--remote-debugging-port=0",
            "--user-data-dir="+str(profile),entry],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        try:
            port = wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
            wsurl = wait(lambda:next((r["webSocketDebuggerUrl"] for r in json.load(urlopen("http://127.0.0.1:"+port+"/json/list")) if r["url"]==url),None))
            with connect(wsurl,proxy=None) as ws:
                seq = 0
                def js(expression):
                    nonlocal seq
                    seq += 1
                    ws.send(json.dumps(dict(id=seq,method="Runtime.evaluate",params=dict(expression=expression,returnByValue=True))))
                    while True:
                        r = json.loads(ws.recv(timeout=12))
                        if r.get("id")==seq:
                            if "exceptionDetails" in r["result"]:
                                raise AssertionError(r["result"]["exceptionDetails"])
                            return r["result"]["result"].get("value")
                def until(expr,seconds=55):
                    try:
                        return wait(lambda:js(expr),seconds)
                    except AssertionError:
                        print("Browser state:",js("document.querySelector('dialog[open]')?.innerText.slice(-550) || $('chat').innerText.slice(-550)"),flush=True)
                        raise
                def click(box,label):
                    js("Array.from(document.querySelectorAll("+json.dumps(box+" button")+")).find(b=>b.textContent==="+json.dumps(label)+").click()")
                until("typeof state!=='undefined' && state?.active")
                js("$('extensionsOpen').click()")
                until("document.querySelector('input[type=radio][value=skill]') || document.querySelector('.catalog-choices label:last-child input')")
                js("document.querySelector('.catalog-choices label:last-child input').click()")
                until("$('skillSearch')")
                js("$('skillSearch').value='find-skills';$('skillSearchForm').requestSubmit()")
                until("$('skillResults').innerText.includes('vercel-labs/skills')")
                js("Array.from($('skillResults').children).find(r=>r.textContent.includes('find-skills · vercel-labs/skills')).querySelector('button').click()")
                until("$('skillPreview') && $('skillPreview').textContent.includes('SKILL.md')")
                click("#skillPreview","确认安装")
                until("$('skillLibrary').textContent.includes('$find-skills')")
                click("#skillLibrary","全局启用")
                until("$('skillLibrary').textContent.includes('停用')")
                print("WebUI installed and enabled vercel-labs/skills/find-skills",flush=True)
                encoded = base64.b64encode(package.read_bytes()).decode()
                js("(()=>{const dt=new DataTransfer();dt.items.add(new File([Uint8Array.from(atob("+json.dumps(encoded)+"),c=>c.charCodeAt(0))],'project-docs.zip'));$('skillUpload').files=dt.files;$('skillUpload').dispatchEvent(new Event('change'))})()")
                until("$('skillPreview') && $('skillPreview').textContent.includes('ms-learn')")
                click("#skillPreview","确认安装")
                until("$('skillLibrary').textContent.includes('$project-docs')")
                js("Array.from($('skillLibrary').children).find(r=>r.textContent.includes('$project-docs')).querySelector('button').click()")
                until("Array.from($('skillLibrary').children).find(r=>r.textContent.includes('$project-docs')).innerText.includes('停用')")
                js("document.querySelector('.catalog-choices label:first-child input').click()")
                grant_search_tool(js,until,"ms-learn","microsoft_docs_search")
                print("WebUI imported plugin, discovered official MCP tools; search=ask and all others off",flush=True)
                js("$('openWebTools').click()")
                until("!$('webToolsDialog').hidden && !$('webToolsDialog').inert")
                assert js("$('webProvider').value==='bing'")
                js("$('webEnabled').checked=true;$('webSettings').requestSubmit()")
                until("$('webReport').textContent.includes('保存')")
                js("$('settingsBack').click()")
                task = "$project-docs 用 read_file 读取 README.md，再调用 ms-learn 的 microsoft_docs_search 查 Python unit testing。用 web_search 搜索 "+QUERY+"，用 web_read 打开搜索结果中的 Python 官方文档，结合项目给出有来源的中文回答。"
                def chat(prompt):
                    previous = js("state.turns.length")
                    js("$('question').value="+json.dumps(prompt)+";$('composer').requestSubmit()")
                    until(f"state.turns.length>{previous}")
                    approved = set()
                    retries = 0
                    end = time.monotonic()+270
                    while time.monotonic()<end:
                        card = js("state.turns.at(-1)?.events.find(e=>e.card)?.card")
                        if card and card["id"] not in approved:
                            assert card["kind"] in ("mcp","public_query")
                            print("Approved",card["kind"],flush=True)
                            js("document.querySelector('.approval-actions button').click()")
                            approved.add(card["id"])
                        last_status = js("state.turns.at(-1)?.status")
                        if last_status=="error" and retries<2 and js("Array.from($('chat').querySelectorAll('button')).some(b=>b.textContent==='重试')"):
                            print("Retrying recoverable turn:",js("state.turns.at(-1).detail"),flush=True)
                            retries += 1
                            click("#chat","重试")
                            time.sleep(.8)
                            continue
                        if last_status!="running":
                            break
                        time.sleep(.35)
                    turn = js("state.turns.at(-1)")
                    print("Activity:",[(e["tool"],e["status"],e.get("detail","")[:160]) for e in turn["events"]],turn["detail"],flush=True)
                    assert turn["status"]=="done" and turn["answer"]
                    return turn
                if configured:
                    # A user can direct a small local model one step at a time. All tool
                    # decisions and final prose come from the live model in the same chat.
                    turns = [chat("$project-docs 请调用 read_file，参数为 path='README.md', start=1, count=5。请按 README 说明项目的测试命令。")]
                    if "README.md#L1" not in turns[-1]["evidence"]:
                        turns.append(chat("请读取工作区根目录的 README.md。调用 read_file，唯一参数是 {\"path\":\"README.md\"}。"))
                    assert "README.md#L1" in turns[-1]["evidence"]
                    turns.append(chat("现在请调用此工作区已启用的 ms-learn / microsoft_docs_search 工具，query 使用 Python unit testing。只报告第一条结果的标题。"))
                    if not any(e.get("mcp_result") for e in turns[-1]["events"]):
                        turns.append(chat("请实际调用 Microsoft Learn MCP 的搜索工具，参数 {\"query\":\"Python unit testing\"}。请根据工具返回值作答。"))
                    assert any(e.get("mcp_result") for e in turns[-1]["events"])
                    turns.append(chat("请实际使用 web_search 搜索 "+QUERY+"，先仅列出 Python 官方文档的搜索摘要。"))
                    sources = next(e["web"]["sources"] for e in turns[-1]["events"] if e.get("web",{}).get("kind")=="snippet")
                    official = next(s["url"] for s in sources if s["url"].startswith("https://docs.python.org/") and "unittest" in s["url"])
                    turns.append(chat("请用 web_read 读取 "+official+" 。结合本话题的本地资料，分两项简短回答。第一项「项目命令」写 README 第 1 行规定的命令并附 [[README.md#L1]]。第二项「已读取正文」用一句话解释官方文档里的 TestCase 概念并附网页链接。"))
                else:
                    turns = [chat(task)]
                turn = turns[-1]
                events = [e for t in turns for e in t["events"] if e["status"]=="done"]
                assert any(e.get("mcp_result") for e in events)
                assert any("README.md#L1" in t["evidence"] for t in turns)
                assert {e["web"]["kind"] for e in events if e.get("web")} >= {"body","snippet"}
                body = next(e["web"]["sources"][0] for e in events if e.get("web",{}).get("kind")=="body")
                assert body["url"].startswith("https://docs.python.org/") and body["excerpt"]
                assert js("$('chat').textContent.includes('已读取正文') && $('chat').textContent.includes('仅取得搜索摘要')")
                if configured:
                    print("Real final answer:",turn["answer"][:900],flush=True)
                    assert "unittest discover" in turn["answer"] and "TestCase" in turn["answer"]
                    assert "README.md#L1" in turn["evidence"] and body["url"] in turn["answer"]
                print("Source:",body["url"],body["method"],"body excerpt chars:",len(body["excerpt"]),flush=True)
                print("MODEL:", "configured model" if configured else "scripted only",flush=True)
        finally:
            chrome.terminate()
            chrome.wait(timeout=20)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--configured-model",action="store_true")
    parser.add_argument("--package",type=Path)
    args = parser.parse_args()
    if args.package and not args.configured_model:
        parser.error("Packaged integration requires --configured-model.")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),args.configured_model,args.package)


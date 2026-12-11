import argparse
from contextlib import ExitStack
import json
import os
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    calls=[]
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages=body["messages"]
            names={t["function"]["name"] for t in body["tools"]}
            calls.append(names)
            if "edit_files" in names:
                assert "request_user_input" not in names
                prompt=messages[-1]["content"]
                assert '"confirmed_answers"' in prompt and '优先优化哪种阅读方式？' in prompt and '优先键盘操作' in prompt
                assert '桌面分栏' not in prompt
                reply={"content":"收到规划时的选择。"}
            else:
                assert "request_user_input" in names and "run_terminal" not in names
                if messages[-1]["role"]=="tool":
                    answer=json.loads(messages[-1]["content"])["answer"]
                    if answer=="先验证失败恢复":
                        self.send_error(503,"Model unavailable")
                        return
                    assert answer=="优先键盘操作"
                    reply={"content":"方案已整理。"}
                elif "先验证失败恢复" in messages[-1]["content"]:
                    assert "优先优化哪种阅读方式？" in messages[-1]["content"]
                    reply={"content":"已沿用上次的决定。"}
                else:
                    reply={"tool_calls":[{"id":"choice","type":"function","function":{"name":"request_user_input",
                           "arguments":json.dumps({"question":"优先优化哪种阅读方式？","options":["桌面分栏","手机单栏"]})}}]}
            raw=json.dumps({"choices":[{"message":{"role":"assistant",**reply}}]}).encode()
            self.send_response(200);self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(raw)));self.end_headers();self.wfile.write(raw)

    project=tmp/"project"
    project.mkdir()
    other=server.dispatch("new",{})
    tid=server.dispatch("new",dict(root=str(project)))
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as model, ExitStack() as cleanup:
        threading.Thread(target=model.serve_forever,daemon=True).start()
        cleanup.callback(model.shutdown)
        server.dispatch("settings",dict(provider="自定义",model="fixture",base=f"http://127.0.0.1:{model.server_port}/v1"))
        with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
            js=tab.js
            def ask():
                js("$('question').value='/plan 改进阅读界面';$('composer').requestSubmit()")
                wait(lambda:js("!!document.querySelector('.plan-question textarea') && !state.turns.at(-1).model_wait"))
                return js("(()=>{const t=state.turns.at(-1);return {topic:active,turn:t.id,epoch:state.topics.find(t=>t.id===active).epoch,token:t.events.at(-1).prompt_id}})()")
            args=ask()
            js("window.polls=0;window.actualFetch=fetch;window.fetch=(url,...rest)=>{if(url==='/api/state') polls++;return actualFetch(url,...rest)}")
            time.sleep(1.3)
            assert js("polls")<=1
            tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
            assert js("(()=>{const r=document.querySelector('.plan-question textarea').getBoundingClientRect();return r.left>=0 && r.right<=innerWidth})()")
            assert js("document.querySelector('.plan-question > button').disabled && $('showApprovals').textContent==='待回答 · 1'")
            js("$('question').value='下一轮草稿';$('question').dispatchEvent(new Event('input'));$('pendingAction').click()")
            assert js("document.activeElement.matches('.plan-question h3') && $('pendingAction').textContent==='去回答'")
            assert js("$('question').value==='下一轮草稿' && !document.querySelector('.plan-question textarea').value && !state.followup")
            assert js("$('pendingAction').getBoundingClientRect().right<=$('send').getBoundingClientRect().left")
            tab.call("Emulation.setDeviceMetricsOverride",width=320,height=790,deviceScaleFactor=1,mobile=True)
            assert js("$('title').closest('header').offsetHeight<=60 && $('access').offsetHeight<=44 && document.documentElement.scrollWidth<=innerWidth")
            tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
            assert js("api('approval',"+json.dumps(dict(topic=tid,id=args["token"],allow=True,paths=[]))+").then(()=>false,()=>true)")
            js("document.querySelector('.plan-choices button').click()")
            assert js("document.querySelector('.plan-question textarea').value")== "桌面分栏"
            js("const note=document.querySelector('.plan-question textarea');note.value='优先键盘操作';note.dispatchEvent(new Event('input'))")
            assert len(calls)==1
            tab.call("Page.reload")
            wait(lambda:js("document.querySelector('.plan-question textarea')?.value==='优先键盘操作'"))
            js(f"select({other})")
            assert js("!document.querySelector('.plan-question')")
            for wrong in (dict(topic=other),dict(epoch=args["epoch"]+1)):
                assert js("api('answer_plan_question',"+json.dumps({**args,**wrong,"text":"wrong"})+").then(()=>false,()=>true)")
            js("$('showApprovals').click();$('approvalTopics').querySelector('button').click()")
            wait(lambda:js("document.activeElement.matches('.plan-question h3')"))
            started=time.monotonic()
            js("document.querySelector('.plan-question > button').click()")
            wait(lambda:js("state.turns.at(-1).answer==='方案已整理。'"))
            assert js("$('pendingAction').hidden && $('question').value==='下一轮草稿'")
            assert time.monotonic()-started<4
            assert js("document.querySelector('.plan-question p').textContent")== "你的回答 · 优先键盘操作"
            assert js("api('answer_plan_question',"+json.dumps(dict(args,text="优先键盘操作"))+")")
            assert js("api('answer_plan_question',"+json.dumps(dict(args,text="另一个回答"))+").then(()=>false,()=>true)")
            assert len(calls)==2 and not list(project.iterdir())
            js("$('findTopic').click();if (!$('searchMessages').checked) $('searchMessages').click()")
            js("$('topicQuery').value='优先键盘操作';$('topicQuery').dispatchEvent(new Event('input'))")
            wait(lambda:js("$('topicMatches').querySelector('mark')?.textContent==='优先键盘操作'"))
            js("$('topicMatches').querySelector('button').click()")
            wait(lambda:js("document.activeElement.matches('.plan-question') && CSS.highlights.get('message-match')?.values().next().value.toString()==='优先键盘操作'"))
            js(f"$('question').value='/implement #{args['turn']}';$('composer').requestSubmit()")
            wait(lambda:js("state.turns.at(-1).answer==='收到规划时的选择。'"))
            args=ask()
            js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='停止本轮').click()")
            wait(lambda:js("state.turns.at(-1).status==='stopped' && !document.querySelector('.plan-question textarea')"))
            assert js("api('answer_plan_question',"+json.dumps(dict(args,text="迟到"))+").then(()=>false,()=>true)")
            assert len(calls)==4
            retry=ask()
            js("const pending=document.querySelector('.plan-question textarea');pending.value='先验证失败恢复';pending.dispatchEvent(new Event('input'));pending.closest('section').querySelector(':scope > button').click()")
            wait(lambda:js("state.turns.at(-1).status==='error'"))
            js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='重试').click()")
            wait(lambda:js("state.turns.at(-1).answer==='已沿用上次的决定。'"))
            assert js("state.turns.at(-1).id")==retry["turn"] and len(calls)==7
            assert js("state.turns.at(-1).events.filter(e=>e.tool==='request_user_input').map(e=>e.response)")==["先验证失败恢复"]
            ask()
            if not package:
                server.initialize()
        with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"reopened-chrome") as tab:
            js=tab.js
            js(f"select({tid})")
            wait(lambda:js("state.turns.at(-1).status==='error' && !document.querySelector('.plan-question textarea')"))
            assert js("state.turns.at(-1).events.at(-1).detail.includes('重启') && $('showApprovals').hidden")
            assert js("state.turns[0].events.find(e=>e.tool==='request_user_input').response")== "优先键盘操作"
    print("PASS read-only planner, custom answer, reload, scope, duplicate response, stop, interrupted recovery and no writes")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

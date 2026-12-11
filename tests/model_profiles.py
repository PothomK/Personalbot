import argparse
import json
import os
import tempfile
import threading
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    calls=[]
    sizes=[]
    release=threading.Event()
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt=body["messages"][-1]["content"]
            calls.append((self.path,body["model"],prompt))
            if prompt=="验证不支持的档位":
                assert body.get("reasoning_effort")=="max"
                raw=json.dumps({"error":{"param":"reasoning_effort","message":"fixture-private-diagnostic"}}).encode()
                self.send_response(400);self.send_header("Content-Length",str(len(raw)));self.end_headers()
                self.wfile.write(raw);return
            if body["model"]=="second":
                assert body.get("reasoning_effort")==("low" if prompt=="单独降低强度" else "high")
            else:
                assert "reasoning_effort" not in body
            sizes.append(len(json.dumps([body["tools"],body["messages"]],ensure_ascii=False,separators=(",",":")).encode()))
            if prompt=="等待切换":
                release.wait(15)
            message={"role":"assistant","content":body["model"]+" / "+prompt}
            if body["messages"][-1]["role"]=="user" and any(t["function"]["name"]=="local_probe" for t in body["tools"]):
                assert len(body["messages"])==1
                message={"role":"assistant","tool_calls":[{"id":"probe","type":"function",
                          "function":{"name":"local_probe","arguments":"{}"}}]}
            reply={"choices":[{"message":message}]}
            if body["model"] in ("first","third"):
                reply["usage"]=dict(prompt_tokens=13,completion_tokens=8)
            raw=json.dumps(reply).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.send_header("Content-Length",str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as model:
        threading.Thread(target=model.serve_forever,daemon=True).start()
        base=f"http://127.0.0.1:{model.server_port}"
        server.dispatch("settings",dict(provider="自定义",base=base+"/one",model="first"))
        try:
            with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
                js=tab.js
                def type_text(value):
                    js("$('question').value="+json.dumps(value)+";$('question').dispatchEvent(new Event('input'))")
                def choose(index):
                    js("$('plus').click();$('chooseModel').click()")
                    wait(lambda:js("$('modelChoices').querySelectorAll('button').length===2"))
                    js(f"$('modelChoices').querySelectorAll('button')[{index}].click()")
                    wait(lambda:js("!$('modelPicker').open"))
                original=js("active")
                js("$('openSettingsMenu').click();$('settings').click()")
                js("$('model').value='second';$('base').value="+json.dumps(base+"/two")+";$('vision').checked=true;$('reasoningEffort').value='high';$('saveProfile').click()")
                wait(lambda:js("$('profileList').textContent.includes('second') && !$('saveProfile').disabled"))
                assert js("state.settings.model")== "first"
                js("[...$('profileList').querySelectorAll('button')].find(b=>b.textContent==='测试连接').click()")
                wait(lambda:js("$('profileList').querySelector('output').textContent.includes('工具调用往返成功')"))
                assert len(calls)==2 and all(route=="/two/chat/completions" and name=="second" for route,name,_ in calls)
                assert js("state.settings.model==='first' && state.connection.config.model==='first' && !state.turns.length")
                assert js("$('contextUsage').hidden")
                js("$('settingsBack').click()"); type_text("给第二个模型")
                choose(1)
                wait(lambda:js("state.connection.config.model==='second' && state.connection.config.vision"))
                assert js("$('question').value")=="给第二个模型"
                js("$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.answer==='second / 给第二个模型'"))
                assert calls[2:]==[("/two/chat/completions","second","给第二个模型")]
                meter=js("state.context_usage")
                assert meter["used"]==sizes[-1] and meter["turn"]==js("state.turns.at(-1).id")
                assert js("$('contextUsage').textContent")==f"上下文 {100*meter['used']//meter['budget']}%"
                tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
                assert js("!!$('contextUsage').getClientRects().length && $('contextUsage').getBoundingClientRect().right<=$('send').getBoundingClientRect().left")
                js("$('contextUsage').click()")
                wait(lambda:js("$('chatStatusBody').textContent.includes('模型接口未返回 token 计数')"))
                assert js("$('chatStatusBody').textContent.includes('推理强度high')")
                assert js("$('chatStatusBody').querySelector('meter').value")==sizes[-1]
                js("$('chatStatus').close()")
                tab.call("Emulation.clearDeviceMetricsOverride")
                tab.call("Page.reload")
                wait(lambda:js("typeof state!=='undefined' && state?.connection?.config.model==='second'"))
                def effort(choice):
                    js("$('topicModel').click()")
                    wait(lambda:js("!$('topicEffortLabel').hidden"))
                    js("$('topicEffort').value="+json.dumps(choice)+";$('topicEffort').dispatchEvent(new Event('change'))")
                    wait(lambda:js("!$('modelPicker').open"))
                effort("low")
                wait(lambda:js("state.connection.effort_choice==='low' && $('contextUsage').hidden"))
                type_text("单独降低强度");js("$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.answer==='second / 单独降低强度'"))
                tab.call("Page.reload")
                wait(lambda:js("typeof state!=='undefined' && state?.connection?.config.reasoning_effort==='low'"))
                effort("max")
                wait(lambda:js("state.connection.effort_choice==='max'"))
                type_text("验证不支持的档位");js("$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.status==='error'"))
                assert js("state.turns.at(-1).detail.includes('服务商默认') && !state.turns.at(-1).detail.includes('fixture-private')")
                assert sum(prompt=="验证不支持的档位" for _,_,prompt in calls)==1
                effort("inherit")
                wait(lambda:js("state.connection.effort_choice===null && state.connection.config.reasoning_effort==='high'"))
                second=server.dispatch("new",{})
                js("select("+str(second)+")")
                assert js("state.connection.profile===null && state.connection.config.model==='first'")
                assert js("$('contextUsage').hidden")
                type_text("走默认连接");js("$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.answer==='first / 走默认连接'"))
                js("select("+str(original)+")")
                type_text("先不要发出")
                current=js("state.connection")
                server.dispatch("select_model",dict(topic=original,epoch=0,previous=current["stamp"],profile=None))
                count=len(calls)
                js("$('composer').requestSubmit()")
                wait(lambda:js("$('notice').textContent.includes('模型连接已变化')"))
                assert len(calls)==count and js("$('question').value")=="先不要发出"
                assert js("$('contextUsage').hidden")
                choose(1)
                wait(lambda:js("state.connection.config.model==='second'"))
                type_text("等待切换");js("$('composer').requestSubmit()")
                wait(lambda:js("!!state.turns.at(-1)?.model_wait"))
                try:
                    server.dispatch("select_model",dict(topic=original,epoch=0,previous=current["stamp"],profile=None))
                except server.Notice as exc:
                    assert "本轮结束" in str(exc)
                else:
                    raise AssertionError("changed model during a waiting turn")
                type_text("排队仍用第二个")
                tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
                assert js("""!$('contextUsage').getClientRects().length && !!$('steerWait').getClientRects().length &&
                    document.documentElement.scrollWidth<=innerWidth""")
                tab.call("Emulation.clearDeviceMetricsOverride")
                js("$('send').click()")
                wait(lambda:js("!!state.followup"))
                server.dispatch("settings",dict(provider="自定义",base=base+"/three",model="third"))
                release.set()
                wait(lambda:js("state.turns.at(-1)?.answer==='second / 排队仍用第二个'"))
                assert calls[-1]==("/two/chat/completions","second","排队仍用第二个")
                server.dispatch("archive",dict(topic=original,archived=True,epoch=0))
                js(f"select({second})")
                js("$('openSettingsMenu').click();$('settings').click()")
                wait(lambda:js("$('profileList').querySelector('.profile-usage summary')?.textContent==='1 个对话使用此模型'"))
                js("$('profileList').querySelector('.profile-usage summary').click()")
                wait(lambda:js("$('profileList').querySelector('.profile-usage button')?.textContent.includes('已归档')"))
                js("$('profileList').querySelector('.profile-usage button').click()")
                wait(lambda:js(f"active==={original} && $('settingsPage').hidden && !$('restore').hidden"))
                js("$('restore').click()")
                wait(lambda:js("$('restore').hidden"))
                choose(0)
                wait(lambda:js("state.connection.config.model==='third'"))
                type_text("汇总对话用量");js("$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.answer==='third / 汇总对话用量'"))
                tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
                js("$('contextUsage').click()")
                wait(lambda:js("!!document.querySelector('.usage-summary details')"))
                js("document.querySelector('.usage-summary summary').click()")
                assert js("document.querySelector('.usage-summary strong').textContent")== "输入 13，输出 8 token"
                assert js("[...document.querySelectorAll('.usage-summary dt')].map(e=>e.textContent)")==["third","second"]
                assert js("document.querySelector('.usage-summary dd:last-child').textContent.includes('用量未知')")
                assert js("$('chatStatus').scrollWidth<=$('chatStatus').clientWidth")
                js("$('chatStatus').scrollTop=$('chatStatus').scrollHeight")
                assert js("$('chatStatus').querySelector('header').getBoundingClientRect().top>=$('chatStatus').getBoundingClientRect().top")
                summary=server.dispatch("chat_status",dict(topic=original))["usage_summary"]
                assert summary["reported"]==1 and summary["calls"]==5 and summary["turns"]==5,summary
                js("$('chatStatus').close()")
                tab.call("Emulation.clearDeviceMetricsOverride")
                js("$('openSettingsMenu').click();$('settings').click()")
                wait(lambda:js("!!$('profileList').querySelector('button')"))
                wait(lambda:js("!$('profileList').querySelector('.profile-usage')"))
                js("[...$('profileList').querySelectorAll('button')].find(b=>b.textContent==='移除').click()")
                wait(lambda:js("$('profilePanel').hidden && !$('profileList').childElementCount"))
                assert server.dispatch("model_profiles",{})==[]
        finally:
            release.set();model.shutdown()
    print("PASS two actual HTTP model routes, per-topic selection, draft on stale send, in-flight and queued routing, reload and removal")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),parser.parse_args().package)

import io
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import time
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def packet(delta, finish=None):
    choice = {"index":0,"delta":delta,"finish_reason":finish}
    return ("data: " + json.dumps({"choices":[choice]}) + "\n\n").encode()


def exercise(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import provider
    import server

    split=packet({"content":"进度 \ud83d"})+packet({"content":"\udc4b 好"},"stop")
    seen=[]
    joined=provider._stream_message(io.BytesIO(split),"",seen.append)
    assert seen[0]=="进度 " and joined["content"]=="进度 👋 好"
    assert not any(0xd800<=ord(ch)<=0xdfff for part in seen for ch in part)
    assert provider.CompletionMessage({"content":"孤立\ud800字符"},None)["content"]=="孤立�字符"
    for count,expected in ((0,0),(2,2),(5,None),(-1,None),(True,None),(None,None)):
        usage=dict(prompt_tokens=7,completion_tokens=4,completion_tokens_details={"reasoning_tokens":count})
        assert provider.CompletionMessage({"content":"答复"},usage).reasoning_tokens==expected
    assert provider._partial_text(["开头 fixture-\ud83d"],"fixture-👋")=="开头 "
    assert provider._partial_text(["开头 fixture-\ud83d","\udc4b"],"fixture-👋")=="开头 [redacted]"
    split_args=packet({"tool_calls":[{"index":0,"id":"c1","function":{"name":"read_file","arguments":'{"path":"\ud83d'}}]})
    split_args+=packet({"tool_calls":[{"index":0,"function":{"arguments":'\udc4b.txt"}'}}]},"tool_calls")
    assert json.loads(provider._stream_message(io.BytesIO(split_args),"",None)["tool_calls"][0]["function"]["arguments"])=={"path":"👋.txt"}
    fragments = [
        {"index":0,"id":"tool1","function":{"name":"read_","arguments":"{"}},
        {"index":0,"function":{"name":"file","arguments":'"path":"a"}'}},
    ]
    raw = b"".join(packet({"tool_calls":[part]}) for part in fragments)
    try:
        provider._stream_message(io.BytesIO(raw),"",None)
    except provider.Notice:
        pass
    else:
        raise AssertionError("accepted an incomplete tool call")
    message = provider._stream_message(io.BytesIO(raw+packet({},"tool_calls")), "", None)
    assert message["tool_calls"] == [{"id":"tool1","type":"function","function":{"name":"read_file","arguments":'{"path":"a"}'}}]
    good={"id":"write1","type":"function","function":{"name":"edit_files","arguments":json.dumps(
        {"operations":[{"op":"write","path":"result.txt","text":"ok"}]})}}
    invalid=[dict(good),{"id":"missing"},dict(good,id="second",type="unknown"),
             dict(good,id="second",function={"name":"read_file","arguments":"[1]"})]
    invalid.append(dict(good,id="second",function={"name":"read_file","arguments":json.dumps({"path":"\ud800"})}))
    for bad in invalid:
        try:
            provider.CompletionMessage({"tool_calls":[good,bad]},None,"tool_calls")
        except provider.Notice as exc:
            assert "本批工具未执行" in str(exc)
        else:
            raise AssertionError("accepted malformed tool batch")
    partial=provider._stream_message(io.BytesIO(packet({"content":"第一段"},"length")),"",None)
    assert partial.incomplete and partial["content"]=="第一段"
    cut=packet({"content":"收到的文字 fixture-se"})+b'data: {"choices":['
    partial=provider._stream_message(io.BytesIO(cut),"fixture-secret",None)
    assert partial["content"]=="收到的文字 " and "连接中断" in partial.partial_detail
    for finish in ("length","content_filter"):
        try:
            provider._stream_message(io.BytesIO(raw+packet({},finish)),"",None)
        except provider.Notice:
            pass
        else:
            raise AssertionError("accepted a stopped tool response")
    release = threading.Event()
    advance = threading.Event()
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            prompt=body["messages"][-1]["content"]
            if prompt=="演示增量回复": assert body.get("stream_options")=={"include_usage":True}
            if not body.get("stream"): assert "stream_options" not in body
            if prompt=="限流测试":
                self.send_response(429)
                self.send_header("Retry-After","12")
                self.end_headers()
                self.wfile.write(b'fixture-private-server-message')
                return
            if prompt=="上下文超限" or prompt=="可选用量" and body.get("stream_options"):
                error={"message":"fixture-private-server-message"}
                if prompt=="上下文超限":
                    error["code"]="context_length_exceeded"
                else:
                    error["param"]="stream_options.include_usage"
                self.send_response(422)
                self.end_headers()
                self.wfile.write(json.dumps({"error":error}).encode())
                return
            self.send_response(200)
            if prompt in ("分段字符","可选用量") and body.get("stream"):
                self.send_header("Content-Type","text/event-stream")
                self.end_headers()
                self.wfile.write(split)
                return
            if prompt in ("畸形工具批次","字符异常批次","正确工具批次"):
                calls=[good]
                if prompt=="畸形工具批次":
                    calls.append(dict(good,id="second",function={"name":"read_file","arguments":"fixture-private-invalid"}))
                if prompt=="字符异常批次":
                    calls.append(invalid[-1])
                if body.get("stream"):
                    self.send_header("Content-Type","text/event-stream")
                    self.end_headers()
                    self.wfile.write(packet({"tool_calls":[dict(call,index=i) for i,call in enumerate(calls)]},"tool_calls"))
                else:
                    self.send_header("Content-Type","application/json")
                    self.end_headers()
                    self.wfile.write(json.dumps({"choices":[{"message":{"role":"assistant","tool_calls":calls},
                                                            "finish_reason":"tool_calls"}]}).encode())
                return
            if not body.get("stream"):
                self.send_header("Content-Type","application/json")
                self.end_headers()
                prompt=body["messages"][-1]["content"]
                answer,reason=("未写完的方案","length") if prompt=="/plan 限长方案" else ("普通响应","stop")
                if "中断处继续" in prompt:
                    assert prompt.startswith("/plan ") and "未写完的方案" in str(body["messages"][:-1])
                    assert "edit_files" not in {t["function"]["name"] for t in body["tools"]}
                    answer="已补全方案"
                self.wfile.write(json.dumps({"choices":[{"finish_reason":reason,"message":{"role":"assistant","content":answer}}],
                    "usage":{"prompt_tokens":12,"completion_tokens":4}}).encode())
                return
            self.send_header("Content-Type","text/event-stream; charset=utf-8")
            self.end_headers()
            if prompt=="中断测试":
                self.wfile.write(cut)
                return
            if prompt=="工具中断测试":
                self.wfile.write(packet({"content":"收到工具预告"})+raw)
                return
            if body.get("tools",[{}])[0].get("function",{}).get("name") == "local_probe":
                if body["messages"][-1]["role"] == "tool":
                    self.wfile.write(packet({"content":body["messages"][-1]["content"]},"stop"))
                else:
                    self.wfile.write(packet({"tool_calls":[{"index":0,"id":"test","function":{
                        "name":"local_probe","arguments":"{}"}}]},"tool_calls"))
                return
            self.wfile.write(packet({"content":"## 进度\n\n正在读取 fixture-se"}))
            self.wfile.flush()
            assert advance.wait(15)
            time.sleep(.28)
            self.wfile.write(packet({"content":"cret。\n\n[资料](https://example.org)\n\n"}))
            self.wfile.flush()
            assert release.wait(15)
            self.wfile.write(packet({"content":"**完成**。"}))
            self.wfile.write(packet({},"stop")+b'data: {"choices":[],"usage":{"prompt_tokens":113,"completion_tokens":7,"completion_tokens_details":{"reasoning_tokens":3}}}\n\ndata: [DONE]\n\n')
    server.initialize()
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as model:
        threading.Thread(target=model.serve_forever,daemon=True).start()
        server.dispatch("settings",{"provider":"自定义","base":f"http://127.0.0.1:{model.server_port}/v1","model":"fixture","stream":True})
        with patch.object(provider,"key",return_value="fixture-secret"), open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
            try:
                tab.js("$('openSettingsMenu').click(); $('settings').click()")
                assert tab.js("$('streamReply').checked")
                assert tab.js("!$('streamUsageLabel').hidden && !$('streamUsage').checked")
                tab.js("$('streamUsage').click()")
                assert tab.js("$('chatBudget').value==='32000'")
                tab.js("$('chatBudget').value='64000'")
                tab.js("$('test').click()")
                wait(lambda:tab.js("$('testResult').textContent === '工具调用往返成功'"))
                tab.js("$('settingsBack').click()")
                tab.js("$('question').value='演示增量回复'; $('composer').requestSubmit()")
                wait(lambda:tab.js("!!document.querySelector('.stream-preview')"))
                assert tab.js("document.querySelector('.stream-preview p').textContent") == "正在读取 "
                tab.js("window.previewHeading=document.querySelector('.stream-preview h2')")
                advance.set()
                wait(lambda:tab.js("document.querySelector('.stream-preview').textContent.includes('资料')"))
                assert tab.js("previewHeading===document.querySelector('.stream-preview h2') && !document.querySelector('.stream-preview a')")
                assert tab.js("state.turns.at(-1).answer") == ""
            finally:
                advance.set()
                release.set()
            wait(lambda:tab.js("state.turns.at(-1).status === 'done'"))
            assert tab.js("document.querySelector('.markdown-answer strong').textContent") == "完成"
            assert tab.js("state.turns.at(-1).answer") == "## 进度\n\n正在读取 [redacted]。\n\n[资料](https://example.org)\n\n**完成**。"
            assert tab.js("document.querySelector('.markdown-answer a').hostname==='example.org'")
            assert tab.js("!document.querySelector('.stream-preview')")
            tab.js("$('question').value='/status'; $('composer').requestSubmit()")
            wait(lambda:tab.js("$('chatStatus').open && $('chatStatusBody').textContent.includes('输入 113，输出 7')"))
            assert tab.js("state.turns.length===1 && $('chatStatusBody').textContent.includes('1/1')")
            first_info=server.dispatch("chat_status",dict(topic=tab.js("active")))
            assert first_info["chat_budget"]==first_info["usage"]["budget"]==64000
            assert first_info["usage"]["reasoning_tokens"]==3 and first_info["usage"]["reasoning_reported"]==1
            assert tab.js("$('chatStatusBody').textContent.includes('输出中用于推理3 token')")
            tab.js("$('chatStatus').close()")
            server.dispatch("settings",{"provider":"自定义","base":f"http://127.0.0.1:{model.server_port}/v1","model":"fixture"})
            changed=server.dispatch("chat_status",dict(topic=tab.js("active")))
            assert changed["chat_budget"]==32000 and changed["usage"]["budget"]==64000
            tab.js("$('question').value='普通调用'; $('composer').requestSubmit()")
            wait(lambda:tab.js("state.turns.at(-1).answer==='普通响应'"))
            tab.js("$('plus').click(); $('showChatStatus').click()")
            wait(lambda:tab.js("$('chatStatusBody').textContent.includes('输入 12，输出 4')"))
            assert tab.js("$('chatStatusBody').textContent.includes('2 轮') && !$('chatStatusBody').textContent.includes('fixture-secret')")
            assert tab.js("document.querySelector('.usage-summary strong').textContent==='输入 125，输出 11 token'")
            assert tab.js("document.querySelector('.usage-summary').textContent.includes('3 个推理 token，来自 1 次调用')")
            tab.js("$('chatStatus').close(); $('question').value='/plan 限长方案'; $('composer').requestSubmit()")
            wait(lambda:tab.js("state.turns.at(-1).status==='partial' && state.turns.at(-1).answer==='未写完的方案'"))
            tab.js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='续写回复').click()")
            assert tab.js("state.turns.length===3 && $('question').value.startsWith('/plan ')")
            tab.js("$('composer').requestSubmit()")
            wait(lambda:tab.js("state.turns.at(-1).answer==='已补全方案'"))
            server.dispatch("settings",{"provider":"自定义","base":f"http://127.0.0.1:{model.server_port}/v1","model":"fixture","stream":True})
            def submit(text):
                previous=tab.js("state.turns.at(-1)?.id || 0")
                tab.js("$('question').value="+json.dumps(text)+"; $('composer').requestSubmit()")
                wait(lambda:tab.js("state.turns.at(-1)?.id>"+str(previous)+" && state.turns.at(-1).question==="+json.dumps(text)+" && state.turns.at(-1).status!=='running'"))
                return tab.js("state.turns.at(-1)")
            interrupted=submit("中断测试")
            assert interrupted["status"]=="partial" and interrupted["answer"]=="收到的文字 " and "连接中断" in interrupted["detail"]
            assert submit("分段字符")["answer"]=="进度 👋 好"
            tool_turn=submit("工具中断测试")
            assert tool_turn["status"]=="error" and not tool_turn["answer"] and "未完整结束" in tool_turn["detail"]
            assert not any(ev["tool"]=="read_file" for ev in tool_turn["events"])
            throttled=submit("限流测试")
            assert throttled["status"]=="error" and "12 秒" in throttled["detail"] and "fixture" not in throttled["detail"]
            limited=submit("上下文超限")
            assert limited["status"]=="error" and "对话上下文预算" in limited["detail"] and "fixture" not in limited["detail"]
            cfg=dict(provider="自定义",base=f"http://127.0.0.1:{model.server_port}/v1",model="fixture",stream=True)
            server.dispatch("settings",dict(cfg,stream_usage=True))
            unsupported=submit("可选用量")
            assert unsupported["status"]=="error" and "请求流式 token 用量" in unsupported["detail"] and "fixture" not in unsupported["detail"]
            server.dispatch("settings",cfg)
            tab.js("refresh(active)")
            tab.js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='重试').click()")
            wait(lambda:tab.js("state.turns.at(-1).answer==='进度 👋 好' && state.turns.at(-1).status==='done'"))
            assert tab.js("state.turns.at(-1).id")==unsupported["id"]
            project=tmp/"project"
            project.mkdir()
            tid=server.dispatch("new",dict(root=str(project)))
            server.dispatch("access",dict(topic=tid,access="write"))
            tab.js("select("+json.dumps(tid)+")")
            wait(lambda:tab.js("active")==tid)
            for streaming in (True,False):
                server.dispatch("settings",dict(provider="自定义",base=f"http://127.0.0.1:{model.server_port}/v1",model="fixture",stream=streaming))
                turn=submit("畸形工具批次")
                assert turn["status"]=="error" and "本批工具未执行" in turn["detail"] and "fixture" not in turn["detail"]
                assert not turn["events"] and not (project/"result.txt").exists()
                turn=submit("字符异常批次")
                assert turn["status"]=="error" and "本批工具未执行" in turn["detail"]
                assert not turn["events"] and not (project/"result.txt").exists()
            assert submit("正确工具批次")["status"]=="done" and (project/"result.txt").read_text()=="ok"
        model.shutdown()
    print("PASS local SSE preview, secret masking, Markdown, recoverable text interruption, rejected incomplete tools and HTTP rate-limit feedback")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

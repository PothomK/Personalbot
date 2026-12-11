import argparse
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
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
    assert server.provider.retry_delay(" 120 ")==120
    for raw in ("","0","-1","1.5","86401","bad","9"*5000,formatdate(time.time()-5,usegmt=True)):
        assert server.provider.retry_delay(raw) is None
    requests=[]
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            data=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt=data["messages"][-1]["content"]
            requests.append((data["model"],prompt))
            if data["model"]=="second" and prompt=="限流":
                body=json.dumps(dict(choices=[dict(message=dict(role="assistant",content="完成"))])).encode()
                self.send_response(200)
                self.send_header("Content-Type","application/json")
            else:
                body=b"private upstream detail"
                self.send_response(503 if prompt=="维护" else 429)
                self.send_header("Retry-After",{"限流":"45","维护":formatdate(time.time()+3,usegmt=True)}.get(prompt,"later"))
            self.send_header("Content-Length",str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        cfg=dict(provider="自定义",base=f"http://127.0.0.1:{http.server_port}/v1",model="first")
        server.dispatch("settings",cfg)
        server.dispatch("save_model_profile",dict(cfg,model="second"))
        with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
            js=tab.js
            tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
            def send(text):
                js("$('question').value="+json.dumps(text)+";$('composer').requestSubmit()")
                wait(lambda:js("state.turns.at(-1)?.question==="+json.dumps(text)+" && state.turns.at(-1).status==='error'"))
                assert js("!$('chat').textContent.includes('private upstream detail')")
            send("限流")
            turn=js("state.turns.at(-1)")
            assert "429" in turn["detail"] and turn["retry_at"]>time.time()
            when=js("document.querySelector('.retry-actions time').dateTime")
            tab.call("Page.reload")
            wait(lambda:js("!!document.querySelector('.retry-actions time')"))
            assert js("document.querySelector('.retry-actions time').dateTime")==when
            js("$('question').value='!保留草稿';$('question').dispatchEvent(new Event('input'))")
            js("document.querySelector('.retry-actions button:nth-child(2)').click()")
            wait(lambda:js("$('modelChoices').childElementCount===2"))
            js("$('modelChoices').lastElementChild.click()")
            wait(lambda:js("state.connection.config.model==='second' && !$('modelPicker').open"))
            js("""window.nativeApi=api;api=async(name,args)=>{
                if(name==='chat') window.retryArgs=args;
                return nativeApi(name,args);
            };let retry=document.querySelector('.retry-actions button');retry.click();retry.click()""")
            wait(lambda:js("state.turns.at(-1)?.status==='done'"))
            assert js("state.turns.length===1 && !state.turns[0].retry_at && !document.querySelector('.retry-actions')")
            assert js("retryArgs.model_stamp===state.connection.stamp && retryArgs.text==='' && $('question').value==='!保留草稿'")
            assert requests==[("first","限流"),("second","限流")]
            send("维护")
            assert js("state.turns.at(-1).detail.includes('503') && !!document.querySelector('.retry-actions time')")
            wait(lambda:js("!document.querySelector('.retry-actions time')"))
            assert len(requests)==3 and js("state.turns.at(-1).status==='error' && !document.querySelector('.retry-actions button').disabled")
            send("不明确的时间")
            assert js("!state.turns.at(-1).retry_at && !document.querySelector('.retry-actions time')")
        http.shutdown()
    print("PASS numeric and dated retry hints, reload, model switch, single retry, draft preservation and timer expiry")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

import argparse
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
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
    other=server.dispatch("new",{})
    tid=server.dispatch("new",{})
    legacy=dict(model="old-model",calls=1,reported=0,budget=32000,last_bytes=16000)
    with server.db() as c:
        c.execute("insert into turns(topic,question,status,answer,usage) values(?,'早期问题','done','早期回复',?)",
                  (tid,json.dumps(legacy)))
        c.execute("insert into turns(topic,question,status,started_at) values(?,'执行中断','running',?)",(tid,time.time()-86400))
    server.initialize()
    release=threading.Event()
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            request=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert request["reasoning_effort"]=="high"
            if not release.wait(25):
                return
            usage=dict(prompt_tokens=103,completion_tokens=42,completion_tokens_details=dict(reasoning_tokens=12))
            raw=json.dumps(dict(choices=[dict(message=dict(role="assistant",content="处理结束"))],usage=usage)).encode()
            self.send_response(200)
            self.send_header("Content-Type","application/json")
            self.end_headers()
            self.wfile.write(raw)
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as model:
        threading.Thread(target=model.serve_forever,daemon=True).start()
        server.dispatch("settings",dict(provider="自定义",base=f"http://127.0.0.1:{model.server_port}/v1",
                                       model="recorded-model",reasoning_effort="high"))
        try:
            with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
                js=tab.js
                tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
                def open_details(index):
                    js(f"document.querySelectorAll('.turn-status')[{index}].click()")
                    wait(lambda:js("$('chatStatus').open && !!$('chatStatusBody').querySelector('dl')"))
                    return js("$('chatStatusBody').textContent")
                old=open_details(0)
                assert "old-model" in old and "50%" in old and "开始时间" not in old and "总用时" not in old
                js("$('chatStatus').close()")
                failed=open_details(1)
                assert "开始时间" in failed and "失败" in failed and "总用时" not in failed
                js("$('chatStatus').close();$('question').value='测试计时。'.repeat(180);$('composer').requestSubmit()")
                wait(lambda:js("!!state.turns.at(-1).model_wait && !!document.querySelector('.long-question')"))
                js("document.querySelector('.long-question').open=true;window.stopControl=document.querySelector('.turn-elapsed + button')")
                wait(lambda:js("document.querySelector('.turn-elapsed')?.textContent.includes('已用')"))
                assert js("stopControl.isConnected")
                release.set()
                wait(lambda:js("state.turns.at(-1).status==='done' && !!document.querySelector('.long-question[open]')"))
                turn=js("state.turns.at(-1)")
                assert turn["finished_at"]-turn["started_at"]>=.9
                for topic,started in [(other,turn["started_at"]),(tid,turn["started_at"]-1)]:
                    args=dict(topic=topic,turn=turn["id"],started_at=started)
                    assert js("api('turn_status',"+json.dumps(args)+").then(()=>false,()=>true)")
                js("api('settings',{...state.settings,model:'later-model',reasoning_effort:'low'})")
                tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
                tab.call("Page.reload")
                wait(lambda:js("document.querySelectorAll('.turn-status').length===3"))
                text=open_details(2)
                assert all(word in text for word in ("总用时","recorded-model","high","103","42","12 token","1/1")),text
                assert "later-model" not in text and js("$('chatStatus').scrollWidth<=$('chatStatus').clientWidth")
                js("$('chatStatus').close();openChatStatus()")
                wait(lambda:js("$('chatStatusTitle').textContent==='会话状态' && $('chatStatusBody').textContent.includes('later-model')"))
                assert js("elapsedTime(0,3662)==='1 小时 1 分' && elapsedTime(20,82)==='1 分 2 秒'")
        finally:
            release.set()
            model.shutdown()
    print("PASS live elapsed time, stable stop control, interrupted and legacy records, historical model, effort, usage and mobile status")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

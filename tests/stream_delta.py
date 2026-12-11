import argparse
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
from stream_reply import packet


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    full="这是本机流式样本 👋。 "*2500
    advance,rewrite,finish=(threading.Event() for _ in range(3))
    class Model(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            assert body["stream"] and self.path=="/v1/chat/completions"
            self.send_response(200)
            self.send_header("Content-Type","text/event-stream")
            self.end_headers()
            self.wfile.write(packet({"content":full+"\ud83d"}));self.wfile.flush()
            for barrier,part in ((advance,"\udc4bhttps://example.org/?access_token=fixture-hidden-value"),
                                 (rewrite," 继续。"),(finish," 完成。")):
                if not barrier.wait(18):
                    return
                time.sleep(.3)
                self.wfile.write(packet({"content":part}));self.wfile.flush()
            self.wfile.write(packet({},"stop"))
    with ThreadingHTTPServer(("127.0.0.1",0),Model) as model:
        threading.Thread(target=model.serve_forever,daemon=True).start()
        server.dispatch("settings",dict(provider="自定义",base=f"http://127.0.0.1:{model.server_port}/v1",model="fixture",stream=True))
        try:
            with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
                js=tab.js
                js("$('question').value='读取长回复';$('composer').requestSubmit()")
                wait(lambda:js("!!state.turns.at(-1)?.preview_cursor"))
                assert js("state.turns.at(-1).preview_text.length")>len(full)
                js("""window.previewArgs=known=>({topic:active,from_turn:state.turns.at(-1).id,
                    read_marks:true,known_catalog:state.catalog_stamp,known_preview:known});
                    window.readPreview=known=>api('state',previewArgs(known));
                    window.cursor=state.turns.at(-1).preview_cursor;
                    window.responseBytes=async known=>{
                      const reply=await fetch('/api/state',{method:'POST',body:JSON.stringify(previewArgs(known)),
                        headers:{'Content-Type':'application/json','X-Personalbot':'1','X-Personalbot-Session':await browserSession}});
                      if(!reply.ok) throw Error('state request failed');
                      return (await reply.arrayBuffer()).byteLength;
                    }""")
                cold,stable=js("Promise.all([responseBytes(null),responseBytes(cursor)])")
                assert stable<cold//20,(cold,stable)
                advance.set()
                wait(lambda:js("state.turns.at(-1)?.preview_text?.endsWith('…')"))
                assert js("readPreview(cursor).then(s=>s.turns[0].preview_append)")== "👋…"
                js("window.beforeRewrite=state.turns.at(-1).preview_cursor")
                rewrite.set()
                wait(lambda:js("state.turns.at(-1)?.preview_text?.endsWith('继续。')"))
                assert js("readPreview(beforeRewrite).then(s=>!('preview_append' in s.turns[0]) && s.turns[0].preview_text.endsWith('继续。') && !JSON.stringify(s).includes('fixture-hidden-value'))")
                assert js("!document.querySelector('.stream-preview').textContent.includes('fixture-hidden-value')")
                finish.set()
                wait(lambda:js("state.turns.at(-1)?.status==='done'"))
                assert js("state.turns.at(-1).answer.endsWith('完成。') && !('preview_cursor' in state.turns.at(-1))")
                js("""window.knownAnswer={...previewArgs(null),known_tail:state.tail_stamp,defer_diffs:true};
                    window.savedAnswer=state.turns.at(-1);window.savedNode=document.querySelector('.markdown-answer');""")
                assert js("api('state',knownAnswer).then(s=>s.turns[0].status==='done' && !('answer' in s.turns[0]) && !('events' in s.turns[0]))")
                assert js("api('state',{...knownAnswer,defer_diffs:false}).then(s=>s.turns[0].answer===savedAnswer.answer)")
                js("refresh(active,undefined,true)")
                assert js("state.turns.at(-1)===savedAnswer && savedNode.isConnected")
                with server.db() as c:
                    c.execute("update turns set answer=? where id=?",("等长替换后的正文",js("savedAnswer.id")))
                js("refresh(active,undefined,true)")
                assert js("state.turns.at(-1).answer==='等长替换后的正文' && document.querySelector('.markdown-answer').textContent.includes('等长替换')")
                js("window.secondStamp=state.tail_stamp")
                with server.db() as c:
                    c.execute("update turns set answer=? where id=?",("再次替换后的正文",js("savedAnswer.id")))
                js("refresh(active,undefined,true)")
                assert js("state.tail_stamp!==secondStamp && state.turns.at(-1).answer==='再次替换后的正文'")
                print(f"PASS live UTF-8 SSE state {cold} -> {stable} bytes, Unicode append, masked URL replacement and final answer")
        finally:
            advance.set();rewrite.set();finish.set();model.shutdown()


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

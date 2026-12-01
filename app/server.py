import argparse
import ctypes
import json
import msvcrt
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import agent
import provider
from project import Notice, lines, root_path
from storage import DATA, db, initialize, new_topic, settings, state, topic

WEB = Path(__file__).parent / "web"
def dispatch(name, a):
    tid = a.get("topic")
    if name == "state":
        return dict(state(tid), presets=provider.PRESETS)
    if name == "preview":
        with db() as c:
            root = topic(c,tid)["root"]
        start = max(1,a["line"]-12)
        data = lines(root,a["path"],start,27)
        if len(data["lines"])<=a["line"]-start:
            raise Notice("磁盘上的文件已变化，引用行不存在。")
        return data
    if name == "test":
        with db() as c:
            cfg = settings(c)
        if not cfg:
            raise Notice("请先保存模型配置。")
        return provider.probe(cfg)
    with db() as c:
        c.execute("begin immediate")
        if name == "settings":
            cfg = provider.config(a["provider"],a["base"],a["model"])
            if a.get("key"):
                provider.put_key(cfg["credential"],a["key"])
            c.execute("insert or replace into settings values('model',?)",(json.dumps(cfg),))
        elif name == "new":
            root = root_path(a["root"]) if a.get("root") else None
            return new_topic(c,root)
        elif name == "select":
            topic(c,tid)
            c.execute("update topics set touched=? where id=?", (time.time_ns(),tid))
        elif name == "attach":
            root = root_path(a["root"])
            old = topic(c,tid)["root"]
            if old and os.path.normcase(old)!=os.path.normcase(root):
                return new_topic(c,root)
            c.execute("update topics set root=?,touched=? where id=?", (root,time.time_ns(),tid))
            return tid
        elif name == "chat":
            agent.start(c,tid,a.get("text","").strip(),a.get("retry"))
        elif name == "preference":
            if a.get("delete"):
                c.execute("delete from prefs where id=?",(a["id"],))
            else:
                value = a["text"].strip()
                if not 0<len(value)<=800:
                    raise Notice("偏好长度应在 1 至 800 字之间。")
                c.execute("update prefs set text=? where id=?",(value,a["id"]))
        else:
            raise Notice("未知操作。")
    return True

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def reply(self,code,data,kind):
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store")
        self.send_header("X-Content-Type-Options","nosniff")
        self.send_header("Content-Security-Policy","default-src 'self'; script-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def valid_host(self):
        return self.headers.get("Host")==self.server.address
    def do_GET(self):
        if not self.valid_host():
            return self.send_error(403)
        files = {"/":("index.html","text/html"),"/app.js":("app.js","text/javascript"),"/style.css":("style.css","text/css")}
        item = files.get(self.path)
        if not item:
            return self.send_error(404)
        self.reply(200,(WEB/item[0]).read_bytes(),item[1]+"; charset=utf-8")
    def do_POST(self):
        if not (self.valid_host() and self.headers.get("X-Personalbot")=="1" and
                self.headers.get("Origin") in (None,"http://"+self.server.address)):
            return self.send_error(403)
        try:
            length = int(self.headers.get("Content-Length","0"))
            if not 0 < length <= 100000 or not self.path.startswith("/api/"):
                raise Notice("请求无效。")
            args = json.loads(self.rfile.read(length))
            name = self.path[5:]
            if name=="quit":
                result = True
                threading.Thread(target=self.server.shutdown,daemon=True).start()
            else:
                result = dispatch(name,args)
            code,payload = 200,{"result":result}
        except Exception as e:
            code,payload = 400,{"error":str(e) if isinstance(e,Notice) else "操作失败，请检查输入或项目是否仍可访问。"}
        self.reply(code,json.dumps(payload).encode(),"application/json")

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-browser",action="store_true")
    args = parser.parse_args()
    DATA.mkdir(parents=True,exist_ok=True)
    address = DATA/"instance.txt"
    lock = (DATA/"instance.lock").open("a+b")
    lock.seek(0)
    try:
        msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
    except OSError:
        import urllib.request
        for _ in range(60):
            try:
                url = address.read_text()
                if not url.startswith("http://127.0.0.1:") or not url[17:].isdigit():
                    raise ValueError()
                with urllib.request.urlopen(url,timeout=0.4) as response:
                    if b"Personalbot" not in response.read(4096):
                        raise ValueError()
                if not args.no_browser:
                    webbrowser.open(url)
                return
            except (OSError,ValueError):
                time.sleep(0.1)
        raise Notice("已有实例正在启动，请稍后重试。")
    initialize()
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.address = "127.0.0.1:"+str(server.server_port)
        url = "http://"+server.address
        tmp = address.with_suffix(".tmp")
        tmp.write_text(url)
        tmp.replace(address)
        if not args.no_browser:
            threading.Timer(0.15,webbrowser.open,args=[url]).start()
        try:
            server.serve_forever()
        finally:
            address.unlink(missing_ok=True)
    lock.close()

if __name__=="__main__":
    try:
        main()
    except Exception:
        ctypes.windll.user32.MessageBoxW(None,"Personalbot 启动失败，请检查用户数据目录是否可写，或稍后重试。","Personalbot",16)


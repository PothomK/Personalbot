import argparse
import ctypes
import json
import msvcrt
import os
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer as StandardServer
from pathlib import Path

import channels
import agent
import attachments
import operations
import provider
import skills
import extensions
import webtools
import ui_auth
from project import Notice, lines, root_path
from storage import (DATA, archive_topic, db, delete_topic, initialize, move_topic,
                     new_topic, reference_root, remember_topic, rename_topic, set_access, settings, state, topic)

WEB = Path(__file__).parent / "web"

def pick_workspace():
    from ctypes import wintypes as w
    class BrowseInfo(ctypes.Structure):
        _fields_ = [("hwndOwner",w.HWND),("pidlRoot",ctypes.c_void_p),
                    ("pszDisplayName",w.LPWSTR),("lpszTitle",w.LPCWSTR),("ulFlags",w.UINT),
                    ("lpfn",ctypes.c_void_p),("lParam",w.LPARAM),("iImage",ctypes.c_int)]
    ole, shell = ctypes.windll.ole32, ctypes.windll.shell32
    if ole.CoInitializeEx(None,2) not in (0,1):
        raise Notice("无法打开 Windows 目录选择器。")
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    try:
        display = ctypes.create_unicode_buffer(260)
        info = BrowseInfo(pszDisplayName=ctypes.cast(display,w.LPWSTR),
                          lpszTitle="选择 Personalbot 工作区",ulFlags=0x51 | 0x200)
        pidl = shell.SHBrowseForFolderW(ctypes.byref(info))
        if not pidl:
            return None
        try:
            path = ctypes.create_unicode_buffer(32768)
            if not shell.SHGetPathFromIDListEx(ctypes.c_void_p(pidl),path,len(path),0):
                raise Notice("请选择本机磁盘上的目录。")
            return root_path(path.value)
        finally:
            ole.CoTaskMemFree(ctypes.c_void_p(pidl))
    finally:
        ole.CoUninitialize()

def change_workspace(c, name, a):
    root = a.get("root")
    if not isinstance(root, str) or not root:
        raise Notice("请选择工作区。")
    members = c.execute("select id,archived from topics where root=? order by id", (root,)).fetchall()
    if not members:
        raise Notice("此工作区已移除。")
    if name == "rename_workspace":
        title = a.get("title")
        if not isinstance(title, str) or not title.strip() or len(title.strip().splitlines()) != 1:
            raise Notice("请输入非空的单行工作区名称。")
        c.execute("insert or replace into workspace_names(root,title) values(?,?)", (root,title.strip()))
        return True
    if name == "archive_workspace":
        members = [row for row in members if not row["archived"]]
    ids = [row["id"] for row in members]
    if not ids or ids != a.get("topics"):
        raise Notice("工作区内的对话已变更，请刷新后重试。")
    for tid in ids:
        operations.check_idle(c,tid)
        if c.execute("select 1 from turns where topic=? and status='running'",(tid,)).fetchone():
            raise Notice("工作区内有正在运行的对话，请等回复结束后重试。")
    for tid in ids:
        next_id = archive_topic(c,tid,True) if name == "archive_workspace" else delete_topic(c,tid)
    if name == "delete_workspace":
        c.execute("delete from workspace_names where root=?", (root,))
    return next_id

def dispatch(name, a):
    tid = a.get("topic")
    if name.startswith("channel_"):
        return channels.dispatch(name,a)
    if name.startswith("skills_"):
        return skills.dispatch(name,a)
    if name.startswith("ext_"):
        return extensions.dispatch(name,a)
    if name in webtools.ACTIONS:
        return webtools.dispatch(name,a)
    if name.startswith("terminal_"):
        return operations.terminal_api(name,a)
    if name == "state":
        return dict(state(tid), presets=provider.PRESETS, sandbox=operations.terminal.config())
    if name == "pick_workspace":
        return pick_workspace()
    if name == "approval":
        return operations.decide(tid,a["id"],a["allow"],a.get("paths",[]))
    if name == "download_attachment":
        with db() as c:
            return attachments.download(c,tid,a["id"])
    if name == "preview":
        with db() as c:
            c.execute("begin immediate")
            root = reference_root(c,tid,a.get("turn"),a["path"],a["line"])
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
        if name in {"attach","move","access","chat","archive","delete_topic"} and "epoch" in a and topic(c,tid)["epoch"]!=a["epoch"]:
            raise Notice("对话的工作区或权限已变化，请刷新后重试。")
        if name in {"move","archive","access","attach"}:
            operations.check_idle(c,tid)
        if name == "settings":
            cfg = provider.config(a["provider"],a["base"],a["model"],a.get("vision"))
            if a.get("key"):
                provider.put_key(cfg["credential"],a["key"])
            c.execute("insert or replace into settings values('model',?)",(json.dumps(cfg),))
        elif name == "settings_section":
            section = a.get("section")
            if section not in ("config","preferences","archivedChats","webToolsDialog","plugins","channelPanel","localPanel"):
                raise Notice("设置分类无效。")
            c.execute("insert or replace into settings values('settings_section',?)",(section,))
        elif name == "new":
            root = root_path(a["root"]) if a.get("root") else None
            return new_topic(c,root)
        elif name == "delete_topic":
            return delete_topic(c, tid)
        elif name in {"rename_workspace","archive_workspace","delete_workspace"}:
            return change_workspace(c,name,a)
        elif name == "rename_topic":
            return rename_topic(c,tid,a.get("title"),a.get("previous_title"))
        elif name == "move":
            return move_topic(c,tid,root_path(a["root"]))
        elif name == "archive":
            return archive_topic(c,tid,a["archived"])
        elif name == "access":
            return set_access(c,tid,a["access"])
        elif name == "select":
            topic(c,tid)
            remember_topic(c,tid)
        elif name == "attach":
            root = root_path(a["root"])
            old = topic(c,tid)["root"]
            if old and old!=root:
                return new_topic(c,root)
            return move_topic(c,tid,root)
        elif name == "chat":
            agent.start(c,tid,a.get("text","").strip(),a.get("retry"),a.get("files"),a.get("direct_network",False))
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

class ThreadingHTTPServer(StandardServer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.auth = ui_auth.Sessions()
        self.address = "127.0.0.1:" + str(self.server_port)

    def browser_url(self):
        return ui_auth.launch_url("http://" + self.address, self.auth.key)


class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):
        pass
    def reply(self,code,data,kind):
        self.send_response(code)
        self.send_header("Content-Type",kind)
        self.send_header("Cache-Control","no-store")
        self.send_header("Referrer-Policy","no-referrer")
        self.send_header("Cross-Origin-Opener-Policy","same-origin")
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
        files["/marked.umd.js"] = "marked.umd.js", "text/javascript"
        for module in ("operations","attachments","skills","extensions","terminal","webtools","apps","markdown","sidebar","channels","settings"):
            for ext,mime in (("js","text/javascript"),("css","text/css")):
                filename = module + "." + ext
                files["/"+filename] = filename,mime
        item = files.get(self.path)
        if not item or not (WEB/item[0]).is_file():
            return self.send_error(404)
        self.reply(200,(WEB/item[0]).read_bytes(),item[1]+"; charset=utf-8")
    def do_POST(self):
        if not (self.valid_host() and self.headers.get("X-Personalbot")=="1" and
                self.headers.get("Origin") in (None,"http://"+self.server.address)):
            return self.send_error(403)
        if self.path != "/api/session" and not self.server.auth.allows(self.headers.get("X-Personalbot-Session")):
            message = {"error":"请重新双击 Personalbot 打开本机工作台。"}
            return self.reply(403,json.dumps(message).encode(),"application/json")
        try:
            length = int(self.headers.get("Content-Length","0"))
            limit = attachments.REQUEST_LIMIT if self.path in ("/api/chat","/api/skills_preview") else 100000
            if not 0 < length <= limit or not self.path.startswith("/api/"):
                raise Notice("请求无效。")
            args = json.loads(self.rfile.read(length))
            name = self.path[5:]
            if name=="session":
                if length > 512:
                    raise Notice("启动凭据无效。")
                result = self.server.auth.issue("http://" + self.server.address,args.get("ticket"))
            elif name=="quit":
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
        for _ in range(60):
            try:
                url = address.read_text()
                if not url.startswith("http://127.0.0.1:") or not url[17:].isdigit():
                    raise ValueError()
                browser_url = ui_auth.local_browser_url(DATA,url)
                if not args.no_browser:
                    webbrowser.open(browser_url)
                return
            except (OSError,ValueError):
                time.sleep(0.1)
        raise Notice("已有实例占用当前配置，无法取得本机登录凭据。若旧版仍在运行，请先退出旧版，再双击 Personalbot。")
    initialize()
    channels.start()
    with ThreadingHTTPServer(("127.0.0.1",0),Handler) as server:
        server.address = "127.0.0.1:"+str(server.server_port)
        url = "http://"+server.address
        ui_auth.save_instance(DATA, url, server.auth.key)
        tmp = address.with_suffix(".tmp")
        tmp.write_text(url)
        tmp.replace(address)
        if not args.no_browser:
            threading.Timer(0.15,webbrowser.open,args=[server.browser_url()]).start()
        try:
            server.serve_forever()
        finally:
            channels.stop()
            address.unlink(missing_ok=True)
            ui_auth.clear_instance(DATA)
    lock.close()

if __name__=="__main__":
    try:
        main()
    except Notice as exc:
        ctypes.windll.user32.MessageBoxW(None,str(exc),"Personalbot",16)
    except Exception:
        ctypes.windll.user32.MessageBoxW(None,"Personalbot 启动失败，请检查用户数据目录是否可写，或稍后重试。","Personalbot",16)

"""Read a fixed guest localhost port via docker exec, including offline containers."""
from html import escape
from html.parser import HTMLParser
from urllib.parse import urlsplit
import re
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from project import Notice
import terminal

LIMIT = 3 * 1024 * 1024
PYTHON = """
import http.client,sys
conn=http.client.HTTPConnection('127.0.0.1',int(sys.argv[1]),timeout=4)
conn.request('GET',sys.argv[2])
r=conn.getresponse()
data=r.read(3145729)
assert len(data)<=3145728
sys.stdout.buffer.write((str(r.status)+'\\n'+r.getheader('Content-Type','application/octet-stream')+'\\n').encode()+data)
"""
NODE = """
const http = require('http');
const req=http.get({hostname:'127.0.0.1',port:Number(process.argv[1]),path:process.argv[2],timeout:4000},r=>{
let data=[],size=0;
r.on('data',chunk=>{size+=chunk.length;if(size>3145728)process.exit(2);data.push(chunk)});
r.on('end',()=>{process.stdout.write(String(r.statusCode)+'\\n'+(r.headers['content-type'] || 'application/octet-stream')+'\\n');process.stdout.write(Buffer.concat(data));});
});req.on('timeout',()=>req.destroy());req.on('error',()=>process.exit(1));
"""


def get(job,port,path):
    if not path.startswith("/") or path.startswith("//") or len(path)>4096 or any(ord(c)<32 for c in path):
        raise Notice("预览路径无效。")
    cmd = 'if command -v python3 >/dev/null; then exec python3 -IS -c "$1" "$3" "$4"; else exec node -e "$2" "$3" "$4"; fi'
    with subprocess.Popen(terminal.cli(*terminal.exec_args(job,"/bin/sh","-c",cmd,"sh",PYTHON,NODE,str(port),path)),
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        timer=threading.Timer(8,proc.kill)
        timer.start()
        try:
            data=proc.stdout.read(LIMIT+1024)
            if len(data)>=LIMIT+1024:
                proc.kill()
                raise Notice("预览响应过大。")
            if proc.wait():
                raise Notice("容器中的本地服务尚未响应。请核对端口及镜像中的 Python 或 Node.js。")
        finally:
            timer.cancel()
    try:
        code,kind,body=data.split(b"\n",2)
        code=int(code)
        kind=kind.decode("ascii")
        if not 200<=code<=599 or not re.fullmatch(r"[A-Za-z0-9.+/_=; -]{1,160}",kind) or len(body)>LIMIT:
            raise ValueError()
    except (ValueError,UnicodeError) as exc:
        raise Notice("容器返回了不支持的预览响应。") from exc
    return code,kind,body


class StaticHTML(HTMLParser):
    tags=set("html head title body main section article aside header footer nav div span p a img link h1 h2 h3 h4 h5 h6 ol ul li pre code blockquote table caption th tr td tbody thead tfoot strong b em i small br hr details summary dl dt dd figure figcaption".split())
    hidden={"script","style","iframe","object","svg","math","template","noscript"}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]
        self.skipping=[]
    def handle_starttag(self,tag,attrs):
        if tag in self.hidden:
            self.skipping.append(tag)
            return
        if self.skipping or tag not in self.tags:
            return
        saved=[]
        attrs=dict(attrs)
        if tag=="link" and attrs.get("rel","").lower()!="stylesheet":
            return
        for name,v in attrs.items():
            if not v:
                continue
            if name in {"href","src"}:
                if (tag,name) not in {("a","href"),("link","href"),("img","src")}:
                    continue
                v=v.strip()
                if v.startswith("//"):
                    continue
                try:
                    parsed=urlsplit(v)
                except ValueError:
                    continue
                if parsed.scheme or parsed.netloc or "\\" in v or any(ord(c)<32 for c in v):
                    continue
            elif name not in {"class","title","alt","colspan","rowspan"} and not (tag=="link" and name=="rel"):
                continue
            saved.append(" "+name+'="'+escape(v,quote=True)+'"')
        self.parts.append("<"+tag+"".join(saved)+">")
    def handle_endtag(self,tag):
        if self.skipping:
            if self.skipping[-1]==tag:
                self.skipping.pop()
        elif tag in self.tags:
            self.parts.append("</"+tag+">")
    def handle_data(self,data):
        if not self.skipping:
            self.parts.append(escape(data))


def static_response(mime,body):
    kind=mime.partition(";")[0].strip().lower()
    if kind=="text/html":
        page=StaticHTML()
        page.feed(body.decode("utf-8","replace"))
        page.close()
        return "text/html; charset=utf-8", "".join(page.parts).encode()
    if kind=="text/css":
        return "text/css; charset=utf-8",body
    if (kind=="image/jpeg" and body.startswith(b"\xff\xd8\xff") or
        kind=="image/png" and body.startswith(b"\x89PNG\r\n\x1a\n") or
        kind=="image/gif" and body.startswith((b"GIF87a",b"GIF89a"))):
        return kind,body
    return "text/plain; charset=utf-8",body


def open_preview(job,port):
    if type(port) is not int or not 1<=port<=65535:
        raise Notice("请输入 1 至 65535 内的服务端口。")
    code,_,_=get(job,port,"/")
    if not 200<=code<400:
        raise Notice("服务首页返回 HTTP "+str(code)+"，请确认服务已就绪。")

    class Preview(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass
        def do_GET(self):
            if self.headers.get("Host")!="127.0.0.1:"+str(self.server.server_port):
                return self.send_error(403)
            if self.headers.get("Sec-Fetch-Site")=="cross-site" and self.headers.get("Sec-Fetch-Mode")!="navigate":
                return self.send_error(403)
            try:
                job.check()
                status,mime,body=get(job,port,self.path)
                mime,body=static_response(mime,body)
            except Notice:
                return self.send_error(502)
            self.send_response(status)
            self.send_header("Content-Type",mime)
            self.send_header("Content-Length",str(len(body)))
            self.send_header("Referrer-Policy","no-referrer")
            self.send_header("Cache-Control","no-store")
            self.send_header("X-Content-Type-Options","nosniff")
            self.send_header("Content-Security-Policy","sandbox; default-src 'none'; script-src 'none'; connect-src 'none'; style-src 'self'; img-src 'self'; form-action 'none'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            self.wfile.write(body)
    with terminal.guard:
        if terminal.live.get(job.id) is not job or job.process is None or job.cancelled.is_set():
            raise Notice("任务已结束。")
        if job.preview:
            job.preview.shutdown()
            job.preview.server_close()
        job.preview=ThreadingHTTPServer(("127.0.0.1",0),Preview)
        threading.Thread(target=job.preview.serve_forever,daemon=True).start()
        url="http://127.0.0.1:"+str(job.preview.server_port)+"/"
        job.emit(preview_url=url)
        return url

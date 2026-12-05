"""Check normal launch, file effects, approvals and fail-closed terminal on the packaged runtime."""
import ctypes
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
import urllib.request

from browser_flow import connect, wait
from operations_flow import model
from release_upgrade import completed, digest, release


class Fixture(BaseHTTPRequestHandler):
    key=secrets.token_hex(24)
    route="/"+secrets.token_hex(10)+"/v1"

    def do_POST(self):
        assert self.path==self.route+"/chat/completions"
        assert self.headers["Authorization"]=="Bearer "+self.key
        body=json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        message=model(None,body["messages"],body["tools"])
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps({"choices":[{"message":message}]}).encode())

    def log_message(self,*args):
        pass


def exercise(package, temp):
    with ThreadingHTTPServer(("127.0.0.1",0),Fixture) as http:
        threading.Thread(target=http.serve_forever,daemon=True).start()
        base=f"http://127.0.0.1:{http.server_port}"+Fixture.route
        chrome=Path(os.environ["ProgramFiles"])/"Google/Chrome/Application/chrome.exe"
        profile=temp/"chrome"
        # Direct only this test EXE's browser launch into a disposable, headless Chrome profile.
        browser=f'"{chrome}" --headless=new --no-first-run --disable-background-networking --remote-debugging-port=0 "--user-data-dir={profile}" %s &'
        project=temp/"project"
        project.mkdir()
        original=b"value = 0\n"
        (project/"source.py").write_bytes(original)
        (project/"a.txt").write_text("before")
        try:
            with release(package,temp/"release",temp/"appdata",browser) as (api,url):
                port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
                cdp=f"http://127.0.0.1:{port}"
                version=json.load(urllib.request.urlopen(cdp+"/json/version"))
                with connect(version["webSocketDebuggerUrl"],proxy=None) as browser_ws:
                    try:
                        wait(lambda:any(tab["url"]==url+"/" and "Personalbot" in tab["title"]
                            for tab in json.load(urllib.request.urlopen(cdp+"/json/list"))))
                        api("settings",provider="自定义",model="fixture",base=base,key=Fixture.key)
                        tid=api("new",root=str(project))
                        api("access",topic=tid,access="write")
                        api("chat",topic=tid,text="repair")
                        repaired=completed(api,tid,1)[0]
                        assert (project/"source.py").read_bytes()==b"value = 1\n"
                        assert [(e["tool"],e["status"]) for e in repaired["events"]]==[
                            ("read_file","done"),("edit_files","done"),("run_terminal","error")]
                        assert "终端命令已停止" in repaired["answer"]

                        def card():
                            events=api("state",topic=tid)["turns"][-1]["events"]
                            return events and events[-1].get("card")
                        api("access",topic=tid,access="read")
                        for count,allow in ((2,False),(3,True)):
                            api("chat",topic=tid,text="overwrite")
                            preview=wait(card)
                            assert preview["kind"]=="edit" and len(preview["changes"])==1
                            change=preview["changes"][0]
                            assert change["path"]=="a.txt" and all(term in change["diff"] for term in ("before","overwritten"))
                            assert (project/"a.txt").read_text()=="before"
                            api("approval",topic=tid,id=preview["id"],allow=allow,paths=["a.txt"])
                            result=completed(api,tid,count)[-1]
                            assert result["events"][-1]["status"]==("done" if allow else "error")
                            assert (project/"a.txt").read_text()==("overwritten" if allow else "before")
                        assert {p.name for p in project.iterdir()}=={"source.py","a.txt"}
                        print("PASS packaged EXE without arguments opened its own page in isolated test Chrome")
                        print("PASS bundled Python local repair, full-overwrite preview and refusal/approval, real disk bytes and terminal stopped")
                        print("SHA256",digest(package))
                    finally:
                        browser_ws.send(json.dumps({"id":1,"method":"Browser.close"}))
        finally:
            credential="Personalbot/"+hashlib.sha256(base.encode()).hexdigest()
            ctypes.windll.advapi32.CredDeleteW(ctypes.c_wchar_p(credential),1,0)
            http.shutdown()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        exercise(Path(sys.argv[1]).resolve(),Path(tmp).resolve())

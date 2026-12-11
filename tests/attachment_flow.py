import base64
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile
from local_session import api_headers, browser_url

from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/"app"))
sys.path.insert(0, str(ROOT/"app/vendor/pypdf-6.21.4.zip"))
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

IMAGE = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=")


def fixtures(tmp):
    (tmp/"original.py").write_bytes(b"VALUE = 17\n")
    first="supply count 42\n"
    (tmp/"supplies.md").write_bytes((first+"量"*(7999-len(first))+"🙂第二页 <b>只是正文</b>").encode())
    with ZipFile(tmp/"minutes.docx", "w") as z:
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>meeting room 14</w:t></w:r></w:p></w:body></w:document>')
    for name, text in (("report.pdf", "paper result 93"), ("blank.pdf", "")):
        writer = PdfWriter()
        page = writer.add_blank_page(width=250,height=120)
        if text:
            font = DictionaryObject({NameObject("/Type"): NameObject("/Font"), NameObject("/Subtype"):NameObject("/Type1"), NameObject("/BaseFont"):NameObject("/Helvetica")})
            page[NameObject("/Resources")] = DictionaryObject({NameObject("/Font"):DictionaryObject({NameObject("/F1"):font})})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 12 70 Td ({text}) Tj ET".encode())
            page[NameObject("/Contents")] = writer._add_object(stream)
        writer.write(tmp/name)
    (tmp/"pixel.png").write_bytes(IMAGE)


class Model(BaseHTTPRequestHandler):
    failures = []
    image_calls = 0

    def log_message(self,*args):
        pass

    def do_POST(self):
        try:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = request["messages"]
            last = messages[-1]
            if isinstance(last["content"], list):
                encoded = next(p["image_url"]["url"] for p in last["content"] if p["type"] == "image_url")
                assert encoded == "data:image/png;base64," + base64.b64encode(IMAGE).decode()
                Model.image_calls += 1
                msg = {"content":"已接收图片副本"}
            elif last["role"] == "user":
                text = last["content"]
                if text.startswith("复用原始附件"):
                    files=json.loads(text.split("）：\n")[1].splitlines()[0])
                    assert [f["name"] for f in files]==["original.py","minutes.docx","report.pdf","blank.pdf","supplies.md"]
                    msg={"content":"已收到五份原始副本。"}
                elif "检视材料" in text:
                    files = json.loads(text.split("）：\n")[1].splitlines()[0])
                    ids = [x["id"] for x in files if x["name"] in ("original.py","supplies.md","minutes.docx","report.pdf")]
                    assert len(ids) == 4
                    msg = self.tools("read_attachment", [{"id": ident} for ident in ids])
                elif text.startswith("生成话题文件"):
                    assert "create_chat_file" in [t["function"]["name"] for t in request["tools"]]
                    msg = self.tools("create_chat_file",[{"name":"notes.txt","content":"conversation file"}])
                elif "重看图片" in text:
                    previous = json.loads(text.split("本话题较早附件：\n")[1].splitlines()[0])
                    msg = self.tools("read_attachment", [{"id": next(i["id"] for i in previous if i["kind"] == "image")}])
                else:
                    raise AssertionError(text[:80])
            elif last["role"] == "tool":
                if last["tool_call_id"].startswith("create_chat_file"):
                    msg = {"content": last["content"]}
                elif "已创建可下载的修改稿" in last["content"]:
                    msg = {"content":"已核对四份材料，修改稿已生成。"}
                else:
                    payload = {item["name"]: item["text"] for item in [json.loads(m["content"]) for m in messages if m["role"]=="tool"]}
                    assert payload["original.py"] == "VALUE = 17\n"
                    assert payload["supplies.md"].startswith("supply count 42\n") and len(payload["supplies.md"])==1600
                    assert payload["minutes.docx"] == "meeting room 14"
                    assert "paper result 93" in payload["report.pdf"]
                    request_call = next(m for m in messages if m.get("tool_calls"))
                    ident = int(json.loads(request_call["tool_calls"][0]["function"]["arguments"])["id"])
                    msg = self.tools("save_attachment_draft",[{"id":ident,"name":"revision.py","content":"VALUE = 18\n"}])
            msg["role"] = "assistant"
            wire = json.dumps({"choices":[{"message":msg}]}).encode()
            self.send_response(200)
        except Exception as e:
            Model.failures.append(repr(e))
            wire = b"fixture failure"
            self.send_response(500)
        self.end_headers()
        self.wfile.write(wire)

    @staticmethod
    def tools(name, args):
        return {"content":None,"tool_calls":[{"type":"function","id":name+str(i),
                "function":{"name":name,"arguments":json.dumps(a)}} for i,a in enumerate(args)]}


def wait(read, timeout=18):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        try:
            val=read()
            if val: return val
        except (OSError, IndexError, ValueError):
            pass
        if Model.failures:
            raise AssertionError(Model.failures)
        time.sleep(.1)
    raise AssertionError("timed out")


class Chrome:
    def __init__(self, ws):
        self.ws, self.seq = ws, 0

    def call(self, method, **params):
        self.seq += 1
        self.ws.send(json.dumps(dict(id=self.seq,method=method,params=params)))
        while True:
            result=json.loads(self.ws.recv(timeout=10))
            if result.get("id")==self.seq: break
        if "error" in result or "exceptionDetails" in result.get("result", {}):
            raise AssertionError(result)
        return result["result"]

    def js(self, expr):
        return self.call("Runtime.evaluate", expression=expr, returnByValue=True, awaitPromise=True)["result"].get("value")

    def select_files(self, files):
        self.js("$('plus').click();$('addFile').click()")
        self.pick_files(files)

    def pick_files(self,files):
        handle=self.call("DOM.getDocument")["root"]["nodeId"]
        field=self.call("DOM.querySelector",nodeId=handle,selector="#attachmentInput")["nodeId"]
        self.call("DOM.setFileInputFiles", nodeId=field, files=[str(p) for p in files])

    def send(self, text):
        self.js("$('question').value="+json.dumps(text)+";$('composer').requestSubmit()")


def exercise(tmp, release=None):
    fixtures(tmp)
    model=ThreadingHTTPServer(("127.0.0.1",0),Model)
    threading.Thread(target=model.serve_forever,daemon=True).start()
    base="http://127.0.0.1:"+str(model.server_port)
    env=dict(os.environ,LOCALAPPDATA=str(tmp/"data"))
    cmd=[sys.executable,str(ROOT/"app/server.py"),"--no-browser"]
    if release:
        with ZipFile(release) as z:z.extractall(tmp/"extracted")
        cmd=[str(tmp/"extracted/Personalbot/Personalbot.exe"),"--no-browser"]
        env.update(PATH=os.environ["SystemRoot"]+"/System32",PYTHONHOME="invalid",PYTHONPATH="invalid")
    server=subprocess.Popen(cmd,env=env,cwd=tmp)
    chrome=None
    address=tmp/"data/Personalbot/instance.txt"
    try:
        url=wait(lambda:address.read_text())
        secured = not release or (tmp/"extracted/Personalbot/app/ui_auth.py").exists()
        entry = browser_url(url,address.parent) if secured else url
        profile=tmp/"chrome"
        chrome=subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe","--headless=new","--disable-gpu","--disable-extensions","--no-first-run","--disable-background-networking","--remote-debugging-port=0","--user-data-dir="+str(profile),entry], stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
        port=wait(lambda:(profile/"DevToolsActivePort").read_text().splitlines()[0])
        target=wait(lambda:next((v for v in json.load(urllib.request.urlopen("http://127.0.0.1:"+port+"/json/list")) if v["url"] == url+"/"),None))
        with connect(target["webSocketDebuggerUrl"],proxy=None) as ws:
            ch=Chrome(ws); js=ch.js
            downloads=tmp/"downloads"
            downloads.mkdir()
            ch.call("Browser.setDownloadBehavior",behavior="allow",downloadPath=str(downloads))
            ch.call("Page.setInterceptFileChooserDialog",enabled=True)
            wait(lambda:js("document.querySelector('#config')?.hidden === false"))
            js("$('provider').value='自定义';$('provider').onchange();$('model').value='fixture';$('base').value="+json.dumps(base)+";$('configForm').requestSubmit()")
            wait(lambda:js("$('testResult').textContent.includes('已保存')"))
            js("$('settingsBack').click()")
            js("$('startAttach').click()")
            ch.pick_files([tmp/f for f in ("original.py","minutes.docx","report.pdf","blank.pdf","pixel.png")])
            wait(lambda:js("document.querySelector('.attachment-warning')?.textContent.includes('未启用图片')"))
            js("document.querySelector('[aria-label=\"预览 pixel.png\"]').click()")
            wait(lambda:js("$('attachmentPreview').open && $('attachmentImage').naturalWidth > 0"))
            wait(lambda:js("!$('imageControls').hidden && $('attachmentIndex').textContent==='5 / 5'"))
            js("$('imageLarger').click()")
            assert js("$('imageScale').textContent==='150%' && $('nextAttachment').disabled")
            js("$('imageFit').click();$('previousAttachment').click()")
            wait(lambda:js("$('attachmentStatus').textContent.includes('OCR') && $('imageViewport').hidden"))
            js("$('previousAttachment').click()")
            wait(lambda:js("$('attachmentText').textContent.includes('paper result 93')"))
            js("$('previousAttachment').click()")
            wait(lambda:js("$('attachmentText').textContent.includes('meeting room 14')"))
            js("$('previousAttachment').click()")
            wait(lambda:js("$('attachmentText').textContent.includes('VALUE = 17')"))
            assert js("$('previousAttachment').disabled && $('attachmentMeta').textContent.includes('待发送') && !state.turns.length")
            js("document.querySelector('#attachmentPreview [data-close]').click()")
            ch.send("检视材料")
            wait(lambda:js("$('notice').textContent.includes('切换')"))
            assert js("state.turns.length===0")
            js("document.querySelector('[aria-label=\"移除 pixel.png\"]').click()")
            data=(tmp/"supplies.md").read_text(encoding="utf8")
            js("(()=>{let dt=new DataTransfer();dt.items.add(new File(["+json.dumps(data)+"],'supplies.md'));$('composer').dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:dt}))})()")
            assert js("document.querySelectorAll('.attachment-chip').length") == 5
            js("document.querySelector('#pendingFiles [aria-label=\"预览 supplies.md\"]').click()")
            wait(lambda:js("$('attachmentText').textContent.endsWith('🙂')"))
            js("$('attachmentPages').lastChild.click()")
            assert js("$('attachmentText').textContent==='第二页 <b>只是正文</b>' && !$('attachmentText').children.length")
            js("$('attachmentPreview').close()")
            js("location.reload()")
            wait(lambda:js("document.querySelectorAll('.missing-file').length===5"))
            assert js("$('send').disabled && !state.turns.length")
            js("$('composer').requestSubmit()")
            wait(lambda:js("$('notice').textContent.includes('重新选择') && !state.turns.length"))
            js("document.querySelector('.missing-file').click()")
            ch.pick_files([tmp/"original.py"])
            wait(lambda:js("document.querySelectorAll('.missing-file').length===4 && !$('attachmentInput').multiple"))
            ch.select_files([tmp/f for f in ("minutes.docx","report.pdf","blank.pdf","supplies.md")])
            wait(lambda:js("!document.querySelector('.missing-file') && $('pendingFiles').querySelectorAll('.attachment-chip').length===5"))
            js("$('plus').click();$('planDraftAction').click()")
            assert js("!$('readOnlyMode').hidden && $('pendingFiles').children.length===5 && !state.turns.length")
            js("$('readOnlyMode').click()")
            assert js("$('question').value==='检视材料' && $('pendingFiles').children.length===5")
            ch.send("检视材料")
            wait(lambda:js("document.querySelector('.approval-card h3')?.textContent.includes('保存到此话题')"))
            js("document.querySelector('.approval-card button').click()")
            wait(lambda:js("$('chat').textContent.includes('已核对四份材料')"))
            assert js("$('chat').textContent.includes('未提取到正文')")
            js("Array.from(document.querySelectorAll('.attachment-download')).find(b=>b.textContent.includes('修改稿')).click()")
            assert wait(lambda:(downloads/"revision.py").read_bytes()) == b"VALUE = 18\n"
            assert (tmp/"original.py").read_bytes()==b"VALUE = 17\n"
            assert js("state.topics.find(t=>t.id===active).root===null")
            js("location.reload()")
            wait(lambda:js("document.querySelectorAll('.attachment-download').length===6"))
            def preview(name):
                js("document.querySelector('.attachment-open[aria-label=\"预览 "+name+"\"]').click()")
                wait(lambda:js("$('attachmentPreview').open"))
            def close_preview():
                js("$('attachmentPreview').querySelector('[data-close]').click()")
                wait(lambda:js("!$('attachmentPreview').open"))
            preview("supplies.md")
            wait(lambda:js("$('attachmentText').textContent.endsWith('🙂')"))
            js("$('attachmentPages').lastChild.click()")
            wait(lambda:js("$('attachmentText').textContent==='第二页 <b>只是正文</b>'"))
            assert js("!$('attachmentText').children.length && document.activeElement===$('attachmentText')")
            js("$('attachmentPages').firstChild.click()")
            wait(lambda:js("$('attachmentText').textContent.startsWith('supply count 42')"))
            close_preview()
            preview("minutes.docx")
            wait(lambda:js("$('attachmentStatus').textContent.includes('提取') && $('attachmentText').textContent.includes('meeting room 14')"))
            js("$('nextAttachment').click()")
            wait(lambda:js("$('attachmentText').textContent.includes('paper result 93') && $('attachmentIndex').textContent==='3 / 6'"))
            close_preview()
            preview("blank.pdf")
            wait(lambda:js("$('attachmentStatus').textContent.includes('OCR') && $('attachmentText').hidden"))
            close_preview()
            js("$('settings').click();$('vision').checked=true;$('configForm').requestSubmit()")
            wait(lambda:js("$('testResult').textContent.includes('已保存')"))
            js("$('settingsBack').click()")
            ch.select_files([tmp/"pixel.png"])
            wait(lambda:js("$('pendingFiles').textContent.includes('pixel.png')"))
            ch.send("查看图片")
            try:
                wait(lambda:js("$('chat').textContent.includes('已接收图片副本')"))
            except AssertionError as error:
                raise AssertionError(js("JSON.stringify({chat:$('chat').textContent,notice:$('notice').textContent,pending:$('pendingFiles').textContent,cfg:state.settings.vision})")) from error
            ch.send("重看图片")
            wait(lambda:js("state.turns.length===3 && state.turns.at(-1)?.status==='done'"))
            assert Model.image_calls==2 and not Model.failures
            preview("pixel.png")
            wait(lambda:js("!$('attachmentImage').hidden && $('attachmentImage').naturalWidth>0"))
            close_preview()
            wait(lambda:js("!$('attachmentImage').hasAttribute('src')"))
            ident=js("state.turns[0].attachments[0].id")
            js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='放回输入框').click()")
            assert js("$('question').value==='检视材料' && $('pendingFiles').querySelectorAll('.attachment-chip').length===5")
            js("location.reload()")
            wait(lambda:js("document.querySelectorAll('#pendingFiles .attachment-chip').length===5"))
            assert js("AttachmentUI.prepare(active,state.connection.config).then(files=>files.every(f=>Object.keys(f).join()==='copy_id'))")
            ch.send("复用原始附件")
            wait(lambda:js("state.turns.at(-1)?.answer==='已收到五份原始副本。'"))
            assert js("""(async()=>{
              const before=state.turns[0].attachments.filter(f=>!f.draft),after=state.turns.at(-1).attachments;
              for(const [i,f] of after.entries()){
                const read=id=>api('download_attachment',{topic:active,id}).then(r=>r.data);
                if(f.id===before[i].id || await read(f.id)!==await read(before[i].id)) return false;
              }
              return !$('pendingFiles').children.length;
            })()""")
            js("$('new').click()")
            wait(lambda:js("state.turns.length===0"))
            assert js("api('download_attachment',{topic:active,id:"+str(ident)+"}).then(()=>false,e=>e.message.includes('此话题'))")
            assert js("api('preview_attachment',{topic:active,id:"+str(ident)+"}).then(()=>false,e=>e.message.includes('此话题'))")
            assert js("api('chat',{topic:active,text:'复用原始附件',files:[{copy_id:"+str(ident)+"}]}).then(()=>false,e=>e.message.includes('原始附件'))")
            ch.send("生成话题文件")
            wait(lambda:js("document.querySelector('.approval-card h3')?.textContent.includes('保存到此话题')"))
            assert js("$('access').value==='read' && !document.querySelector('.attachment-download')")
            js("[...document.querySelectorAll('.approval-card button')].find(b=>b.textContent==='拒绝').click()")
            wait(lambda:js("state.turns[0].status==='done'"))
            assert js("state.turns[0].attachments.length===0")
            js("$('access').value='write'; $('access').dispatchEvent(new Event('change'))")
            wait(lambda:js("state.topics.find(t=>t.id===active).access==='write'"))
            js("location.reload()")
            wait(lambda:js("document.querySelector('#access:not([hidden])')?.value==='write'"))
            ch.send("生成话题文件")
            wait(lambda:js("state.turns.length===2 && state.turns[1].status==='done'"))
            assert js("state.topics.find(t=>t.id===active).root===null")
            js("[...document.querySelectorAll('.attachment-download')].find(b=>b.textContent.includes('下载文件')).click()")
            assert wait(lambda:(downloads/"notes.txt").read_bytes())==b"conversation file"
            def drop_twins(values):
                js("(()=>{const dt=new DataTransfer();for(const [s,t] of "+json.dumps(values)+
                   ")dt.items.add(new File([s],'same.txt',{lastModified:t}));$('composer').dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:dt}))})()")
            drop_twins([("A",100),("B",200)])
            js("location.reload()")
            wait(lambda:js("document.querySelectorAll('.missing-file').length===2"))
            drop_twins([("C",300)])
            assert js("document.querySelectorAll('.missing-file').length===2 && $('notice').textContent.includes('同名')")
            drop_twins([("B",200),("A",100)])
            assert js("AttachmentUI.prepare(active,state.connection.config).then(fs=>fs.map(f=>atob(f.data)))")==["A","B"]
            print("PASS standalone permission persists on reload; denied creation leaves no file; automatic creation downloads exact content")
            js("$('quit').click()")
            wait(lambda:not address.exists())
            print("PASS Chrome select/remove/drop, capability warning before send, four real text extractions, blank PDF notice, draft downloaded, originals unchanged, reload, multimodal wire payload, image follow-up, topic isolation.")
    finally:
        if chrome:chrome.terminate();chrome.wait(timeout=15)
        if address.exists():
            try:
                headers=api_headers(url,address.parent) if secured else {"X-Personalbot":"1"}
                req=urllib.request.Request(address.read_text()+"/api/quit",data=b"{}",headers=headers)
                urllib.request.urlopen(req,timeout=2).close()
            except OSError:pass
        if server.poll() is None:server.terminate();server.wait()
        model.shutdown()


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        exercise(Path(tmp), Path(sys.argv[1]).resolve() if len(sys.argv)>1 else None)

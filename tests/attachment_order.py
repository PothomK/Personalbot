import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    tid=server.dispatch("new",{})
    received=[]
    def model(cfg,messages,tools):
        text=messages[-1]["content"]
        received.append(json.loads(text.split("）：\n")[1].splitlines()[0]))
        return dict(role="assistant",content="收到文件")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def drop():
            js("""(()=>{
              const data=new DataTransfer();
              for (const [name,body,stamp] of [['same.txt','A',200],['log.md','HEADER'+'m'.repeat(98000),300],['same.txt','B',400]]) {
                data.items.add(new File([body],name,{lastModified:stamp}));
              }
              $('composer').dispatchEvent(new DragEvent('drop',{bubbles:true,dataTransfer:data}));
            })()""")
        def key(name,number,modifiers=0):
            for action in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=action,key=name,code=name,windowsVirtualKeyCode=number,modifiers=modifiers)
        def order():
            return js("AttachmentUI.prepare(active,state.connection.config).then(fs=>fs.map(f=>atob(f.data)[0]))")
        drop()
        js("document.querySelectorAll('.attachment-chip button:first-child')[2].click()")
        wait(lambda:js("$('attachmentText').textContent==='B'"))
        js("$('attachmentEarlier').click();$('attachmentEarlier').click()")
        assert js("$('attachmentIndex').textContent==='1 / 3' && $('attachmentText').textContent==='B'")
        assert order()==["B","A","H"]
        key("ArrowRight",39)
        wait(lambda:js("$('attachmentText').textContent==='A'"))
        key("ArrowRight",39)
        wait(lambda:js("$('attachmentText').textContent.startsWith('HEADER')"))
        js("$('attachmentPages').lastChild.click();$('attachmentEarlier').click()")
        assert js("$('attachmentStatus').textContent.includes('8001') && $('attachmentTitle').textContent==='log.md'")
        key("Escape",27)
        wait(lambda:js("!$('attachmentPreview').open && document.activeElement.textContent==='log.md'"))
        key("ArrowLeft",37,1)
        assert order()==["H","B","A"]
        assert js("document.activeElement.textContent==='log.md'")
        assert not received
        with server.db() as c:
            assert not c.execute("select 1 from attachments").fetchone()
            assert not c.execute("select 1 from turns where topic=?",(tid,)).fetchone()
        js("""(()=>{
            const files=document.querySelectorAll('.attachment-chip');
            const transfer=new DataTransfer();
            for(const [index,kind] of [[2,'dragstart'],[1,'dragover'],[1,'drop']]) {
              files[index].dispatchEvent(new DragEvent(kind,{bubbles:true,cancelable:true,dataTransfer:transfer}));
            }
        })()""")
        assert order()==["H","A","B"]
        tab.call("Page.reload")
        wait(lambda:js("document.querySelectorAll('.missing-file').length===3"))
        drop()
        assert order()==["H","A","B"]
        js("""window.realApi=api;api=async (n,a)=>{
          const result=await window.realApi(n,a);
          if (n==='preview_upload' && a.name==='log.md') await new Promise(r=>window.resumePreview=r);
          return result;
        };document.querySelector('.attachment-chip button').click()""")
        wait(lambda:js("!!window.resumePreview"))
        js("$('nextAttachment').click()")
        wait(lambda:js("$('attachmentText').textContent==='A'"))
        js("window.resumePreview();api=window.realApi")
        assert js("$('attachmentText').textContent==='A' && $('attachmentTitle').textContent==='same.txt'")
        js("$('attachmentPreview').close();$('question').value='按顺序核对';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1)?.answer==='收到文件'"))
        assert [i["name"] for i in received[0]]==["log.md","same.txt","same.txt"]
        with server.db() as c:
            assert [c.execute("select substr(body,1,1) from attachments where id=?",(i["id"],)).fetchone()[0]
                    for i in received[0]]==["H","A","B"]
        js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='放回输入框').click()")
        js("document.querySelector('#pendingFiles .attachment-open').click()")
        wait(lambda:js("$('attachmentText').textContent.startsWith('HEADER')"))
        js("$('attachmentLater').click();$('attachmentPreview').close()")
        tab.call("Page.reload")
        wait(lambda:js("document.querySelectorAll('#pendingFiles .attachment-open').length===3"))
        ids=js("AttachmentUI.prepare(active,state.connection.config).then(files=>files.map(f=>f.copy_id))")
        assert ids==[received[0][n]["id"] for n in (1,0,2)] and len(received)==1
    print("PASS local preview, order by keyboard, buttons and drag, stale read, twins, upload and reusing copies")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

import argparse
import base64
import os
from pathlib import Path
import tempfile
from zipfile import ZipFile

from attachment_flow import fixtures,IMAGE
from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    project=tmp/"project"
    assets=project/"资料"
    assets.mkdir(parents=True)
    fixtures(assets)
    tid=server.dispatch("new",dict(root=str(project)))
    image=assets/"pixel.png"
    for name in (".git",".ssh"):
        (project/name).mkdir()
        (project/name/"x.png").write_bytes(IMAGE)
    (project/"fake.png").write_text("<svg onload='alert(1)'/>")
    (tmp/"external.png").write_bytes(IMAGE)
    os.link(tmp/"external.png",project/"linked.png")
    with (project/"large.jpg").open("wb") as file:
        file.truncate(8*1024*1024+1)
    with ZipFile(project/"secret.docx","w") as doc:
        doc.writestr("word/document.xml",'<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:t>password=fixture-value</w:t></w:p></w:document>')
    for path in ("../external.png","linked.png",".git/x.png",".ssh/x.png","资料/original.py",
                 "large.jpg","fake.png","secret.docx","资料/pixel.png"):
        try:
            server.dispatch("workspace_media",dict(topic=tid,epoch=int(path=="资料/pixel.png"),path=path))
        except server.Notice:
            continue
        raise AssertionError(path)
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        js("""$('question').value='保留草稿';$('question').dispatchEvent(new Event('input'));browseProjectFiles();
            window.openItem=name=>$('workspaceFileList').querySelector('[aria-label="查看文件 '+name+'"]').click();
            window.closeCard=()=>$('attachmentPreview').querySelector('[data-close]').click()""")
        wait(lambda:js("!!document.querySelector('#workspaceFileList .directory')"))
        js("openItem('fake.png')")
        wait(lambda:js("$('attachmentStatus').textContent.includes('格式不符')"))
        assert js("$('workspaceMediaActions').hidden && $('imageViewport').hidden")
        js("closeCard();$('workspaceFileList').querySelector('.directory').click()")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        js("openItem('资料/pixel.png')")
        wait(lambda:js("$('attachmentMeta').textContent.includes('1 × 1') && !$('workspaceMediaActions').hidden"))
        assert js("""$('attachmentIndex').textContent==='3 / 4' && $('attachmentPreview').scrollWidth<=$('attachmentPreview').clientWidth &&
            !$('imageViewport').hidden && $('attachmentImage').src.startsWith('blob:') && !AttachmentUI.hasFiles(active)""")
        js("$('imageLarger').click();$('previousAttachment').click();$('previousAttachment').click()")
        wait(lambda:js("$('attachmentStatus').textContent.includes('OCR')"))
        assert js("$('imageViewport').hidden && !$('attachmentImage').hasAttribute('src') && $('attachmentText').hidden && $('previousAttachment').disabled")
        js("""closeCard();window.realMediaApi=api;api=async(name,args)=>{
            const result=await realMediaApi(name,args);
            if(name==='workspace_media' && args.path.endsWith('.docx')) await new Promise(resolve=>window.releaseDoc=resolve);
            return result;
        };openItem('资料/minutes.docx')""")
        wait(lambda:js("!!window.releaseDoc"))
        js("closeCard();openItem('资料/report.pdf')")
        wait(lambda:js("$('attachmentText').textContent.includes('paper result 93')"))
        js("releaseDoc();api=realMediaApi")
        assert js("$('attachmentText').textContent.includes('paper result 93') && $('attachmentTitle').textContent==='资料/report.pdf'")
        js("$('citeMedia').click()")
        assert js("$('question').value")== "保留草稿\n「资料/report.pdf」 "
        assert js("!document.querySelector('dialog[open]') && !AttachmentUI.hasFiles(active) && document.activeElement===$('question')")
        js("browseProjectFiles('minutes.docx')")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        js("openItem('资料/minutes.docx')")
        wait(lambda:js("$('attachmentText').textContent.includes('meeting room 14')"))
        original=(assets/"minutes.docx").read_bytes()
        (assets/"minutes.docx").write_bytes(b"replaced")
        js("$('attachMedia').click()")
        assert js("!document.querySelector('dialog[open]') && !!document.querySelector('#pendingFiles .attachment-chip')")
        prepared=js("AttachmentUI.prepare(active,state.connection.config)")
        assert prepared==[dict(name="minutes.docx",data=base64.b64encode(original).decode())]
        js("document.querySelector('#pendingFiles .attachment-open').click()")
        wait(lambda:js("$('attachmentText').textContent.includes('meeting room 14')"))
        assert js("$('workspaceMediaActions').hidden && $('attachmentMeta').textContent.includes('待发送')")
        js("closeCard();browseProjectFiles()")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.recent-file')"))
        js("""[...document.querySelectorAll('.recent-file')].find(el=>el.textContent.includes('pixel.png')).click()""")
        wait(lambda:js("!$('imageViewport').hidden"))
        image.unlink()
        js("$('attachMedia').click()")
        assert js("!!document.querySelector('#pendingFiles .image-chip') && !state.turns.length")
        assert js("AttachmentUI.prepare(active,{vision:true}).then(items=>items[1].data)")==base64.b64encode(IMAGE).decode()
        with server.db() as c:
            assert not c.execute("select 1 from attachments").fetchone()
            assert not c.execute("select 1 from turns").fetchone()
    print("PASS workspace documents and images, protected paths, stale preview, explicit citation and snapshot attachments")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

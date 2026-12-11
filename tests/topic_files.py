import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    other=server.dispatch("state",{})["active"]
    tid=server.dispatch("new",{})
    scope=dict(topic=tid,epoch=0)
    with server.db() as c:
        def insert(topic,index):
            return c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                             (topic,f"测试 {index}","已完成")).lastrowid
        def file(turn,name,draft=0):
            body=f"第 {turn} 轮内容"
            return c.execute("""insert into attachments(turn,name,draft,kind,mime,data,body)
                values(?,?,?,'text','text/plain',?,?)""",(turn,name,draft,body.encode(),body)).lastrowid
        file(insert(other,0),"隔离.md")
        oldest=insert(tid,0)
        first=file(oldest,"存档 İndex.md")
        for i in range(1,161):
            turn=insert(tid,i)
            if i<85:
                file(turn,f"记录-{i:02d}.md",i%3)
        newest=file(turn,"上传文件.md")
        revision=file(turn,"修改稿.md",1)
        generated=file(turn,"结果.md",2)
    def index(**extra):
        return server.dispatch("topic_files",dict(scope,**extra))
    assert server.dispatch("state",{})["has_attachments"]
    items=[]
    result=index()
    while True:
        items.extend(result["files"])
        if not result["more"]:
            break
        result=index(cursor=[items[-1]["turn"],items[-1]["id"]])
    assert [r["id"] for r in items]==list(range(generated,first-1,-1))
    assert set(items[0])=={"id","turn","name","draft","kind","size"}
    assert not index(query="隔离")["files"]
    assert not index(query="第 ")["files"]
    assert index(query="INDEX")["files"]==[items[-1]]
    assert index(source="revision")["files"][0]["id"]==revision
    for bad in (dict(query=True),dict(query="a"*201),dict(epoch=4),dict(source="files"),
                dict(cursor=[0,1]),dict(cursor=[3,False]),dict(cursor=[])):
        try:
            index(**bad)
        except server.Notice:
            continue
        raise AssertionError(bad)
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=660,deviceScaleFactor=1,mobile=True)
        def open_files():
            js("$('showTopicFiles').click()")
            wait(lambda:js("$('topicFiles').open && $('topicFileList').childElementCount===40"))
            assert js("$('topicFiles').scrollWidth<=$('topicFiles').clientWidth && document.activeElement===$('topicFileQuery')")
        def filter_name(name):
            js("$('topicFileQuery').value="+json.dumps(name)+";$('topicFileQuery').dispatchEvent(new Event('input'))")
        def source(kind,count):
            js(f"$('topicFileSource').value='{kind}';$('topicFileSource').dispatchEvent(new Event('change'))")
            wait(lambda:js(f"$('topicFileList').childElementCount==={count}"))
        js("$('question').value='保留输入';$('question').dispatchEvent(new Event('input'))")
        open_files()
        js("$('moreTopicFiles').click()")
        wait(lambda:js("$('topicFileList').childElementCount===80"))
        js("$('moreTopicFiles').click()")
        wait(lambda:js("$('topicFileList').childElementCount===88 && $('moreTopicFiles').hidden"))
        js("$('topicFileList').lastChild.querySelector('input').click()")
        source("generated",29)
        assert js("!$('topicFileList').querySelector('input')")
        downloads=tmp/"downloads"
        downloads.mkdir()
        tab.call("Browser.setDownloadBehavior",behavior="allow",downloadPath=str(downloads))
        js("$('topicFileList').querySelector('[aria-label^=下载]').click()")
        wait(lambda:(downloads/"结果.md").is_file())
        assert (downloads/"结果.md").read_text(encoding="utf8")==f"第 {turn} 轮内容"
        js("$('topicFileList').querySelector('.topic-file-name').click()")
        wait(lambda:js("$('attachmentTitle').textContent==='结果.md' && $('attachmentText').textContent.includes('轮内容')"))
        js("$('nextAttachment').click()")
        wait(lambda:js("$('attachmentTitle').textContent==='记录-83.md'"))
        js("$('attachmentPreview').close()")
        source("upload",30)
        assert js("$('topicFileList').lastChild.querySelector('input').checked")
        js("$('topicFileList').querySelector('input').click();$('attachSelection').click()")
        wait(lambda:js("!$('topicFiles').open && document.querySelectorAll('.attachment-chip').length===2"))
        assert js("$('question').value==='保留输入' && document.activeElement===$('question')")
        assert js("AttachmentUI.prepare(active,state.connection.config)")==[{"copy_id":first},{"copy_id":newest}]
        open_files()
        js("""window.savedApi=api;api=async(name,args)=>{
            const result=await savedApi(name,args);
            if(name==='topic_files' && args.query==='结果') await new Promise(ok=>window.releaseQuery=ok);
            return result;
        }""")
        filter_name("结果")
        wait(lambda:js("typeof window.releaseQuery==='function'"))
        filter_name("index")
        wait(lambda:js("$('topicFileList').textContent.includes('存档')"))
        js("api=savedApi;releaseQuery()")
        assert js("$('topicFileList').childElementCount===1 && $('topicFileList').querySelector('input').disabled")
        js("$('topicFileList').querySelector('[aria-label^=定位]').click()")
        wait(lambda:js(f"!!historical && document.activeElement.id==='attachment-{first}'"))
        js("$('returnToLive').click()")
        wait(lambda:js("!historical"))
        open_files()
        js("select("+str(other)+")")
        wait(lambda:js(f"active==={other} && !$('topicFiles').open"))
        wait(lambda:js("!$('topicFileList').childElementCount"))
        server.dispatch("archive",dict(topic=tid,archived=True))
        js("select("+str(tid)+")")
        wait(lambda:js(f"active==={tid} && $('composer').hidden"))
        open_files()
        assert js("!$('topicFileList').querySelector('input') && $('attachSelection').hidden")
    print("PASS topic file index, pagination, scopes, previews, draft order, late response, original message and archive")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

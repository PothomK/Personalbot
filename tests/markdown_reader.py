import argparse
import os
from pathlib import Path
import tempfile

from attachment_flow import IMAGE
from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    project=tmp/"project"
    docs=project/"docs"
    docs.mkdir(parents=True)
    tid=server.dispatch("new",dict(root=str(project)))
    scope=dict(topic=tid,epoch=0)
    file=docs/"说明.MD"
    path="docs/说明.MD"
    text="""# 说明 🌲

[末节](#再次检查-1) · [源文件](../sample%20app.py#L32) · [不存在](../missing.py)

[越界](../../outside.md) · [拒绝](../.git/password.txt) · [危险](javascript:alert(1))

<script>window.badMarkdown=true</script>

![本机图片](./sample.png)

![远程](https://example.invalid/a.png)

| 选项 | 结果 |
| --- | --- |
| 甲 | 测试 |

```python
print('你好')
```

## 再次检查

"""+"测试段落。\n\n"*60+"## 再次检查\n\n[返回顶部](#说明-)\n"
    file.write_bytes(b"\xef\xbb\xbf"+text.replace("\n","\r\n").encode())
    (docs/"sample.png").write_bytes(IMAGE)
    (project/"sample app.py").write_text("print(1)\n"*38,encoding="utf8")
    line=text.count("\n",0,text.rfind("## 再次检查"))+1
    def render():
        version=server.dispatch("workspace_preview",dict(scope,path=path))["version"]
        return server.dispatch("workspace_markdown",dict(scope,path=path,version=version))
    assert render()==text
    original=file.read_bytes()
    for tail in (b"x"*262144,b"\n"*9999,b"password=fixture-value",b"\xff",b"\0"):
        file.write_bytes(original+tail)
        try:
            render()
        except server.Notice:
            continue
        raise AssertionError("unbounded or sensitive preview")
    file.write_bytes(original)
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js=tab.js
        js("""$('question').value='保留草稿';$('question').dispatchEvent(new Event('input'));
           window.md=()=>document.querySelector('.preview-document').click();
           window.link=text=>[...$('documentBody').querySelectorAll('.md-local')].find(el=>el.textContent.includes(text)).click();
           browseProjectFiles('说明')""")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        js("$('workspaceFileList').querySelector('.file').click()")
        wait(lambda:js("!!document.querySelector('.preview-document')"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="V",code="KeyV",windowsVirtualKeyCode=86,modifiers=10)
        wait(lambda:js("$('markdownReader').open && $('documentSections').options.length===4"))
        assert js("""!window.badMarkdown && !$('documentBody').querySelector('script,img,iframe') &&
            $('documentBody').querySelectorAll('a').length===1 &&
            $('documentBody').querySelector('a').href==='https://example.invalid/a.png' &&
            !performance.getEntriesByType('resource').some(r=>r.name.includes('example.invalid')) &&
            $('documentBody').textContent.includes('<script>') && $('documentBody').querySelector('.syntax-string') &&
            $('documentBody').querySelectorAll('.md-local').length===5""")
        js("$('documentBody').querySelector('.md-table-tools button').click()")
        assert js("$('tableReader').open && $('tableViewport').textContent.includes('测试')")
        js("$('tableReader').close();link('本机图片')")
        wait(lambda:js("!$('imageViewport').hidden && $('attachmentImage').naturalWidth===1"))
        js("$('attachmentPreview').close();link('不存在')")
        wait(lambda:js("!!$('documentStatus').textContent"))
        assert js("$('markdownReader').open && !$('documentBody').hidden && currentSource.path==='docs/说明.MD'")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=620,deviceScaleFactor=1,mobile=True)
        js("link('末节')")
        wait(lambda:js("$('documentSections').selectedIndex===3"))
        assert js("$('documentSource').title")==f"定位到第 {line} 行"
        assert js("$('markdownReader').scrollWidth<=$('markdownReader').clientWidth && $('documentBody').scrollWidth<=$('documentBody').clientWidth")
        js("$('documentSource').click()")
        wait(lambda:js("!$('markdownReader').open && $('sourceSheet').open"))
        assert js("Number(document.activeElement.textContent)")==line
        js("md()")
        wait(lambda:js("$('markdownReader').open && $('documentSections').selectedIndex===3"))
        js("link('返回顶部')")
        wait(lambda:js("$('documentBody').scrollTop===0"))
        js("link('源文件')")
        wait(lambda:js("!$('markdownReader').open && currentSource.path==='sample app.py'"))
        assert js("Number(document.activeElement.textContent)===32 && sourceTabs.size===2")
        js("switchSource(sourceTabs.get('docs/说明.MD'))")
        js("md()")
        wait(lambda:js("$('documentSections').selectedIndex===3"))
        file.write_text("# 文件已变化\n",encoding="utf8")
        js("$('documentSource').click()")
        wait(lambda:js("$('documentStatus').textContent.includes('已变化')"))
        js("$('markdownReader').close();md()")
        wait(lambda:js("$('documentStatus').textContent.includes('已变化') && $('documentBody').hidden"))
        js("$('markdownReader').close();$('closeSource').click()")
        js("preview(null,'docs/说明.MD',null,$('plus'))")
        js("""window.oldApi=api;api=async(name,args)=>{
            const result=await oldApi(name,args);
            if(name==='workspace_markdown') await new Promise(r=>window.finishDoc=r);
            return result;
        };md()""")
        wait(lambda:js("!!window.finishDoc"))
        js("$('markdownReader').close();$('closeSource').click();finishDoc();api=oldApi")
        wait(lambda:js("!$('documentBody').childElementCount && !$('markdownReader').open"))
        assert js("$('question').value==='保留草稿' && !state.turns.length && !AttachmentUI.hasFiles(active)")
        js("preview(null,'docs/说明.MD',null,$('plus'))")
        js("md()")
        wait(lambda:js("$('documentBody').textContent.includes('文件已变化')"))
        other=tmp/"other"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        js("refresh(active)")
        wait(lambda:js("!$('markdownReader').open && !$('sourceSheet').open && !$('documentBody').childElementCount"))
    print("PASS Markdown preview, outline, duplicate anchors, tables, local image and source links, guarded document and stale response")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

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
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    root=tmp/"quick"
    folder=root/"src"
    folder.mkdir(parents=True)
    lines=[f"value = {number}" for number in range(1,111)]
    (folder/"main.py").write_text("\n".join(lines),encoding="utf8")
    (folder/"demo test.py").write_text("line 1\nline 2\n",encoding="utf8")
    (folder/"config.txt").write_text("ordinary\n"*30+"api_key: fixture-secret\n",encoding="utf8")
    (root/".env").write_text("HIDDEN",encoding="utf8")
    (root/".git").mkdir()
    (root/".git"/"FilePickerKeys.py").touch()
    (folder/"FilePickerKeys.pem").touch()
    (folder/"FilePickerKeys.py").write_text("one\ntwo\n",encoding="utf8")
    for i in range(89):
        (folder/f"file-picker-{i:02}.py").touch()
    other=server.dispatch("new",dict(root=str(root)))
    tid=server.dispatch("new",dict(root=str(root)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyP" if name=="p" else name,modifiers=modifiers,
                         windowsVirtualKeyCode={"Enter":13,"ArrowUp":38,"ArrowDown":40,"Escape":27}.get(name,0),
                         text="\r" if name=="Enter" and kind=="keyDown" else "")
        def show():
            key("p",2)
            wait(lambda:js("$('workspaceFiles').open && document.activeElement===$('fileQuery')"))
        def query(text):
            js("$('fileQuery').focus();$('fileQuery').value="+json.dumps(text)+";$('fileQuery').dispatchEvent(new Event('input'))")
        def close():
            js("$('workspaceFiles').querySelector('[data-close]').click()")
        def recent():
            return js("[...document.querySelectorAll('.recent-file')].map(row=>row.firstChild.textContent)")
        js("$('question').value='我的草稿';$('question').dispatchEvent(new Event('input'));$('question').focus()")
        show()
        query("fpk")
        wait(lambda:js("!!document.querySelector('.approximate-files')"))
        def suggestions():
            return js("[...$('workspaceFileList').querySelectorAll('.file')].map(b=>b.textContent)")
        assert len(suggestions())==80 and suggestions()[0]=="src/FilePickerKeys.py"
        (root/"fpk.txt").touch()
        js("document.querySelector('.more-files').click()")
        wait(lambda:len(suggestions())==90)
        assert suggestions()[1:]==[f"src/file-picker-{i:02}.py" for i in range(89)]
        query("fpk")
        wait(lambda:suggestions()==["fpk.txt"])
        assert not js("!!document.querySelector('.approximate-files')")
        (root/"fpk.txt").unlink()
        (root/"fpk").mkdir()
        query("fpk:2")
        wait(lambda:js("!!document.querySelector('.approximate-files')"))
        assert suggestions()[0]=="src/FilePickerKeys.py第 2 行"
        assert not js("!!$('workspaceFileList').querySelector('.directory')")
        assert js("api('file_suggestions',{topic:active,epoch:0,prefix:'fpk',files_only:true})")==[name.split("第")[0] for name in suggestions()]
        query("main.py:14-68")
        key("Enter")
        wait(lambda:js("!sourceDrawer.hidden && $('sourcePath').textContent==='src/main.py · 第 14–68 行'"))
        assert js("document.querySelectorAll('#source .source-selected').length===27 && $('question').value==='我的草稿'")
        js("window.tool=label=>[...$('sourceTools').querySelectorAll('button')].find(b=>b.textContent.includes(label)).click();tool('下段')")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('value = 41')"))
        show()
        query("demo")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        close()
        wait(lambda:js("$('fileQuery').value==='main.py:14-68'"))
        assert js("!sourceDrawer.hidden && $('source').firstElementChild.textContent.includes('value = 41')")
        js("tool('回到指定行')")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('value = 14')"))
        js("window.copied='';navigator.clipboard.writeText=async text=>{window.copied=text};$('moreSource').click()")
        wait(lambda:js("document.activeElement.textContent==='复制选中行'"))
        key("ArrowDown")
        assert js("document.activeElement.textContent")=="复制代码片段"
        key("ArrowUp")
        assert js("document.activeElement.textContent")=="复制选中行"
        key("Enter")
        wait(lambda:js("!!window.copied"))
        assert js("window.copied")=="\n".join(lines[13:68])
        key("Escape")
        js("tool('返回文件列表')")
        assert js("document.activeElement.matches('.file') && $('fileQuery').value==='main.py:14-68'")
        query("main.py:5")
        key("Enter")
        query(r"src\demo test.py:2")
        wait(lambda:js("document.querySelector('#workspaceFileList .file small')?.textContent==='第 2 行'"))
        assert js("$('workspaceFiles').open && sourceDrawer.hidden")
        key("ArrowDown")
        assert js("document.activeElement.matches('.file')")
        js("document.activeElement.click()")
        wait(lambda:js("!sourceDrawer.hidden && $('sourcePath').textContent.includes('demo test.py')"))
        js("tool('到输入框')")
        assert js("$('question').value")== "我的草稿\n「src/demo test.py」第 2 行 "
        tab.call("Page.reload")
        wait(lambda:js("!!window.browseProjectFiles && $('question').value.includes('我的草稿')"))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=690,deviceScaleFactor=1,mobile=True)
        show()
        wait(lambda:len(recent())==2)
        assert recent()==["src/demo test.py","src/main.py"]
        assert js("$('workspaceFiles').scrollWidth<=$('workspaceFiles').clientWidth")
        key("ArrowDown")
        key("ArrowDown")
        assert js("document.activeElement.textContent.includes('14–68')")
        js("document.activeElement.click()")
        wait(lambda:js("$('sourceSheet').open && $('sourceTools').textContent.includes('引用第 14–68 行')"))
        js("$('moreSource').click()")
        wait(lambda:js("$('sourceMenu').contains(document.activeElement)"))
        assert js("""(()=>{
            const rect=$('sourceMenu').getBoundingClientRect();
            return rect.left>=0 && rect.top>=0 && rect.right<=innerWidth && rect.bottom<=innerHeight;
        })()""")
        key("End")
        assert js("document.activeElement.matches('.source-changes')")
        key("Escape")
        assert js("$('sourceSheet').open && document.activeElement===$('moreSource')")
        js("$('closeSource').click()")
        show()
        wait(lambda:len(recent())==2)
        assert recent()[0]=="src/main.py"
        for invalid in ("main.py:0","main.py:5-3","../main.py:2",".git/x:1"):
            query(invalid)
            wait(lambda:js("!!$('workspaceFileList').querySelector('p') && !$('workspaceFileList').querySelector('button')"))
        query(".env:1")
        wait(lambda:js("$('workspaceFileList').textContent.includes('没有匹配')"))
        for path in ("main.py:111","main.py:1-111","config.txt:1-31"):
            query(path)
            key("Enter")
            wait(lambda:js("$('workspaceFiles').open && document.activeElement.matches('.file')"))
            assert js("sourceDrawer.hidden && !$('notice').textContent.includes('fixture-secret')")
            js("$('fileQuery').focus()")
        query("")
        wait(lambda:len(recent())==2)
        assert "src/config.txt" not in recent()
        close()
        js(f"refresh({other})")
        show()
        wait(lambda:js("!!$('workspaceFileList').querySelector('.directory')"))
        assert not recent()
        close()
        js(f"refresh({tid})")
        show()
        wait(lambda:len(recent())==2)
        js("document.querySelector('.recent-files h3 button').click()")
        assert not recent() and js("document.activeElement===$('fileQuery')")
        query("main.py:15")
        key("Enter")
        wait(lambda:js("$('sourceSheet').open"))
        destination=tmp/"next"
        destination.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(destination)))
        js("refresh(active)")
        wait(lambda:js("sourceDrawer.hidden"))
        show()
        wait(lambda:js("$('workspaceFileList').textContent.includes('没有匹配')"))
        assert not recent() and not js("state.turns.length")
    print("PASS Ctrl+P range preview, early Enter, cross-page copy, draft, recent files, mobile, scope and secret guards")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

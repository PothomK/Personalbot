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
    project=tmp/"project"
    folder=project/"src"
    folder.mkdir(parents=True)
    key="Literal[needle]."
    source=folder/"main.txt"
    source.write_text("上下文\n"*110+" "*350+key+" 结果\n末行",encoding="utf-8")
    (folder/".env").write_text(key+" hidden",encoding="utf-8")
    (folder/"config.txt").write_text(key+" api_key: fixture-secret",encoding="utf-8")
    (project/"outside.txt").write_text(key+" 不在所选目录",encoding="utf-8")
    (folder/"many.txt").write_text("Sample common line\n"*35)
    code="const value = '示例';\n/* 第一行\n   第二行 */\nvalue;\nconst html = '<b>literal</b>';"
    (folder/"sample.js").write_text(code,encoding="utf-8")
    tid=server.dispatch("new",dict(root=str(project)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def search(text):
            js("$('fileQuery').value="+json.dumps(text)+";$('fileQuery').dispatchEvent(new Event('input'));$('searchFileText').click()")
            wait(lambda:js("!$('searchFileText').disabled"))
        def browse():
            js("$('plus').click();$('browseFiles').click()")
            wait(lambda:js("!!$('workspaceFileList').querySelector('.directory')"))
            js("$('workspaceFileList').querySelector('.directory').click();$('fileLookupMode').value='text';$('fileLookupMode').dispatchEvent(new Event('change'))")
        js(r"""$('question').value='/files src\\main.txt';$('question').dispatchEvent(new Event('input'));$('send').click()""")
        wait(lambda:js("$('workspaceFiles').open && $('workspaceFileList').textContent.includes('main.txt')"))
        assert js("$('fileQuery').value==='src/main.txt' && !$('question').value && !state.turns.length")
        js("$('workspaceFiles').querySelector('[data-close]').click();$('question').value='讨论这段实现';$('question').dispatchEvent(new Event('input'))")
        browse()
        search("common line")
        assert js("$('workspaceFileList').querySelectorAll('.file-match').length===25 && !!document.querySelector('.more-matches')")
        js("document.querySelector('.more-matches').click()")
        wait(lambda:js("$('workspaceFileList').querySelectorAll('.file-match').length===35"))
        assert js("!document.querySelector('.more-matches') && document.activeElement.firstElementChild.textContent==='src/many.txt:26'")
        js("document.activeElement.click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('sourcePath').textContent.includes('L26')"))
        js("[...$('sourceTools').children].find(b=>b.textContent==='返回文件列表').click()")
        assert js("$('workspaceFiles').open && document.activeElement.firstElementChild.textContent==='src/many.txt:26'")
        (folder/"next.txt").write_text("跨文件 common line", encoding="utf8")
        search("common line")
        js("document.querySelectorAll('.file-match')[24].click()")
        wait(lambda:js("!$('sourceMatches').hidden && $('sourceMatchCount').textContent==='25 / 25+'"))
        def step(back=False):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key="F3",code="F3",modifiers=8 if back else 0,windowsVirtualKeyCode=114)
        step()
        wait(lambda:js("$('sourceMatchCount').textContent==='26 / 36' && $('sourcePath').textContent.includes('L26')"))
        assert js("document.activeElement===$('nextSourceMatch') && $('source').querySelector('mark').textContent==='common line'")
        js("$('openSourceFind').click();$('sourceQuery').value='sample';$('sourceQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('sourceCount').textContent==='1 / 35' && $('sourceMatches').hidden"))
        js("$('closeSourceFind').click()")
        assert js("!$('sourceMatches').hidden && $('sourceMatchCount').textContent==='26 / 36'")
        step(True)
        wait(lambda:js("$('sourceMatchCount').textContent==='25 / 36'"))
        js("[...$('sourceTools').children].find(b=>b.textContent==='返回文件列表').click()")
        assert js("$('workspaceFiles').open && document.activeElement.firstElementChild.textContent==='src/many.txt:25'")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=700,deviceScaleFactor=1,mobile=True)
        js("document.querySelectorAll('.file-match')[34].click()")
        wait(lambda:js("$('sourceSheet').open && $('sourceMatchCount').textContent==='35 / 36'"))
        js("$('nextSourceMatch').click()")
        wait(lambda:js("$('sourcePath').textContent==='src/next.txt · L1' && $('nextSourceMatch').disabled"))
        assert js("$('sourceSheet').scrollWidth<=320 && document.querySelector('aside').scrollWidth<=320")
        assert js("$('source').querySelector('mark').textContent==='common line' && $('question').value==='讨论这段实现'")
        js("[...$('sourceTools').children].find(b=>b.textContent==='返回文件列表').click()")
        assert js("document.activeElement.firstElementChild.textContent==='src/next.txt:1' && $('workspaceFiles').open")
        assert js("document.activeElement.getBoundingClientRect().bottom<=$('workspaceFileList').getBoundingClientRect().bottom+1")
        tab.call("Emulation.clearDeviceMetricsOverride")
        search(key.lower())
        assert js("$('workspaceFileList').querySelectorAll('.file-match').length") == 1
        assert js("$('workspaceFileList').querySelector('small').textContent").endswith(key+" 结果")
        js("$('workspaceFileList').querySelector('button').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').querySelector('.line')?.textContent.includes('结果')"))
        assert js("$('sourcePath').textContent.includes('L111') && $('sourceComparison').textContent.includes('匹配')")
        assert js("$('sourceMatches').hidden")
        assert js("$('source').querySelector('mark').textContent")==key
        assert js("""(()=>{const mark=$('source').querySelector('mark').getBoundingClientRect(),
            pane=$('source').getBoundingClientRect();return mark.left>=pane.left && mark.right<=pane.right})()""")
        js("$('source').querySelector('.source-gutter').focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="ArrowUp",code="ArrowUp",modifiers=8,windowsVirtualKeyCode=38)
        wait(lambda:js("document.activeElement.getAttribute('aria-label')==='选择第 110 行'"))
        assert js("$('sourceTools').textContent.includes('引用第 110–111 行到输入框')")
        js("Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>window.sourceCopy=value}})")
        def copy_selection():
            js("[...$('sourceMenu').children].find(b=>b.textContent==='复制选中行').click()")
        copy_selection()
        wait(lambda:js("window.sourceCopy!==undefined"))
        assert js("window.sourceCopy")=="上下文\n"+" "*350+key+" 结果"
        source.write_text("外部修改\n"+source.read_text(encoding="utf-8"),encoding="utf-8")
        previous=js("window.sourceCopy")
        js("[...$('sourceMenu').children].find(b=>b.textContent==='已复制选中行').click()")
        wait(lambda:js("$('notice').textContent.includes('文件已变化')"))
        assert js("window.sourceCopy")==previous
        source.write_text("上下文\n"*110+" "*350+key+" 结果\n末行",encoding="utf-8")
        js("[...$('sourceTools').children].find(b=>b.textContent==='返回文件列表').click()")
        assert js("$('workspaceFiles').open && document.activeElement.matches('.file-match')")
        assert js("$('fileQuery').value")==key.lower()
        js("document.activeElement.click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').querySelector('mark')?.textContent.includes('needle')"))
        js("[...$('sourceTools').children].find(b=>b.textContent==='引用第 111 行到输入框').click()")
        assert js("$('question').value")=="讨论这段实现\n「src/main.txt」第 111 行 "
        assert js("!state.turns.length")
        browse()
        search(key)
        source.write_text("改变后\n"*115,encoding="utf-8")
        js("$('workspaceFileList').querySelector('button').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('sourceComparison').textContent.includes('当前行未找到')"))
        assert js("!$('source').querySelector('.line')")
        assert js(f"api('workspace_search',{{topic:{tid},epoch:99,query:'x'}}).then(()=>false,()=>true)")
        js("$('closeSource').click()")
        browse()
        search("const value")
        js("$('workspaceFileList').querySelector('button').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && !!$('source').querySelector('mark .syntax-keyword')"))
        assert js("$('source').querySelector('mark').textContent")=="const value"
        assert js("[...$('source').querySelectorAll('.syntax-comment')].map(n=>n.textContent)")==["/* 第一行","   第二行 */"]
        assert js("getComputedStyle($('source').querySelector('.syntax-keyword')).display")=="inline"
        assert not js("!!$('source').querySelector('b')")
        js("[...$('sourceMenu').children].find(b=>b.textContent==='复制代码片段').click()")
        assert js("window.sourceCopy")==code
        js("$('source').children[1].firstElementChild.click();$('source').children[2].firstElementChild.dispatchEvent(new MouseEvent('click',{shiftKey:true}))")
        copy_selection()
        assert js("window.sourceCopy")=="/* 第一行\n   第二行 */"
        def resize(width):
            tab.call("Emulation.setDeviceMetricsOverride",width=width,height=844,deviceScaleFactor=1,mobile=True)
        resize(390)
        wait(lambda:js("$('sourceSheet').matches(':modal')"))
        js("$('question').focus()")
        assert js("document.activeElement.closest('aside') && document.documentElement.scrollWidth<=innerWidth")
        js("$('source').querySelector('button').focus()")
        resize(1100)
        wait(lambda:js("!$('sourceSheet').open && !!document.querySelector('body > aside:not([hidden])')"))
        assert js("document.activeElement.matches('.source-gutter')")
        js("$('question').focus()")
        assert js("document.activeElement===$('question')")
        resize(390)
        wait(lambda:js("$('sourceSheet').open"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="Escape",code="Escape",windowsVirtualKeyCode=27)
        wait(lambda:js("!$('sourceSheet').open && document.querySelector('aside').hidden"))
        assert js("document.activeElement===$('plus')")
        bulk=project/"zz-bulk"
        bulk.mkdir()
        for i in range(800):
            (bulk/f"{i:03d}.txt").touch()
        (bulk/"last.txt").write_text("hit after 800",encoding="utf-8")
        args=dict(topic=tid,epoch=js("state.topics.find(t=>t.id===active).epoch"),folder="zz-bulk/",query="hit after")
        page=server.dispatch("workspace_search",args)
        assert not page["matches"] and page["scan_limit"]
        (bulk/"001.txt").unlink()
        tail=server.dispatch("workspace_search",dict(args,after=page["after"]))
        assert not tail["truncated"] and tail["matches"][0]["path"]=="zz-bulk/last.txt"
        try:
            server.dispatch("workspace_search",dict(args,after=page["after"],folder="src/"))
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted a cursor from another folder")
    print("PASS bounded folder search, changed file, highlighted multiline source, exact copy and original draft")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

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
    root=tmp/"repo"
    root.mkdir()
    first=root/"first.py"
    rows=[f"value = {i}" for i in range(1,181)]
    rows[96]="def target():"
    first.write_text("\n".join(rows),encoding="utf8")
    (root/"next.txt").write_text("one\nsecond\nthird",encoding="utf8")
    other=server.dispatch("new",dict(root=str(root)))
    server.dispatch("new",dict(root=str(root)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)

        def key(name,mods=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name,modifiers=mods,
                         windowsVirtualKeyCode={"ArrowLeft":37,"ArrowRight":39,"Enter":13,"Escape":27}.get(name,0))

        def pick(path):
            js("browseProjectFiles("+json.dumps(path)+")")
            wait(lambda:js("!!document.querySelector('#workspaceFileList .file')"))
            js("document.querySelector('#workspaceFileList .file').click()")
            name=path.split(":")[0]
            wait(lambda:js("!$('workspaceFiles').open && !sourceDrawer.hidden && currentSource.path==="+json.dumps(name)))

        def at(line):
            wait(lambda:js(f"!pendingSourceTab && currentSource.selection.edge==={line}"))

        def jump(line):
            js(f"""{{const field=$('sourceTools').querySelector('.line-jump input');
                $('sourceTools').querySelector('.jump-toggle').click();
                field.value='{line}';field.form.requestSubmit()}}""")
            at(line)

        pick("first.py:14-68")
        assert js("$('sourceHistory').hidden")
        js("$('wrapSource').click();document.querySelector('.source-symbols').click()")
        wait(lambda:js("!!$('symbolList').firstElementChild"))
        key("Enter")
        at(97)
        assert js("!$('sourceBack').disabled && $('sourceForward').disabled")
        key("ArrowLeft",1)
        at(68)
        assert js("currentSource.selection.base===14 && $('source').querySelectorAll('.source-selected').length===27")
        assert js("$('sourceBack').disabled && document.activeElement===$('sourceForward')")
        key("ArrowRight",1)
        at(97)
        assert js("$('source').querySelector('.line').textContent.includes('def target') && currentSource.wrap")
        js("$('openSourceFind').click();$('sourceQuery').value='value = 17';$('sourceQuery').dispatchEvent(new Event('input'))")
        at(17)
        key("Enter")
        at(170)
        assert js("$('sourceCount').textContent")=="2 / 11"
        pick("next.txt:2")
        at(2)
        js("$('sourceBack').click()")
        at(170)
        assert js("!$('sourceFind').hidden && $('sourceCount').textContent==='2 / 11' && !!$('source').querySelector('mark')")
        js("$('sourceBack').click()")
        at(97)
        assert js("$('sourceFind').hidden && currentSource.wrap")
        jump(120)
        assert js("$('sourceForward').disabled")
        js("""window.originalFetch=window.fetch;
            window.fetch=async(url,...rest)=>{
              window.fetch=window.originalFetch;
              await new Promise(resolve=>window.releaseHistory=resolve);
              const response=await window.originalFetch(url,...rest);
              window.historyResponse=await response.clone().json();
              return response;
            };
            $('sourceBack').click()""")
        wait(lambda:js("typeof window.releaseHistory==='function'"))
        jump(145)
        js("window.releaseHistory()")
        wait(lambda:js("!!window.historyResponse && !pendingSourceTab"))
        assert js("currentSource.selection.edge===145 && $('sourceForward').disabled")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=700,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("$('sourceSheet').open"))
        js("$('sourceBack').click()")
        at(120)
        assert js("sourceDrawer.scrollWidth<=sourceDrawer.clientWidth && $('sourceSheet').open")
        js("$('sourceForward').click()")
        at(145)
        pick("next.txt:3")
        at(3)
        first.write_text("new version",encoding="utf8")
        js("$('sourceBack').click()")
        wait(lambda:js("currentSource.path==='first.py' && !pendingSourceTab"))
        assert js("$('source').textContent.includes('new version') && !$('sourceTools').textContent.includes('145')")
        assert js("currentSource.selection.base===null && $('notice').textContent.includes('文件已变化')")
        js("$('sourceTabs').querySelectorAll('.close-tab')[1].click()")
        assert js("$('sourceHistory').hidden && $('sourceTabs').hidden")
        pick("next.txt:2")
        at(2)
        assert js("!$('sourceHistory').hidden")
        js(f"select({other})")
        assert js("$('sourceHistory').hidden && !$('sourceSheet').open && !$('sourceBack').title.includes('first.py')")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),cli.parse_args().package)

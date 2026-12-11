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
    for folder in ("lib","src"):
        (root/folder).mkdir(parents=True)
    source=root/"src"/"main.py"
    rows=[f"value = {i}" for i in range(1,121)]
    source.write_text("\n".join(rows),encoding="utf8")
    (root/"lib"/"main.py").write_text("def alpha():\n    return alpha\n#"+"x"*840+" alpha\n",encoding="utf8")
    (root/"sample.js").write_text("const ok = true;\n",encoding="utf8")
    (root/"config.txt").write_text('{"password":"fixture-secret"}',encoding="utf8")
    other=server.dispatch("new",dict(root=str(root)))
    server.dispatch("new",dict(root=str(root)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyP" if name=="p" else name,modifiers=modifiers)
        def pick(name,shortcut=False):
            if shortcut:
                key("p",2)
            elif js("sourceDrawer.hidden"):
                js("browseProjectFiles()")
            else:
                js("$('openAnotherSource').click()")
            wait(lambda:js("$('workspaceFiles').open && document.activeElement===$('fileQuery')"))
            js("$('fileQuery').value="+json.dumps(name)+";$('fileQuery').dispatchEvent(new Event('input'))")
            key("Enter")
        def opened(name):
            wait(lambda:js("!$('workspaceFiles').open && !sourceDrawer.hidden && $('sourcePath').textContent.startsWith("+json.dumps(name)+")"))
        js("""window.tabAt=i=>$('sourceTabs').querySelectorAll('[aria-pressed]')[i];
            window.tool=label=>[...$('sourceTools').querySelectorAll('button')].find(b=>b.textContent.includes(label)).click();
            $('question').value='保留此草稿';$('question').dispatchEvent(new Event('input'))""")
        pick("src/main.py:12-70")
        opened("src/main.py")
        js("tool('下段')")
        wait(lambda:js("$('source').textContent.includes('value = 39')"))
        expected=js("sourceDrawer.scrollTop=96;sourceDrawer.scrollTop")
        pick("lib/main.py")
        opened("lib/main.py")
        assert js("tabAt(0).textContent==='src/main.py' && tabAt(1).textContent==='lib/main.py'")
        js("$('openSourceFind').click();$('sourceQuery').value='alpha';$('sourceQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('sourceCount').textContent==='1 / 3'"))
        key("Enter")
        wait(lambda:js("$('sourceCount').textContent==='2 / 3'"))
        js("""window.fetchOriginal=window.fetch;
            window.fetch=async (url,...args)=>{
              if (String(url).endsWith('/workspace_preview')) await new Promise(ok=>window.releasePreview=ok);
              return window.fetchOriginal(url,...args);
            };
            tabAt(0).click()""")
        wait(lambda:js("typeof window.releasePreview==='function'"))
        js("tabAt(1).click();window.fetch=window.fetchOriginal;window.releasePreview()")
        wait(lambda:js("!pendingSourceTab"))
        assert js("tabAt(1).getAttribute('aria-pressed')==='true'")
        js("tabAt(0).click()")
        opened("src/main.py")
        assert js("document.activeElement===tabAt(0) && $('source').firstElementChild.textContent.includes('value = 39')")
        assert js("Math.abs(sourceDrawer.scrollTop-"+str(expected)+")<=1")
        js("navigator.clipboard.writeText=async text=>window.copied=text;tool('复制选中行')")
        wait(lambda:js("!!window.copied"))
        assert js("window.copied")=="\n".join(rows[11:70])
        key("ArrowRight")
        opened("lib/main.py")
        assert js("!$('sourceFind').hidden && $('sourceQuery').value==='alpha' && $('sourceCount').textContent==='2 / 3'")
        assert js("$('source').querySelector('mark').textContent==='alpha'")
        key("F3")
        wait(lambda:js("$('sourceCount').textContent==='3 / 3'"))
        assert js("$('source').scrollLeft>0")
        key("z",1)
        assert js("$('wrapSource').getAttribute('aria-pressed')==='true' && $('source').scrollWidth<=$('source').clientWidth")
        tab.call("Emulation.setDeviceMetricsOverride",width=790,height=620,deviceScaleFactor=1,mobile=False)
        wait(lambda:js("!$('topicNavigation').offsetWidth && $('chat').clientWidth>=350"))
        assert js("$('source').querySelector('mark').getBoundingClientRect().right<=790")
        js("$('toggleSidebar').click()")
        assert js("$('topicNavigation').offsetWidth && !sourceDrawer.offsetWidth && $('toggleSidebar').title==='返回源码'")
        js("$('toggleSidebar').click()")
        assert js("sourceDrawer.offsetWidth && !localStorage.getItem('personalbot-sidebar')")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=650,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("$('sourceSheet').open"))
        pick("sample.js",shortcut=True)
        opened("sample.js")
        assert js("!$('source').classList.contains('wrap-code')")
        assert js("sourceDrawer.scrollWidth<=sourceDrawer.clientWidth && $('sourceSheet').open && !!tabAt(2)")
        pick("config.txt")
        wait(lambda:js("$('workspaceFiles').open && document.activeElement.matches('.file')"))
        assert js("!tabAt(3) && !sourceDrawer.textContent.includes('fixture-secret')")
        js("$('workspaceFiles').querySelector('[data-close]').click()")
        opened("sample.js")
        source.write_text("new content\n",encoding="utf8")
        js("tabAt(0).click()")
        opened("src/main.py")
        assert js("$('source').textContent.includes('new content') && !$('source').querySelector('.source-selected')")
        assert js("$('notice').textContent.includes('文件已变化') && !$('sourceTools').textContent.includes('12–70')")
        key("Delete")
        opened("lib/main.py")
        wait(lambda:js("!tabAt(2) && document.activeElement===tabAt(0)"))
        assert js("$('source').classList.contains('wrap-code') && $('source').scrollWidth<=$('source').clientWidth")
        js("$('sourceTabs').querySelectorAll('.close-tab')[1].click()")
        assert js("$('sourceTabs').hidden && $('sourceSheet').open && $('sourceQuery').value==='alpha'")
        js(f"refresh({other})")
        wait(lambda:js("sourceDrawer.hidden && !$('sourceSheet').open"))
        assert js("!sourceTabs.size && !$('sourceTabs').childElementCount && !$('sourceQuery').value && !$('source').textContent")
    print("PASS source tabs, duplicate names, cross-page selection, search, keyboard, mobile, changed files and scope")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

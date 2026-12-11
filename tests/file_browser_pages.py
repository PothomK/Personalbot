import argparse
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
    project.mkdir()
    expected=[]
    for i in reversed(range(85)):
        name=f"目录{i:03}/"
        (project/name).mkdir()
        expected.append(name)
    for i in reversed(range(100)):
        name=f"文件{i:03}.txt"
        (project/name).write_text(name,encoding="utf-8")
        expected.append(name)
    for name in (".git",".ssh"):
        (project/name).mkdir()
    (project/".env.local").write_text("fixture")
    tid=server.dispatch("new",dict(root=str(project)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js("$('question').value='保留输入';$('question').dispatchEvent(new Event('input'));$('plus').click();$('browseFiles').click()")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.more-files')"))
        def entries():
            return js("[...$('workspaceFileList').querySelectorAll('.directory,.file')].map(b=>b.textContent)")
        def more():
            js("$('workspaceFileList').querySelector('.more-files').click()")
        assert entries()==sorted(expected[:85])[:80]
        (project/"目录000").rmdir()
        more()
        wait(lambda:len(entries())==160)
        assert js("document.activeElement.textContent")=="目录080/"
        js("window.listY=$('workspaceFileList').scrollTop;document.activeElement.click()")
        wait(lambda:js("$('currentFolder').textContent==='目录080/' && $('workspaceFileList').textContent.includes('没有匹配')"))
        js("$('fileLookupMode').value='text';$('fileLookupMode').dispatchEvent(new Event('change'));$('fileQuery').focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="ArrowUp",code="ArrowUp",modifiers=1,windowsVirtualKeyCode=38)
        assert js("$('fileLookupMode').value==='name' && document.activeElement.textContent==='目录080/' && $('workspaceFileList').scrollTop===listY")
        assert len(entries())==160
        more()
        wait(lambda:len(entries())==185)
        assert entries()==sorted(expected[:85])+sorted(expected[85:])
        assert js("!$('workspaceFileList').querySelector('.more-files')")
        js("$('workspaceFileList').querySelector('[aria-label=\"查看文件 文件099.txt\"]').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('source').textContent.includes('文件099.txt')"))
        assert js("$('question').value==='保留输入' && !state.turns.length")
        js("$('source').querySelector('button').click();[...$('sourceTools').children].find(b=>b.textContent.includes('到输入框')).click()")
        assert js("$('question').value")=="保留输入\n「文件099.txt」第 1 行 "
        assert js("document.activeElement===$('question') && !state.turns.length")
        js("$('plus').click();$('browseFiles').click();$('fileQuery').value='目录08';$('fileQuery').dispatchEvent(new Event('input'))")
        wait(lambda:len(entries())==5)
        js("$('workspaceFileList').children[2].click();$('parentFolder').click()")
        assert js("document.activeElement.textContent==='目录082/' && $('fileQuery').value==='目录08'")
        (project/"目录085").mkdir()
        js("$('refreshFolder').click()")
        wait(lambda:len(entries())==6)
        js("$('workspaceFiles').querySelector('[data-close]').click()")
        epoch=js("state.topics.find(t=>t.id===active).epoch")
        assert js(f"api('file_suggestions',{{topic:{tid},epoch:{epoch+1},prefix:'',paged:true}}).then(()=>false,()=>true)")
        assert js(f"api('file_suggestions',{{topic:{tid},epoch:{epoch},prefix:'.git/',paged:true}}).then(()=>false,()=>true)")
        for i in range(92):
            (project/f"prefix-needle.py-{i:03}.txt").touch()
        (project/"目录042"/"needle.py").write_text("print('fixture')\n"*6,encoding="utf-8")
        (project/"目录043"/"needle.py").touch()
        (project/".git"/"needle.py").touch()
        js("$('question').focus();$('question').value='看看 @/NEEDLE.PY';$('question').dispatchEvent(new Event('input'))")
        wait(lambda:js("!$('appMentions').hidden"))
        names=js("[...$('appMentions').children].map(b=>b.textContent)")
        assert names[:2]==["目录042/needle.py","目录043/needle.py"] and len(names)==80,names[:4]
        js("$('question').value='看看 @/目录043 needle';$('question').dispatchEvent(new Event('input'))")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').children.length===1"))
        js("$('appMentions').firstElementChild.click()")
        assert js("$('question').value")== "看看 「目录043/needle.py」 "
        js(r"""$('question').value='看看 @/目录042\\needle.py:2-5 后面保留';
            const boundary=$('question').value.indexOf(' 后面');
            $('question').setSelectionRange(boundary,boundary);$('question').dispatchEvent(new Event('input'))""")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').firstElementChild.textContent==='目录042/needle.py · 第 2–5 行'"))
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="Tab",code="Tab",windowsVirtualKeyCode=9)
        assert js("$('question').value")=="看看 「目录042/needle.py」第 2–5 行 后面保留"
        js("""window.mention=value=>{const q=$('question');q.value=value;q.dispatchEvent(new Event('input'));
            q.dispatchEvent(new KeyboardEvent('keydown',{key:'Tab',bubbles:true,cancelable:true}));};
            mention('请看 @/目录042/needle.py:4')""")
        wait(lambda:js("$('question').value==='请看 「目录042/needle.py」第 4 行 '"))
        js("""mention('请看 @/目录042/needle.py:3');
            $('question').value='改为 @/目录043/needle.py';$('question').dispatchEvent(new Event('input'))""")
        wait(lambda:js("!$('appMentions').hidden && $('appMentions').firstElementChild.textContent==='目录043/needle.py'"))
        assert js("$('question').value==='改为 @/目录043/needle.py' && document.activeElement===$('question')")
        js("browseProjectFiles('needle.py')")
        wait(lambda:len(entries())==80)
        assert entries()[:2]==names[:2]
        assert js("!!$('workspaceFileList').querySelector('.more-files')")
        (project/"prefix-needle.py-010.txt").unlink()
        more()
        wait(lambda:len(entries())==94)
        assert entries()==names[:2]+[f"prefix-needle.py-{i:03}.txt" for i in range(92)]
        assert js("document.activeElement.textContent==='prefix-needle.py-078.txt' && !document.querySelector('.more-files')")
        js("$('workspaceFiles').querySelector('[data-close]').click()")
        nested=project/"目录042"/"界面 文件"/"components"
        nested.mkdir(parents=True)
        (nested/"sample.ts").write_text("export const title = 1",encoding="utf-8")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=690,deviceScaleFactor=1,mobile=True)
        js("""$('question').value='保留问题';$('question').dispatchEvent(new Event('input'));
            browseProjectFiles('目录042');window.enterFolder=path=>$('workspaceFileList').querySelector('[aria-label="打开目录 '+path+'"]').click()""")
        for path in ("目录042/","目录042/界面 文件/","目录042/界面 文件/components/"):
            wait(lambda:js("!!$('workspaceFileList').querySelector('.directory')"))
            js("enterFolder('"+path+"')")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        assert js("$('workspaceFiles').scrollWidth<=$('workspaceFiles').clientWidth")
        js("$('currentFolder').firstElementChild.click()")
        assert js("document.activeElement.textContent==='界面 文件/'")
        js("$('parentFolder').click()")
        assert js("$('fileQuery').value==='目录042' && document.activeElement.textContent==='目录042/'")
        js("$('fileQuery').value='sample.ts';$('fileQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        js("$('workspaceFileList').querySelector('.file').click()")
        wait(lambda:js("$('sourceSheet').open"))
        js("$('sourcePath').querySelectorAll('.folder-link')[1].click()")
        wait(lambda:js("$('currentFolder').textContent==='目录042/界面 文件/' && !!document.querySelector('.directory')"))
        js("$('workspaceFiles').querySelector('[data-close]').click()")
        wait(lambda:js("$('fileQuery').value==='sample.ts'"))
        assert js("$('sourceSheet').open && $('source').textContent.includes('export const')")
        js("$('sourcePath').querySelectorAll('.folder-link')[2].click()")
        wait(lambda:js("$('currentFolder').textContent.endsWith('components/') && !!$('workspaceFileList').querySelector('.file')"))
        js("$('citeFolder').click()")
        assert js("$('question').value")== "保留问题\n「目录042/界面 文件/components/」 "
        assert js("!document.querySelector('dialog[open]') && document.activeElement===$('question')")
        js("""$('question').value='检查 @/目录042/界面 文件/ 只看结构';
            const i=$('question').value.indexOf(' 只看');$('question').setSelectionRange(i,i);
            $('question').dispatchEvent(new Event('input'))""")
        wait(lambda:js("!!$('appMentions').querySelector('.cite-directory')"))
        for key,code in (("ArrowUp",38),("Enter",13)):
            tab.call("Input.dispatchKeyEvent",type="keyDown",key=key,code=key,windowsVirtualKeyCode=code)
            tab.call("Input.dispatchKeyEvent",type="keyUp",key=key,code=key,windowsVirtualKeyCode=code)
        assert js("$('question').value")=="检查 「目录042/界面 文件/」 只看结构"
        js("mention('看看 @/目录081/')")
        wait(lambda:js("$('question').value==='看看 「目录081/」 '"))
        assert not js("state.turns.length")
    print("PASS 185 files/folders paged and ordered, earlier deletion, focus, last file preview, excluded paths and stale epoch")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

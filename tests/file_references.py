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
    project=tmp/"project"
    for folder in ("src","tests"):
        (project/folder).mkdir(parents=True)
        (project/folder/"AGENTS.md").write_text("guidance-"+folder,encoding="utf8")
    for i in range(86):
        (project/"src"/f"task{i:02}.py").write_text("first\nsecond\nthird\n",encoding="utf8")
    (project/"tests"/"long path.py").write_text("first\nkeyword\nprivate-body-fixture\n",encoding="utf8")
    other=server.dispatch("new",dict(root=str(project)))
    tid=server.dispatch("new",dict(root=str(project)))
    expected="比较以下文件\n「src/task85.py」\n「src/」\n「src/task02.py」第 2–3 行\n「tests/long path.py」第 2 行"
    requests=[]
    def model(cfg,messages,tools):
        requests.append(messages)
        assert expected in messages[-1]["content"]
        assert "guidance-src" in str(messages) and "guidance-tests" in str(messages)
        assert "private-body-fixture" not in str(messages)
        return dict(role="assistant",content="已收到引用。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js=tab.js
        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyP" if name=="p" else name,
                         modifiers=modifiers,windowsVirtualKeyCode=13 if name=="Enter" else 0,
                         text="\r" if name=="Enter" and kind=="keyDown" else "")
        def fill(field,value):
            js(f"$('{field}').value="+json.dumps(value)+f";$('{field}').dispatchEvent(new Event('input'))")
        def open_files():
            key("p",2)
            wait(lambda:js("!!document.querySelector('#workspaceFileList .directory')"))
            assert js("$('fileReferences').hidden && !$('selectedReferences').children.length")
        fill("question","比较以下文件")
        open_files()
        js("$('selectReferences').click();document.querySelector('#workspaceFileList .directory').click()")
        wait(lambda:js("!!document.querySelector('.more-files')"))
        js("document.querySelector('.more-files').click()")
        wait(lambda:js("document.querySelectorAll('#workspaceFileList .file').length===87"))
        js("""$('workspaceFileList').lastElementChild.click();$('citeFolder').click();
            $('workspaceFileList').querySelector('.file').click();$('referenceCount').click()""")
        assert js("$('selectedReferences').children.length===3 && $('workspaceFiles').open")
        js("$('selectedReferences').lastElementChild.click();$('refreshFolder').click()")
        wait(lambda:js("!!document.querySelector('.more-files')"))
        assert js("$('citeFolder').getAttribute('aria-pressed')==='true' && $('selectedReferences').children.length===2")
        fill("fileQuery","task02.py:2-3")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file small')"))
        key("Enter")
        assert js("$('selectedReferences').children.length===3 && sourceDrawer.hidden")
        key("ArrowUp",1)
        wait(lambda:js("$('parentFolder').disabled && !!$('workspaceFileList').querySelector('.directory')"))
        js("$('fileLookupMode').value='text';$('fileLookupMode').onchange()")
        fill("fileQuery","keyword")
        key("Enter")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file-match')"))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=690,deviceScaleFactor=1,mobile=True)
        js("document.querySelector('.file-match mark').click()")
        assert js("""$('selectedReferences').children.length===4 && $('workspaceFiles').scrollWidth<=$('workspaceFiles').clientWidth &&
            $('selectedReferences').scrollWidth<=$('selectedReferences').clientWidth && $('workspaceFileList').querySelector('.file-match').getAttribute('aria-pressed')==='true'""")
        js("$('fileQuery').focus()")
        key("Enter",2)
        assert js("$('question').value")==expected+" " and not requests
        assert js("!$('workspaceFiles').open && document.activeElement===$('question') && !state.turns.length")
        js("$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1)?.answer==='已收到引用。'"))
        assert len(requests)==1
        fill("question","!"+"x"*10)
        open_files()
        fill("fileQuery","task02.py")
        wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
        js("""$('workspaceFileList').querySelector('.file').dispatchEvent(new MouseEvent('click',{bubbles:true,ctrlKey:true}));
            $('citeSelection').click()""")
        assert js("$('workspaceFiles').open && $('question').value.startsWith('!') && $('selectedReferences').children.length===1")
        fill("question","x"*15998)
        js("$('citeSelection').click()")
        assert js("$('workspaceFiles').open && $('question').value.length===15998 && $('selectedReferences').children.length===1")
        js(f"select({other})")
        wait(lambda:js(f"active==={other} && !$('workspaceFiles').open"))
        open_files()
        assert js("!$('question').value")
        js(f"$('workspaceFiles').close();select({tid})")
        wait(lambda:js(f"active==={tid} && $('question').value.length===15998"))
    print("PASS ordered workspace references from multiple pages, directories, ranges and content hits, guidance, size and scope limits")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

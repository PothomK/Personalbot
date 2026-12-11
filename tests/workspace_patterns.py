import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    root=tmp/"repo"
    def put(path,body):
        file=root/path
        file.parent.mkdir(parents=True,exist_ok=True)
        file.write_text(body,encoding="utf8")
        return file
    main=put("src/test_a.py","main\n"+"\n".join(f"TokenValue {i}" for i in range(26)))
    put("src/目录/test_b.PY","TokenValue 27")
    put("src/目录/test_ab.py","different")
    put("src/other.js","TokenValue outside filter")
    put("test_z.py","root file")
    for name in (".aws/hidden.py",".git/removed.py","node_modules/code.py",".env","secret.pem"):
        put("src/"+name,"hidden")
    os.link(main,tmp/"outside")
    assert "src/test_a.py" not in server.find_files(root,"*.py")["entries"]
    (tmp/"outside").unlink()
    expected=["src/test_a.py","src/目录/test_b.PY"]
    assert server.find_files(root,"src/**/test_?.py")["entries"]==expected
    assert server.find_files(root,"src/*.py")["entries"]==expected[:1]
    assert len(server.find_files(root,"*",path="src")["entries"])==4
    for name in ("../*.py","Z:/*.py","/folder/*","**//a","**/../b","..\\*",""):
        try:
            server.find_files(root,name)
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted an invalid glob")
    files=[f"list/{i:03}.ts" for i in range(83)]
    for file in reversed(files):
        put(file,"file")
    tid=server.dispatch("new",dict(root=str(root)))
    listed=[]
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="user":
            functions={item["function"]["name"]:item["function"] for item in tools}
            assert functions["find_files"]["parameters"]["required"]==["pattern"]
            assert "include" in functions["search_text"]["parameters"]["properties"]
            return tools_message("find_files",pattern="*.ts")
        result=json.loads(messages[-1]["content"])
        if "entries" in result:
            listed.extend(result["entries"])
            if result["truncated"]:
                return tools_message("find_files",pattern="*.ts",after=result["after"])
            assert listed==files
            return tools_message("search_text",path="src",query="TokenValue 27",include="test_?.py")
        assert [hit["path"] for hit in result["matches"]]==expected[1:]
        return dict(role="assistant",content="已找到。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js("$('question').value='查找项目文件';$('composer').requestSubmit()")
        wait(lambda:js("state.turns[0]?.status==='done'"))
        assert js("state.turns[0].evidence")==["src/目录/test_b.PY#L1"]
        assert js("state.turns[0].events.flatMap(e=>e.found_files || [])")==files
        js("document.querySelector('.agent-activity').open=true")
        wait(lambda:js("!!document.querySelector('.activity-hits')"))
        js("document.querySelector('.activity-hits').open=true")
        wait(lambda:js("document.querySelectorAll('.activity-hits:first-of-type button').length>=80"))
        js("document.querySelector('.activity-hits button').click()")
        wait(lambda:js("!sourceDrawer.hidden && $('sourcePath').textContent.includes('list/000.ts')"))
        js("$('closeSource').click();$('question').focus();$('question').value='@/src/**/test_?.py:2';$('question').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('appMentions').children.length===2 && !$('appMentions').hidden"))
        js("$('appMentions').firstElementChild.click()")
        assert js("$('question').value.trim()")== "「src/test_a.py」第 2 行"
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        js("browseProjectFiles('*.ts')")
        wait(lambda:js("!!document.querySelector('.more-files')"))
        js("document.querySelector('.more-files').click()")
        wait(lambda:js("document.querySelectorAll('#workspaceFileList .file').length===83"))
        assert js("document.activeElement.textContent==='list/080.ts'")
        js("""$('fileLookupMode').value='text';$('fileLookupMode').dispatchEvent(new Event('change'));
            $('fileQuery').value='TokenValue';$('fileQuery').dispatchEvent(new Event('input'));
            $('fileInclude').value='src/**/test_?.py';$('fileInclude').dispatchEvent(new Event('input'));
            $('fileInclude').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter'}))""")
        wait(lambda:js("!!document.querySelector('.more-matches')"))
        assert js("$('workspaceFiles').scrollWidth<=$('workspaceFiles').clientWidth")
        js("document.querySelectorAll('.file-match')[24].click()")
        wait(lambda:js("!sourceDrawer.hidden && $('sourcePath').textContent.includes('test_a.py')"))
        for line in ("test_a.py · L27","test_b.PY · L1"):
            tab.call("Input.dispatchKeyEvent",type="keyDown",key="F3",code="F3",windowsVirtualKeyCode=114)
            tab.call("Input.dispatchKeyEvent",type="keyUp",key="F3",code="F3",windowsVirtualKeyCode=114)
            wait(lambda:js("$('sourcePath').textContent").endswith(line))
        assert js("document.querySelectorAll('.file-match').length===27")
        assert not js("$('workspaceFileList').textContent.includes('other.js')")
        js("$('closeSource').click();browseProjectFiles()")
        wait(lambda:js("$('workspaceFiles').open"))
        assert js("!$('fileInclude').value")
        assert js(f"api('workspace_find',{{topic:{tid},epoch:2,pattern:'*'}}).then(()=>false,()=>true)")
    print("PASS file globs, activity links, mentions, filtered F3 pagination, stale scope and hard links")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

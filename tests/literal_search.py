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
    root.mkdir()
    line="  🌲中文Run Runner _Run RUN (Run) Run.  "
    sample=root/"main.txt"
    sample.write_text(line,encoding="utf8")
    (root/"many.txt").write_text("run\nRun_2\nRun!\n"*26,encoding="utf8")
    (root/"outside.md").write_text("Run",encoding="utf8")
    tid=server.dispatch("new",dict(root=str(root)))
    args=dict(query="Run",include="*.txt",case_sensitive=True,whole_word=True)
    for invalid in (dict(case_sensitive="true"),dict(whole_word=1),dict(case_sensitive=None)):
        try:
            server.dispatch("workspace_search",dict(args,topic=tid,epoch=0,**invalid))
        except server.Notice:
            continue
        raise AssertionError(invalid)
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="user":
            search=next(t["function"] for t in tools if t["function"]["name"]=="search_text")
            assert all(search["parameters"]["properties"][key]["type"]=="boolean" for key in ("case_sensitive","whole_word"))
            return tools_message("search_text",**args)
        page=json.loads(messages[-1]["content"])
        assert page["truncated"] and len(page["matches"])==25
        assert page["matches"][0]==dict(path=sample.name,text=line.strip(),line=1)
        assert [h["line"] for h in page["matches"][1:]]==list(range(3,73,3))
        return dict(role="assistant",content="已定位 [[main.txt#L1]]")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        js("""browseProjectFiles();$('fileLookupMode').value='text';$('fileLookupMode').dispatchEvent(new Event('change'));
              $('fileQuery').value='Run';$('fileQuery').dispatchEvent(new Event('input'));
              $('fileInclude').value='*.txt';$('searchFileText').click()""")
        wait(lambda:js("document.querySelectorAll('.file-match:first-child mark').length===6"))
        js("$('fileWord').click()")
        wait(lambda:js("document.querySelectorAll('.file-match:first-child mark').length===3"))
        js("$('fileCase').click()")
        wait(lambda:js("document.querySelectorAll('.file-match:first-child mark').length===2"))
        assert js("document.querySelector('.file-match mark').previousSibling.textContent")=="🌲中文Run Runner _Run RUN ("
        assert js("$('workspaceFiles').scrollWidth<=$('workspaceFiles').clientWidth")
        js("document.querySelectorAll('.file-match')[24].click()")
        wait(lambda:js("$('sourceMatchCount').textContent==='25 / 25+'"))
        js("$('nextSourceMatch').click()")
        wait(lambda:js("$('sourceMatchCount').textContent==='26 / 27' && $('sourcePath').textContent.includes('L75')"))
        js("[...$('sourceTools').children].find(b=>b.textContent==='返回文件列表').click();document.querySelector('.file-match').click()")
        wait(lambda:js("$('sourcePath').textContent==='main.txt · L1'"))
        def check_mark():
            assert js("$('source').querySelector('mark').previousSibling.textContent")==line.split("(Run)")[0]+"("
        check_mark()
        js("$('openSourceFind').click();$('sourceQuery').value='Run';$('sourceQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('sourceCount').textContent==='1 / 2'"))
        check_mark()
        js("$('sourceCase').click()")
        wait(lambda:js("$('sourceCount').textContent==='1 / 3'"))
        assert js("$('source').querySelector('mark').textContent==='RUN'")
        js("$('sourceWord').click()")
        wait(lambda:js("$('sourceCount').textContent==='1 / 6'"))
        js("$('closeSource').click();$('question').value='按完整标识符搜索';$('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.cite')"))
        js("document.querySelector('.cite').click()")
        wait(lambda:js("$('sourceComparison').textContent.includes('一致')"))
        check_mark()
        js("$('closeSource').click()")
        sample.write_text("新行\n"+line,encoding="utf8")
        js("document.querySelector('.cite').click()")
        wait(lambda:js("$('sourceComparison').textContent.includes('第 2 行')"))
        check_mark()
    print("PASS case, full words, multiple Unicode marks, next page, mobile, assistant schema and relocated citation")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

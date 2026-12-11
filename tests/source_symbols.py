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
    root=tmp/"project"
    root.mkdir()
    module=root/"organize.py"
    body=('class Store:\n    text = """\ndef ghost():\n"""\n    @classmethod\n    async def search(cls):\n'
          '        def nested(): return 1\n        return nested()\n'+"\n"*120+
          'class 资料库:\n    def search(self): return 2\n\ndef search(): return 3\n')
    module.write_text(body,encoding="utf-8-sig")
    script=root/"layout.ts"
    script.write_text("/*\nclass Wrong {}\n*/\nexport interface Config {\n  init(): void;\n}\n"
                      "export class Pane {\n  private async refresh() { return '}'; }\n}\n"
                      "const tpl = `\nfunction skipped() {}\n`;\nconst parts = items.map(x => x);\n"
                      "export const format = (x: string) => x;\nexport async function* lines() {}\n"
                      "const load = async (\n  name: string\n) => name;\nform.onsubmit=async function send() {}\n"
                      "declare module 'assets' {}\nimport {\n  type External,\n} from 'types';\n",encoding="utf8")
    tid=server.dispatch("new",dict(root=str(root)))
    def symbols(name,**overrides):
        request=dict(topic=tid,epoch=0,path=name)
        request["symbols"]=server.dispatch("workspace_preview",request)["version"]
        request.update(overrides)
        return server.dispatch("workspace_preview",request)
    def names(name):
        result=symbols(name)
        assert not result["truncated"]
        return [(r["line"],r["name"],r["kind"],r["parent"]) for r in result["symbols"]]
    assert names(module.name)==[(1,"Store","类",""),(6,"search","方法","Store"),(7,"nested","函数","search"),
                                (129,"资料库","类",""),(130,"search","方法","资料库"),(132,"search","函数","")]
    assert names(script.name)==[(4,"Config","接口",""),(5,"init","方法","Config"),(7,"Pane","类",""),
                                (8,"refresh","方法","Pane"),(14,"format","函数",""),(15,"lines","函数",""),
                                (16,"load","函数",""),(19,"send","函数",""),(20,"assets","模块","")]
    (root/"secret.py").write_text("def hidden(): pass\n"+"\n"*90+"password='private-value'\n")
    (root/"large.py").write_bytes(b"\n"*2097153)
    (root/"dense.py").write_text("".join(f"def item{i}(): pass\n" for i in range(2100)))
    dense=symbols("dense.py")
    assert dense["truncated"] and len(dense["symbols"])==2000
    for name,changes in (("secret.py",{}),("large.py",{}),(module.name,{"symbols":"old"}),
                         (module.name,{"epoch":2}),(module.name,{"path":"../unsafe.py"})):
        try:
            symbols(name,**changes)
        except server.Notice:
            continue
        raise AssertionError((name,changes))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,number,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyO" if name=="O" else name,
                         windowsVirtualKeyCode=number,modifiers=modifiers)
        def open_file(name):
            js("browseProjectFiles("+json.dumps(name)+")")
            wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
            js("$('workspaceFileList').querySelector('.file').click()")
            wait(lambda:js("!$('workspaceFiles').open && $('sourcePath').textContent.startsWith("+json.dumps(name)+")"))
        def query(text):
            js("$('symbolQuery').value="+json.dumps(text)+";$('symbolQuery').dispatchEvent(new Event('input'))")
        def show(total):
            key("O",79,10)
            wait(lambda:js(f"$('sourceSymbols').open && $('symbolList').childElementCount==={total}"))
            assert js("document.activeElement===$('symbolQuery') && $('sourceSymbols').scrollWidth<=$('sourceSymbols').clientWidth")
        def expect(line):
            wait(lambda:js(f"!$('sourceSymbols').open && document.activeElement.matches('.source-gutter') && +document.activeElement.textContent==={line}"))
        js("$('question').value='待发送的草稿';$('question').dispatchEvent(new Event('input'))")
        open_file(module.name)
        show(6)
        query("search")
        assert js("$('symbolCount').textContent==='4 / 6'")
        key("ArrowDown",40)
        key("ArrowDown",40)
        key("Enter",13)
        expect(130)
        assert js("$('sourceTools').textContent.includes('引用第 130 行')")
        show(6)
        assert js("$('symbolQuery').getAttribute('aria-activedescendant')==='symbol-130'")
        query("Store 方法")
        assert js("$('symbolList').childElementCount===1")
        js("$('symbolList').querySelector('strong').click()")
        expect(6)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=610,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("$('sourceSheet').open"))
        open_file(script.name)
        show(9)
        query("Pane.refresh")
        key("Enter",13)
        expect(8)
        js("""window.originalApi=api;api=async(name,args)=>{
            const result=await originalApi(name,args);
            if(args?.symbols) await new Promise(r=>window.releaseSymbols=r);
            return result;
        };document.querySelector('.source-symbols').click()""")
        wait(lambda:js("typeof window.releaseSymbols==='function'"))
        js("$('sourceSymbols').close();api=originalApi;window.releaseSymbols()")
        wait(lambda:js("!$('sourceSymbols').open && !$('symbolList').childElementCount"))
        js("$('closeSource').focus()")
        show(9)
        script.write_text("function changed() {}\n",encoding="utf8")
        key("Enter",13)
        wait(lambda:js("$('symbolStatus').textContent.includes('已变化')"))
        assert js("$('source').textContent.includes('refresh') && $('question').value==='待发送的草稿'")
        js("$('sourceSymbols').close();$('closeSource').click()")
        assert js("!$('sourceSheet').open && !$('sourceSymbols').open")
    print("PASS Python and TypeScript symbols, scopes, keyboard jumps, mobile, credentials, limits and stale file")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

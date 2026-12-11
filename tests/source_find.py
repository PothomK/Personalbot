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
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    root=tmp/"project"
    root.mkdir()
    source=root/"example.js"
    source.write_text("const name = '🚀Test[1] .. test[1]';\n"+"// 行\n"*1200+" "*400+"TEST[1]",encoding="utf-8-sig")
    tid=server.dispatch("new",dict(root=str(root)))
    def find(path,**options):
        return server.dispatch("workspace_preview",dict({"topic":tid,"epoch":0,"path":path,"find":"test[1]"},**options))
    found=find(source.name)
    assert found["matches"]==[(1,16),(1,27),(1202,400)],found
    assert found.keys()=={"matches","version","truncated"} and not found["truncated"]
    for name,data in [(".env",b"test[1]"),("config.txt",b"test[1]\n"*80+b"password=example"),
                      ("long.log",b"x"*65536+b"\n"),("data.bin",b"test[1]\0"),("large.txt",b"x\n"*1048577)]:
        (root/name).write_bytes(data)
    for path,options in [(".env",{}),("config.txt",{}),("long.log",{}),("data.bin",{}),("large.txt",{}),
                         ("../outside",{}),(source.name,{"epoch":1}),(source.name,{"find":"a\nb"}),
                         (source.name,{"find":"a"*201}),(source.name,{"find":False})]:
        try:
            find(path,**options)
        except server.Notice:
            continue
        raise AssertionError(path)
    (root/"dense.txt").write_text("z"*2001)
    dense=find("dense.txt",find="Z")
    assert len(dense["matches"])==2000 and dense["truncated"]
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def key(name,code,number,modifiers=0):
            for action in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=action,key=name,code=code,
                         windowsVirtualKeyCode=number,modifiers=modifiers)
        def query(text):
            js("$('sourceQuery').value="+json.dumps(text)+";$('sourceQuery').dispatchEvent(new Event('input'))")
        def expect(index,hit):
            wait(lambda:js("$('sourceCount').textContent")==f"{index} / 3")
            assert js("$('source').querySelector('mark').textContent")==hit
            assert js("document.activeElement===$('sourceQuery')")
        js("$('plus').click();$('browseFiles').click()")
        wait(lambda:js("$('workspaceFileList').textContent.includes('example.js')"))
        js("[...$('workspaceFileList').querySelectorAll('button')].find(b=>b.textContent.includes('example.js')).click()")
        wait(lambda:js("!document.querySelector('aside').hidden"))
        key("f","KeyF",70,2)
        assert js("!$('sourceFind').hidden && document.activeElement===$('sourceQuery')")
        query("test[1]")
        expect(1,"Test[1]")
        key("Enter","Enter",13)
        expect(2,"test[1]")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=560,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("$('sourceSheet').open"))
        key("F3","F3",114)
        expect(3,"TEST[1]")
        assert js("""(()=>{const mark=$('source').querySelector('mark').getBoundingClientRect();
            return mark.left>=0 && mark.right<=320 && mark.bottom<=560 && $('sourceFind').scrollWidth<=$('sourceFind').clientWidth})()""")
        key("F3","F3",114)
        expect(1,"Test[1]")
        key("F3","F3",114,8)
        expect(3,"TEST[1]")
        source.write_text("改动后\nTEST[1]\n",encoding="utf8")
        key("Enter","Enter",13)
        wait(lambda:js("$('notice').textContent.includes('文件已变化')"))
        key("Enter","Enter",13)
        wait(lambda:js("$('sourceCount').textContent==='1 / 1' && $('sourceTools').textContent.includes('引用第 2 行')"))
        query("没有这个词")
        wait(lambda:js("$('sourceCount').textContent==='无匹配' && !$('source').querySelector('mark')"))
        query("TEST[1]")
        key("Escape","Escape",27)
        assert js("$('sourceSheet').open && $('sourceFind').hidden && document.activeElement===$('openSourceFind')")
        js("[...$('sourceTools').children].find(b=>b.textContent==='引用第 2 行到输入框').click()")
        assert js("$('question').value==='「example.js」第 2 行 ' && !state.turns.length && !$('sourceSheet').open")
    print("PASS in-file find, UTF-16 offsets, stale results, keyboard wrap, mobile, access and size limits")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

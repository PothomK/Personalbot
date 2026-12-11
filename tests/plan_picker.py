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
    project.mkdir()
    tid=server.dispatch("new",dict(root=str(project)))
    with server.db() as c:
        def add(text,answer,status="done",origin="local"):
            return c.execute("insert into turns(topic,question,answer,status,origin) values(?,?,?,?,?)",
                             (tid,text,answer,status,origin)).lastrowid
        selected=add("/plan 核对文档",("说明 "*90)+"🧩 桌面草稿 ExampleFinal")
        for i in range(43):
            add(f"/plan 方案 {i}",f"整理第 {i} 项。")
        add("/plan 旧方案","已引用",origin="quote")
        add("/plan2 误匹配","其他命令")
        add("/plan 空白","   ")
        add("/plan 中断","尚未完成","partial")
        add("/plan 旧连接","尚未完成","error")
        stale=add("/plan 旧工作区","旧目录")
        c.execute("update turns set source_root=null where id=?",(stale,))
        for i in range(116):
            add(f"最近的问题 {i}","已回答")
    calls=[]
    def model(cfg,messages,tools):
        if not tools:
            return dict(role="assistant",content="摘要")
        prompt=messages[-1]["content"]
        assert "ExampleFinal" in prompt and "只改文档" in prompt and "第 42 项" not in prompt
        calls.append(prompt)
        return dict(role="assistant",content="已采用原方案。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyP" if name=="P" else name,
                         text="\r" if name=="Enter" and kind=="keyDown" else "",
                         modifiers=modifiers,windowsVirtualKeyCode=13 if name=="Enter" else 0)
        def plans():
            key("P",10)
            tab.call("Input.insertText",text="查找已完成计划")
            key("Enter")
            wait(lambda:js("$('questionIndex').open && $('questionKind').value==='plans' && document.querySelectorAll('.use-plan').length===40"))
        def draft(value):
            js("$('question').value="+json.dumps(value)+";$('question').dispatchEvent(new Event('input'))")
        draft("只改文档")
        plans()
        assert js("""document.querySelectorAll('#questionKind').length===1 && $('questionIndex').scrollWidth<=$('questionIndex').clientWidth &&
            $('questionList').scrollWidth<=$('questionList').clientWidth && $('questionList').firstChild.textContent.includes('方案 42')""")
        js("$('moreQuestions').click()")
        wait(lambda:js("document.querySelectorAll('.use-plan').length===44 && $('moreQuestions').hidden"))
        assert js("document.activeElement.classList.contains('question-link')")
        js("$('questionQuery').focus()")
        tab.call("Input.insertText",text="examplefinal")
        wait(lambda:js("document.querySelector('#questionList mark')?.textContent==='ExampleFinal'"))
        key("Enter")
        wait(lambda:js(f"historical && document.activeElement.id==='answer-{selected}'"))
        assert js("$('question').value==='只改文档'")
        plans()
        key("ArrowDown")
        key("ArrowRight")
        assert js("document.activeElement.matches('.use-plan')")
        key("Enter")
        wait(lambda:js("!$('questionIndex').open && $('question').value.endsWith(' 只改文档')"))
        plans()
        tab.call("Input.insertText",text="桌面草稿")
        key("ArrowDown")
        wait(lambda:js("document.activeElement.matches('.question-link') && $('questionList').children.length===1"))
        key("ArrowRight")
        key("Enter")
        assert js("$('question').value")==f"/implement #{selected} 只改文档" and not calls
        js("$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).answer==='已采用原方案。'"))
        assert len(calls)==1
        draft("/review #2")
        plans()
        js("document.querySelector('.use-plan').click()")
        assert js("$('questionIndex').open && $('question').value==='/review #2'")
        js("$('questionKind').value='unfinished';$('questionKind').onchange()")
        wait(lambda:js("$('questionList').children.length===2 && !$('questionList').querySelector('.use-plan')"))
        js("$('questionKind').value='local';$('questionKind').onchange();$('questionQuery').value='旧方案';$('questionQuery').oninput()")
        wait(lambda:js("$('questionList').textContent.includes('没有匹配')"))
        js("$('questionKind').value='all';$('questionKind').onchange()")
        wait(lambda:js("document.querySelector('#questionList mark')?.textContent==='旧方案'"))
        assert js("!$('questionList').textContent.includes('已引用')")
    print("PASS scoped plan selection, keyboard, deep answer search, preserved draft, actual implementation request and history filters")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

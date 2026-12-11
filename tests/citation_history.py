import os
from io import BytesIO
from pathlib import Path
import tempfile
from unittest.mock import patch

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui


def check_long_seek():
    from project import collect_lines,Notice
    class Sequential(BytesIO):
        def seekable(self): return False
    before=b"x\n"*1150
    tail=b"abc\n"*2200
    for payload in (before+tail,before+b"q"*65535+b"\n"+tail,before+b"q"*65536+b"\n"+tail,
                    before+b"q"*65536,before+b"q"*65537,before+b"a\x00b\n"+tail,
                    before+b"short\n"*826+b"\x00bad",b"end"):
        for start in (1024,1025,1151,1152,1950,4000):
            for reverse in (False,True):
                def read(stream):
                    try: return collect_lines(stream(payload),"file",start,27,page=True,from_end=reverse)
                    except Notice as error: return str(error)
                assert read(Sequential)==read(BytesIO),(len(payload),start,reverse)

def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    check_long_seek()
    repo=tmp/"project"
    repo.mkdir()
    path=repo/"notes.md"
    path.write_text("开始\nimportant setting\n结束",encoding="utf8")
    server.initialize()
    tid=server.dispatch("new",dict(root=str(repo)))
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="user":
            if messages[-1]["content"]=="沿用刚才的来源":
                return dict(role="assistant",content="按[历史定位](./n%6Ftes.md:2)核对。")
            return tools_message("read_file",path="notes.md")
        return dict(role="assistant",content=f"参见 [[notes.md#L2]]、[**相对定位**](./notes.md#L2) 和 [绝对定位](<{path.resolve().as_posix()}:2>)。"
                    " [超出证据](notes.md#L22) [其他位置](../notes.md#L2) [外部文档](https://example.org/doc#L2)"
                    " `[示例](notes.md#L2)`")
    with patch.object(agent,"completion",model), open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js=tab.js
        js("$('question').value='核对项目设置'; $('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.cite')"))
        links=js("[...document.querySelectorAll('.cite')].map(n=>n.textContent)")
        assert links==["notes.md:2","相对定位","绝对定位"],(links,js("state.turns[0].source_root"),path.as_posix())
        assert js("document.querySelector('.cite strong').textContent")== "相对定位"
        assert js("[...document.querySelectorAll('.markdown-answer a')].map(a=>a.hostname)")==["example.org"]
        turn=js("state.turns[0].id")
        def check():
            return server.dispatch("preview",dict(topic=tid,turn=turn,path="notes.md",line=2))
        assert check()["comparison"]=="same"
        path.write_text("开始\n新增行\nimportant setting\n结束",encoding="utf8")
        js("document.querySelector('.cite').click()")
        wait(lambda:js("!document.querySelector('aside').hidden"))
        assert js("$('sourceComparison').textContent.includes('第 3 行') && $('source').querySelector('.line').textContent.includes('important setting')")
        js("$('question').value='请核对  ';$('question').dispatchEvent(new Event('input'));$('source').querySelector('.line button').focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="ArrowUp",code="ArrowUp",modifiers=8,windowsVirtualKeyCode=38)
        assert js("document.activeElement.getAttribute('aria-label')==='选择第 2 行' && $('source').querySelectorAll('[aria-pressed=true]').length===2")
        js("[...$('sourceTools').children].find(b=>b.textContent==='引用第 2–3 行到输入框').click()")
        assert js("$('question').value")=="请核对  \n「notes.md」第 2–3 行 "
        assert js("document.querySelector('aside').hidden && document.activeElement===$('question') && state.turns.length===1")
        path.write_text("开始\nimportant setting\n"+"\n".join(f"line {i}" for i in range(3,81)),encoding="utf8")
        js("document.querySelector('.cite').click()")
        def tool(name):
            return "[...$('sourceTools').querySelectorAll('button')].find(b=>b.textContent==='"+name+"')"
        wait(lambda:js("!sourceDrawer.hidden && "+tool("下段")+"?.disabled===false"))
        js("$('openSourceFind').click();$('sourceQuery').value='line 62';$('sourceQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('source').querySelector('mark')?.textContent==='line 62'"))
        assert js("$('sourceTools').textContent.includes('引用第 62 行到输入框')")
        js("$('closeSourceFind').click();"+tool("回到引用行")+".click()")
        wait(lambda:js("$('source').querySelector('.line')?.textContent.includes('important setting')"))
        js("$('closeSource').focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="g",code="KeyG",modifiers=2,windowsVirtualKeyCode=71)
        assert js("document.activeElement.getAttribute('aria-label')==='目标行号'")
        js("document.activeElement.value='999';document.activeElement.form.requestSubmit()")
        wait(lambda:js("document.querySelector('.line-jump input').validationMessage.includes('没有第 999 行')"))
        js("const f=document.querySelector('.line-jump input');f.value='72';f.dispatchEvent(new Event('input'));f.form.requestSubmit()")
        wait(lambda:js("document.activeElement.getAttribute('aria-label')==='选择第 72 行'"))
        assert js(tool("引用第 72 行到输入框")+".textContent.includes('72')")
        js(tool("回到引用行")+".click()")
        wait(lambda:js("!!$('source').querySelector('.line') && $('source').querySelector('.line').textContent.includes('important setting')"))
        js("const lastGutter=$('source').lastElementChild.firstElementChild;lastGutter.click();lastGutter.focus()")
        def arrow(key,shift):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=key,code=key,modifiers=8 if shift else 0,
                         windowsVirtualKeyCode=40 if key=="ArrowDown" else 38)
        arrow("ArrowDown",True)
        wait(lambda:js("document.activeElement.getAttribute('aria-label')==='选择第 28 行'"))
        assert js("!!"+tool("引用第 27–28 行到输入框"))
        arrow("ArrowUp",True)
        wait(lambda:js("document.activeElement.getAttribute('aria-label')==='选择第 27 行'"))
        assert js("!!"+tool("引用第 27 行到输入框"))
        js(tool("下段")+".click()")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('line 28')"))
        js("$('source').children[2].firstElementChild.dispatchEvent(new MouseEvent('click',{shiftKey:true}))")
        assert js("!!"+tool("引用第 27–30 行到输入框")+" && $('source').querySelectorAll('[aria-pressed=true]').length===3")
        js("Object.defineProperty(navigator,'clipboard',{value:{writeText:async value=>window.copiedLines=value}})")
        js(tool("复制选中行")+".click()")
        wait(lambda:js("window.copiedLines!==undefined"))
        assert js("window.copiedLines")=="line 27\nline 28\nline 29\nline 30"
        js(tool("引用第 27–30 行到输入框")+".click()")
        assert js("$('question').value.endsWith('「notes.md」第 27–30 行 ') && state.turns.length===1")
        js("document.querySelector('.cite').click()")
        wait(lambda:js("!!"+tool("引用第 2 行到输入框")))
        js(tool("下段")+".click()")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('line 28')"))
        js(tool("下段")+".click()")
        wait(lambda:js("$('source').lastElementChild.textContent.includes('line 80')"))
        assert js(tool("下段")+".disabled && document.activeElement.textContent==='回到引用行'")
        js(tool("上段")+".click()")
        wait(lambda:js("$('source').firstElementChild.textContent.includes('line 28')"))
        js(tool("回到引用行")+".click()")
        wait(lambda:js("!!$('source').querySelector('.line')"))
        assert js("$('source').querySelector('.line').textContent.includes('important setting')")
        js("$('question').value='!本机草稿';$('question').dispatchEvent(new Event('input'));[...$('sourceTools').children].find(b=>b.textContent.includes('到输入框')).click()")
        assert js("$('question').value==='!本机草稿' && !document.querySelector('aside').hidden && state.turns.length===1")
        path.write_text("important setting\n不同\nimportant setting",encoding="utf8")
        assert (check()["comparison"],check()["anchor"])==("changed",2)
        path.write_text("仅一行",encoding="utf8")
        assert check()["comparison"]=="removed" and check()["anchor"] is None
        path.write_text("x"*17000+"\nimportant setting\n"+"\n".join([str(i)+"y"*8500 for i in range(3,35)]),encoding="utf8")
        dense=check()
        assert dense["comparison"]=="same" and dense["start"]==2
        requests=dict(topic=tid,epoch=0,path=path.name)
        last=1
        while True:
            section=server.dispatch("workspace_preview",dict(requests,start=last))
            assert section["start"]==last and section["lines"]
            if last>1:
                prev=server.dispatch("workspace_preview",dict(requests,before=last))
                assert prev["start"]+len(prev["lines"])==last
            if not section["has_more"]:
                assert last+len(section["lines"])-1==34
                break
            last+=len(section["lines"])
        (repo/"config.txt").write_text("password=fixture-value",encoding="utf8")
        try:
            server.dispatch("workspace_preview",dict(requests,path="config.txt"))
        except server.Notice as exc:
            assert "已隐藏" in str(exc) and "fixture" not in str(exc)
        else:
            raise AssertionError("preview exposed credential-like material")
        js("$('closeSource').click();$('question').value='沿用刚才的来源';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.length===2 && state.turns.at(-1).status==='done'"))
        assert js("state.turns.at(-1).evidence")==["notes.md#L2"]
        js("document.querySelectorAll('.markdown-answer')[1].querySelector('.cite').click()")
        wait(lambda:js("!document.querySelector('aside').hidden && $('sourcePath').textContent==='notes.md · L2'"))
        other=tmp/"other"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        try:
            check()
        except server.Notice:
            pass
        else:
            raise AssertionError("opened evidence from a detached workspace")
    print("PASS citation comparison, adjacent pages, keyboard focus at EOF, return to reference and workspace isolation")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

import json
import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    project=tmp/"project"
    project.mkdir()
    tid=server.dispatch("new",dict(root=str(project)))
    resume=threading.Event()
    stages=iter(("initial","finished","answer"))
    def model(cfg,messages,tools):
        stage=next(stages)
        names={tool["function"]["name"] for tool in tools}
        assert "update_plan" in names
        assert not names.intersection({"run_terminal","edit_files","create_chat_file","save_attachment_draft"})
        assert "只读计划模式" in messages[0]["content"]
        if stage=="answer":
            return {"role":"assistant","content":"已核对输入并整理结果。"}
        if stage=="finished":
            assert resume.wait(15)
        statuses=("in_progress","pending") if stage=="initial" else ("completed","completed")
        steps=[{"text":text,"status":status} for text,status in zip(("核对输入","整理结果"),statuses)]
        return {"role":"assistant","content":None,"tool_calls":[{"id":stage,"type":"function","function":{
            "name":"update_plan","arguments":json.dumps({"steps":steps})}}]}
    with patch.object(agent,"completion",model), open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js=tab.js
        try:
            js("$('question').value='请核对并整理'; $('question').dispatchEvent(new Event('input')); $('plus').click(); $('planDraftAction').click()")
            assert js("!$('readOnlyMode').hidden && $('question').value==='/plan 请核对并整理'")
            js("$('composer').requestSubmit()")
            wait(lambda:js("document.querySelector('.turn-plan summary')?.textContent.includes('0/2')"))
            assert js("document.querySelector('.turn-plan li').textContent")=="进行中核对输入"
            js("document.querySelector('.turn-plan summary').click()")
        finally:
            resume.set()
        wait(lambda:js("state.turns.at(-1).status==='done'"))
        assert js("document.querySelector('.turn-plan summary').textContent")=="执行计划 · 2/2"
        assert js("document.querySelectorAll('.turn-plan').length===1 && !document.querySelector('.turn-plan').open")
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('.turn-plan summary')?.textContent.includes('2/2')"))
        assert js("document.querySelectorAll('.turn-plan [data-status=completed]').length===2")
        def unexpected_write(cfg,messages,tools):
            if messages[-1]["role"]=="tool":
                assert "没有该工具的权限" in messages[-1]["content"]
                return {"role":"assistant","content":"请在实施时创建文件。"}
            return {"role":"assistant","content":None,"tool_calls":[{"id":"unavailable","type":"function",
                "function":{"name":"create_chat_file","arguments":'{"name":"idea.md","content":"sample"}'}}]}
        with patch.object(agent,"completion",unexpected_write):
            js("$('question').value='/plan 规划一份文档'; $('composer').requestSubmit()")
            wait(lambda:js("state.turns.length===2 && state.turns[1].status==='done'"))
        assert js("state.turns[1].events[0].status==='error' && !state.turns[1].attachments.length")
        first=js("state.turns[0].id")
        js("$('question').value='已有草稿'; document.querySelector('.implement-plan').click()")
        assert js("$('question').value==='已有草稿'")
        js("$('question').value=''; document.querySelector('.implement-plan').click()")
        assert js("$('question').value")==f"/implement #{first} "
        assert not (project/"result.txt").exists() and js("state.turns.length===2")
        def implement(cfg,messages,tools):
            if messages[-1]["role"]=="tool":
                return dict(role="assistant",content="已按选中的计划完成。")
            prompt=messages[-1]["content"]
            assert "已核对输入并整理结果" in prompt and "请在实施时创建文件" not in prompt
            assert "只写结果" in prompt and "edit_files" in {t["function"]["name"] for t in tools}
            return dict(role="assistant",content=None,tool_calls=[dict(id="file",type="function",
                function=dict(name="edit_files",arguments=json.dumps(dict(operations=[dict(op="write",path="result.txt",text="ok")]))))])
        with patch.object(agent,"completion",implement):
            js("$('question').value+='只写结果'; $('composer').requestSubmit()")
            wait(lambda:js("!!document.querySelector('.approval-card h3')"))
            assert not (project/"result.txt").exists()
            js("document.querySelector('.approval-actions button').click()")
            wait(lambda:js("state.turns.at(-1).answer==='已按选中的计划完成。'"))
        assert (project/"result.txt").read_text()=="ok"
        js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='查看原方案').click()")
        assert js("document.activeElement.id")=="answer-"+str(first)
        other=tmp/"other"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        js("refresh(active)")
        assert js("!document.querySelector('.implement-plan')")
        js(f"$('question').value='/implement #{first}'; $('composer').requestSubmit()")
        wait(lambda:js("state.turns.length===4 && state.turns.at(-1).status==='error'"))
        assert "没有匹配" in js("state.turns.at(-1).detail") and not list(other.iterdir())
    print("PASS read-only plans, specific plan into editable draft, scoped implementation, actual file approval, source navigation and move")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

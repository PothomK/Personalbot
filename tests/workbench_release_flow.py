import argparse
import json
import os
from pathlib import Path
import tempfile
import threading

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    project=tmp/"project"
    project.mkdir()
    server.dispatch("new",dict(root=str(project)))
    release=threading.Event()
    def model(cfg,messages,tools):
        last=messages[-1]
        names={t["function"]["name"] for t in tools}
        if last["role"]=="tool":
            assert "error" not in json.loads(last["content"])
            return dict(role="assistant",content="文件已经写入。")
        prompt=last["content"]
        if prompt.startswith("/plan "):
            assert "edit_files" not in names
            return dict(role="assistant",content="在入口文件保留一行结果。")
        if prompt.startswith("/implement "):
            assert "在入口文件保留一行结果" in prompt and "edit_files" in names
            return tools_message("edit_files",operations=[dict(op="write",path="result.txt",text="verified")])
        if prompt.startswith("本轮补充要求："):
            return dict(role="assistant",content="按要求只给结论。")
        assert release.wait(15)
        return tools_message("edit_files",operations=[dict(op="write",path="late.txt",text="late")])
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def type_text(text):
            js("$('question').value="+json.dumps(text)+"; $('question').dispatchEvent(new Event('input'))")
        type_text("/plan 规划一次写入")
        js("$('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.implement-plan')"))
        js("document.querySelector('.implement-plan').click(); $('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.approval-card h3')"))
        assert not (project/"result.txt").exists()
        js("$('pendingAction').click()")
        assert js("document.activeElement.matches('.approval-card h3') && $('pendingAction').textContent==='查看审批'")
        assert not (project/"result.txt").exists()
        js("$('showApprovals').click(); $('approvalTopics').firstElementChild.click()")
        wait(lambda:js("document.activeElement.matches('.approval-card h3')"))
        js("document.querySelector('.approval-actions button').click()")
        wait(lambda:js("state.turns.at(-1).answer==='文件已经写入。'"))
        assert (project/"result.txt").read_text()=="verified"
        js("document.querySelector('.file-result').click()")
        wait(lambda:js("$('changeReview').open"))
        js("$('reviewPatch').querySelector('.diff-gutter').click(); [...$('reviewActions').children].find(b=>b.textContent==='添加意见').click()")
        js("const reviewText=$('reviewNoteList').querySelector('textarea');reviewText.value='核对这一行';reviewText.dispatchEvent(new Event('input'));$('copyReviewNotes').click()")
        assert js("!$('changeReview').open && $('question').value.includes('核对这一行')")
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        js("$('composer').requestSubmit()")
        try:
            wait(lambda:js("!!state.turns.at(-1).model_wait && !$('question').readOnly"))
            type_text("只给结论")
            assert js("!$('steerWait').hidden && $('send').getBoundingClientRect().right<=innerWidth")
            js("$('steerWait').click()")
            wait(lambda:js("state.turns.at(-1).inputs?.[0].status==='pending'"))
        finally:
            release.set()
        wait(lambda:js("state.turns.at(-1).answer==='按要求只给结论。'"))
        assert js("state.turns.length===3 && state.turns.at(-1).inputs[0].status==='included'")
        assert not (project/"late.txt").exists()
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('.turn-input')?.textContent.includes('已加入模型请求')"))
        assert js("state.turns[1].events.some(e=>e.tool==='implementation_plan')")
        type_text("这次在审批中停止")
        js("$('composer').requestSubmit()")
        wait(lambda:js("!!document.querySelector('.approval-card h3')"))
        wait(lambda:js("$('send').getAttribute('aria-label')==='停止本轮' && !$('send').disabled"))
        js("$('send').click()")
        wait(lambda:js("state.turns.at(-1)?.status==='stopped'"))
        assert not (project/"late.txt").exists() and (project/"result.txt").read_text()=="verified"
    print("PASS standalone EXE in Chrome: read-only plan, selected implementation, local file approval, anchored feedback and mobile steering")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package.resolve())

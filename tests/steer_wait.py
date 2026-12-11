import json
import os
from pathlib import Path
import tempfile
import threading
import uuid
from unittest.mock import patch

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import server
    server.initialize()
    project=tmp/"project"
    project.mkdir()
    tid=server.dispatch("new",dict(root=str(project)))
    server.dispatch("access",dict(topic=tid,access="write"))
    cfg=dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1")
    server.dispatch("settings",cfg)
    release=threading.Event()
    def model(config,messages,tools,*,publish=None):
        prompt=messages[-1]["content"]
        if prompt.startswith("本轮补充要求："):
            if "边界" in prompt:
                assert "edit_files" not in {t["function"]["name"] for t in tools}
            return dict(role="assistant",content="采用："+prompt)
        if publish:
            publish("较早的回复片段")
        assert release.wait(15)
        if publish:
            publish("已经被替代的后续片段")
        return tools_message("edit_files",operations=[dict(op="write",path="late.txt",text="late")])
    with patch.object(agent,"completion",model),open_ui(tmp,server,None) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def input_text(text):
            js("$('question').value="+json.dumps(text)+"; $('question').dispatchEvent(new Event('input'))")
        def begin(prompt):
            release.clear()
            input_text(prompt)
            js("$('composer').requestSubmit()")
            wait(lambda:js("!!state.turns.at(-1)?.model_wait && !$('question').readOnly"))
            return js("state.turns.at(-1).id")
        def steer(note):
            input_text(note)
            assert js("!$('steerWait').hidden")
            js("$('steerWait').click()")
            wait(lambda:js("state.turns.at(-1).inputs?.at(-1).status==='pending' && $('question').value===''"))
        try:
            first=begin("检查项目")
            steer("只给出检查结论")
            tab.call("Page.reload")
            wait(lambda:js("document.querySelector('.turn-input')?.textContent.includes('只给出检查结论')"))
            release.set()
            wait(lambda:js("state.turns[0].status==='done'"))
            assert js("state.turns.length===1 && state.turns[0].inputs[0].status==='included' && !state.turns[0].events.length")
            assert "只给出检查结论" in js("state.turns[0].answer")
            assert not (project/"late.txt").exists()
            child=server.dispatch("quote_turn",dict(topic=tid,turn=first,epoch=1,request_id=str(uuid.uuid4())))
            assert "只给出检查结论" in server.dispatch("state",dict(topic=child))["turns"][0]["question"]
            server.dispatch("settings",dict(cfg,stream=True))
            begin("/plan 设计测试")
            steer("只补边界条件")
            release.set()
            wait(lambda:js("state.turns.at(-1).answer.includes('只补边界条件')"))
            assert not js("document.querySelector('.stream-preview')") and not (project/"late.txt").exists()
            begin("验证重启")
            steer("待恢复的补充")
            server.initialize()
            release.set()
            js("refresh(active)")
            wait(lambda:js("state.turns.at(-1).inputs[0].status==='unused'"))
            js("[...document.querySelectorAll('.turn-input button')].find(b=>b.textContent==='放回草稿').click()")
            assert js("$('question').value==='待恢复的补充' && state.turns.at(-1).status==='error'")
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
            wait(lambda:js("$('topicFinder').open"))
            tab.call("Input.insertText",text="待恢复的补充")
            wait(lambda:js("!!$('topicMatches').querySelector('mark')"))
            js("$('topicMatches').querySelector('button').click()")
            wait(lambda:js("document.activeElement.classList.contains('turn-input')"))
            assert not (project/"late.txt").exists()
        finally:
            release.set()
    print("PASS in-turn steering, late tools discarded, persisted acknowledgement, fixed permissions, quote and interrupted recovery")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

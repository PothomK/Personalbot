import argparse
import json
import os
from pathlib import Path
import tempfile
import threading

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    tid=server.dispatch("state",{})["active"]
    requests=[]
    gates={text:threading.Event() for text in ("开始","继续测试","检查配置")}
    def model(cfg,messages,tools):
        text=messages[-1]["content"]
        requests.append(text)
        if text in gates:
            assert gates[text].wait(20)
        return dict(role="assistant",content="完成 "+text)

    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def submit(text):
            js("$('question').value="+json.dumps(text)+";$('question').dispatchEvent(new Event('input'));$('composer').requestSubmit()")
            wait(lambda:js("!$('question').readOnly && !$('question').value"))
        def toggle(paused):
            js("$('pauseQueue').click()")
            wait(lambda:js("!$('pauseQueue').disabled && !!state.followup?.paused==="+json.dumps(paused)))
        def reject(action,**args):
            try:
                server.dispatch(action,dict(topic=tid,epoch=0,**args))
            except server.Notice:
                return
            raise AssertionError((action,args))
        try:
            submit("开始")
            wait(lambda:js("!!state.turns.at(-1)?.model_wait"))
            submit("第一项")
            submit("第二项")
            turn=js("state.turns.at(-1).id")
            stamp=js("state.queue_stamp")
            tab.call("Emulation.setDeviceMetricsOverride",width=320,height=790,deviceScaleFactor=1,mobile=True)
            toggle(True)
            assert js("$('queuedStatus').textContent==='已暂停 · 2' && $('pauseQueue').textContent==='继续队列'")
            assert js("$('queuedMessage').scrollWidth<=$('queuedMessage').clientWidth")
            reject("set_queue_paused",paused=False,queue_stamp=stamp)
            reject("queue_followup",turn=turn,text="旧窗口误发")
            gates["开始"].set()
            wait(lambda:js("state.turns[0].status==='done'"))
            assert requests==["开始"] and js("state.turns.length===1 && state.followup.paused")
            tab.call("Page.reload")
            wait(lambda:js("document.getElementById('pauseQueue')?.textContent==='继续队列'"))
            js("$('question').value='第三项';$('question').dispatchEvent(new Event('input'))")
            assert js("$('send').getAttribute('aria-label')==='加入队列' && !$('send').disabled")
            js("$('send').click()")
            wait(lambda:js("state.remaining_followups?.length===2 && !$('question').readOnly"))
            assert requests==["开始"] and js("state.remaining_followups.every(item=>item.paused)")
            js("$('editQueued').click();$('queuePosition').value=3;$('queuePosition').dispatchEvent(new Event('change'));$('saveQueueEdit').click()")
            wait(lambda:js("!$('queueEditor').open && state.followup.text==='第二项'"))
            stamp=js("state.queue_stamp")
            js("$('question').value='保留我的草稿';$('question').dispatchEvent(new Event('input'));$('pauseQueue').click()")
            wait(lambda:js("state.turns.length===4 && state.turns.at(-1).status==='done' && !state.followup"))
            reject("set_queue_paused",paused=False,queue_stamp=stamp)
            assert requests==["开始","第二项","第三项","第一项"],requests
            assert js("$('question').value==='保留我的草稿'")
            submit("继续测试")
            wait(lambda:js("!!state.turns.at(-1)?.model_wait"))
            submit("回复后执行")
            toggle(True)
            previous_pause=js("state.queue_stamp")
            toggle(False)
            toggle(True)
            reject("set_queue_paused",paused=False,queue_stamp=previous_pause)
            toggle(False)
            assert requests[-1]=="继续测试"
            gates["继续测试"].set()
            wait(lambda:js("state.turns.at(-1).answer==='完成 回复后执行'"))
            assert requests.count("回复后执行")==1
            submit("检查配置")
            wait(lambda:js("!!state.turns.at(-1)?.model_wait"))
            submit("不能转发到另一个模型")
            toggle(True)
            gates["检查配置"].set()
            wait(lambda:js("state.turns.at(-1).status==='done'"))
            server.dispatch("settings",dict(provider="自定义",model="other",base="http://127.0.0.1:1/v1"))
            js("$('pauseQueue').click()")
            wait(lambda:js("$('pauseQueue').hidden && $('queuedReason').textContent.includes('模型配置已变化')"))
            assert js("state.followup.held===1 && state.turns.length===7")
            assert len(requests)==7
            reject("set_queue_paused",paused=False,queue_stamp=js("state.queue_stamp"))
        finally:
            for gate in gates.values():
                gate.set()
    print("PASS pause during reply, append after completion, reorder, stale window, resume once and model isolation")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

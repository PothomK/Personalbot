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
    project=tmp/"project"
    project.mkdir()
    server.dispatch("new",dict(root=str(project)))
    calls=[]
    def model(cfg,messages,tools):
        calls.append(messages)
        prompt=messages[-1]["content"]
        if prompt.startswith("本轮补充要求："):
            assert [m["role"] for m in messages[-4:]]==["assistant","tool","tool","user"]
            assert [m["tool_call_id"] for m in messages[-3:-1]]==["call","inspect"]
            assert "skipped" in json.loads(messages[-2]["content"])
            assert "error" not in json.loads(messages[-3]["content"])
            return dict(role="assistant",content=prompt)
        batch=tools_message("edit_files",operations=[dict(op="write",path=prompt+".txt",text="verified")])
        batch["tool_calls"].append(dict(tools_message("read_file",path="one.txt")["tool_calls"][0],id="inspect"))
        return batch
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=780,deviceScaleFactor=1,mobile=True)
        def fill(text):
            js("$('question').value="+json.dumps(text)+"; $('question').dispatchEvent(new Event('input'))")
        def start(text):
            fill(text)
            js("$('composer').requestSubmit()")
            wait(lambda:js("!!state.turns.at(-1)?.tool_wait && !!document.querySelector('.approval-card h3')"))
            return js("state.turns.at(-1).tool_wait")
        def pending():
            wait(lambda:js("state.turns.at(-1).inputs?.at(-1).status==='pending' && !$('question').readOnly"))
            assert js("!!document.querySelector('.approval-card h3') && $('steerWait').hidden && !state.followup")
        def steer(text):
            fill(text)
            assert js("""!$('steerWait').hidden && !$('pendingAction').hidden && !$('steerWait').disabled &&
                $('pendingAction').getBoundingClientRect().right<=$('steerWait').getBoundingClientRect().left &&
                $('steerWait').getBoundingClientRect().right<=$('send').getBoundingClientRect().left &&
                $('send').getBoundingClientRect().right<=innerWidth && document.documentElement.scrollWidth<=innerWidth""")
            js("$('steerWait').click()")
            pending()
        token=start("one")
        steer("只执行本次写入")
        assert not (project/"one.txt").exists() and len(calls)==1
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('.turn-input')?.textContent.includes('等待当前操作结束')"))
        js("document.querySelector('.approval-actions button').click()")
        wait(lambda:js("state.turns.at(-1)?.answer==='本轮补充要求：只执行本次写入'"))
        assert (project/"one.txt").read_text()=="verified" and len(calls)==2
        assert js("state.turns.at(-1).inputs[0].status==='included' && !state.turns.at(-1).events.some(e=>e.tool==='read_file')")
        start("two")
        assert js("api('steer_wait',{topic:active,epoch:0,turn:state.turns.at(-1).id,text:'过期',token:"+json.dumps(token)+"}).then(()=>false,()=>true)")
        fill("放进队列再移入")
        js("$('composer').requestSubmit()")
        wait(lambda:js("!!state.followup && !$('editQueued').disabled"))
        fill("原草稿")
        js("$('editQueued').click();$('steerQueued').click()")
        pending()
        assert js("$('question').value==='原草稿' && state.turns.at(-1).inputs[0].text==='放进队列再移入'")
        js("document.querySelector('.approval-actions button:last-child').click()")
        wait(lambda:js("state.turns.at(-1).inputs[0].status==='unused' && state.turns.at(-1).status==='done'"))
        assert len(calls)==3 and not (project/"two.txt").exists()
        start("three")
        steer("停止后可取回")
        js("$('send').click()")
        wait(lambda:js("state.turns.at(-1).status==='stopped' && state.turns.at(-1).inputs[0].status==='unused'"))
        js("[...document.querySelectorAll('.turn-input button')].at(-1).click()")
        assert js("$('question').value==='停止后可取回'") and len(calls)==4 and not (project/"three.txt").exists()
    print("PASS tool steering, approval isolation, skipped calls, queue promotion, reload, denial and stop recovery")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

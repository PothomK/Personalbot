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
    root=tmp/"project"
    root.mkdir()
    (root/"sample.txt").write_text("fixture")
    tid=server.dispatch("new",dict(root=str(root)))
    last_request=threading.Event()
    release=threading.Event()
    calls=[]
    def model(cfg,messages,tools):
        if not tools:
            return dict(role="assistant",content="摘要")
        calls.append(messages[-1]["role"])
        if len(calls)==4:
            last_request.set()
            assert release.wait(30)
        if len(calls)==4+17:
            return dict(role="assistant",content="已跨过原先的 16 次上限")
        return tools_message("read_file",path="sample.txt")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def configure(value,expected):
            js("$('openSettingsMenu').click();$('settings').click()")
            wait(lambda:js("!$('config').hidden && !$('settingsPage').hidden"))
            assert js("$('callLimit').value")==str(expected)
            js(f"$('callLimit').value='{value}';$('configForm').requestSubmit()")
            wait(lambda:js(f"state.settings.call_limit==={value} && !$('callLimit').disabled"))
            js("$('settingsBack').click()")
        def fill(text):
            js("$('question').value="+json.dumps(text)+";$('question').dispatchEvent(new Event('input'))")
        old=js("state.connection.stamp")
        assert server.dispatch("chat_status",dict(topic=tid))["call_limit"]==16
        for invalid in (True,4.0,-1,0,5,65,"64",None):
            try:
                server.dispatch("settings",dict(js("state.settings"),call_limit=invalid))
            except server.Notice:
                continue
            raise AssertionError(invalid)
        configure(4,16)
        assert js("state.connection.stamp")!=old
        tab.call("Page.reload")
        wait(lambda:js("typeof state!=='undefined' && state?.connection?.config?.call_limit===4"))
        try:
            fill("检查第一批")
            js("$('composer').requestSubmit()")
            wait(lambda:last_request.is_set() and js("$('chat').textContent.includes('第 4 / 4 次调用')"))
            last=js("state.turns.at(-1)")
            assert last["call_progress"]==dict(completed=3,limit=4)
            fill("下一轮请求")
            assert js("$('steerWait').hidden && !$('send').disabled")
            js("$('send').click()")
            wait(lambda:js("state.followup?.text==='下一轮请求'"))
            try:
                server.dispatch("steer_wait",dict(topic=tid,turn=last["id"],epoch=0,token=last["model_wait"],
                                                  text="不应采用",revision=js("state.followup.revision")))
            except server.Notice as exc:
                assert "最后一次" in str(exc)
            else:
                raise AssertionError("last request was interrupted")
            assert len(calls)==4
        finally:
            release.set()
        wait(lambda:js("state.turns.at(-1).status==='error' && state.followup?.held"))
        assert js("state.followup.text==='下一轮请求' && state.turns[0].detail.includes('4 次模型调用上限')")
        assert len(calls)==4 and js("!!document.querySelector('.resume-task')")
        configure(32,4)
        js("$('plus').click();$('showChatStatus').click()")
        wait(lambda:js("$('chatStatusBody').textContent.includes('本机每轮调用上限32 次')"))
        assert js("$('chatStatusBody').textContent.includes('上限 4 次')")
        js("$('chatStatus').close()")
        child=server.dispatch("new",dict(root=str(root)))
        js(f"select({child})")
        fill("继续第二批")
        js("$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1)?.status==='done'"))
        summary=server.dispatch("chat_status",dict(topic=child))["usage"]
        assert len(calls)==21 and summary["calls"]==17 and summary["call_limit"]==32
        assert js("state.turns.at(-1).answer.includes('跨过原先')")
    print("PASS default and configured call limits, final-call steering, held queue, historical usage and 17-step completion")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

import os
from pathlib import Path
import tempfile
import threading
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def delayed_publish(agent,server,steer=False):
    tid=server.dispatch("new",{})
    with server.db() as c:
        turn=c.execute("insert into turns(topic,question,status) values(?,'发布中的片段','running')",(tid,)).lastrowid
    redacting,resume,returned,finish=(threading.Event() for _ in range(4))
    original=agent.webtools.redact_links
    def redact(text):
        if text=="迟到的片段":
            redacting.set()
            assert resume.wait(8)
        return original(text)
    def model(*args,publish):
        publish("用户已经看见的片段")
        try:
            publish("迟到的片段")
        finally:
            returned.set()
            assert finish.wait(8)
        return {"role":"assistant","content":"迟到的回复"}
    outcome=[]
    def run():
        try:
            outcome.append(agent.wait_for_model(tid,turn,{"stream":True},[],[]))
        except agent.ModelWaitStopped:
            outcome.append("stopped")
    with patch.object(agent,"completion",model),patch.object(agent.webtools,"redact_links",redact):
        worker=threading.Thread(target=run)
        worker.start()
        try:
            assert redacting.wait(8)
            snapshot=server.dispatch("state",{"topic":tid})["turns"][-1]
            token=snapshot["model_wait"]
            assert snapshot["preview_text"]=="用户已经看见的片段"
            if steer:
                server.dispatch("steer_wait",dict(topic=tid,turn=turn,token=token,epoch=0,text="采用新要求"))
            else:
                server.dispatch("stop_wait",dict(topic=tid,turn=turn,token=token))
            resume.set()
            assert returned.wait(8)
            with agent.stream_lock:
                assert token not in agent.stream_previews,"stopped preview was republished"
            stored=server.dispatch("state",{"topic":tid})["turns"][-1]
            if steer:
                assert stored["inputs"][0]["status"]=="pending" and "preview_text" not in stored
            else:
                assert stored["answer"]=="用户已经看见的片段"
        finally:
            resume.set();finish.set();worker.join(10)
        assert not worker.is_alive()
        if steer:
            assert outcome[0][1]["text"]=="采用新要求"
        else:
            assert outcome==["stopped"]
            with patch.object(agent,"completion",side_effect=AssertionError("attempted a stopped model call")):
                try:
                    agent.wait_for_model(tid,turn,{"stream":True},[],[])
                except agent.ModelWaitStopped:
                    pass
                else:
                    raise AssertionError("a stopped turn acquired another wait")


def exercise(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp / "profile")
    import agent
    import server

    server.initialize()
    server.dispatch("settings", {"provider":"自定义", "model":"fixture", "base":"http://127.0.0.1:1/v1"})
    release = threading.Event()
    finished = threading.Event()
    worker = agent.run

    def delayed(*args):
        assert release.wait(15)
        return {"role":"assistant", "tool_calls":[{"id":"late", "function":{
            "name":"create_chat_file", "arguments":'{"name":"late.txt","content":"late"}'}}]}

    def observed(*args):
        try:
            return worker(*args)
        finally:
            if args[2] == "等待测试":
                finished.set()

    with patch.object(agent,"completion",delayed), patch.object(agent,"run",observed), \
            open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js = tab.js
        try:
            js("$('question').value='等待测试'; $('composer').requestSubmit()")
            wait(lambda: js("!!state.turns.at(-1)?.model_wait"))
            js("window.waitingTurn=state.turns.at(-1);$('composer').requestSubmit()")
            assert js("$('send').type==='button' && $('send').getAttribute('aria-label')==='停止生成' && state.turns.at(-1).model_wait===waitingTurn.model_wait")
            js("$('send').click()")
            wait(lambda: js("state.turns.at(-1)?.status === 'stopped'"))
            js("$('question').value='请记住：回答要简洁'; $('composer').requestSubmit()")
            wait(lambda: js("state.turns.at(-1)?.answer.includes('已保存')"))
            assert js("""api('stop_wait',{topic:active,turn:waitingTurn.id,token:waitingTurn.model_wait})
                .then(()=>false,()=>true)""")
        finally:
            release.set()
        assert finished.wait(5)
        js("refresh(active)")
        assert js("state.turns[0].status==='stopped' && !state.turns[0].events.length && !state.turns[0].attachments.length")
        server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1",stream=True))
        release.clear()
        def streaming(*args,publish):
            publish("已完成第一步。\nhttps://example.org/?token=synthetic")
            return delayed(*args)
        with patch.object(agent,"completion",streaming):
            try:
                js("$('question').value='流式等待'; $('composer').requestSubmit()")
                wait(lambda:js("!!document.querySelector('.stream-preview')"))
                js("$('question').value='队列样本'; $('composer').requestSubmit()")
                wait(lambda:js("state.followup?.text==='队列样本'"))
                js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='停止等待').click()")
                wait(lambda:js("state.turns.at(-1).status==='partial'"))
                assert js("state.turns.at(-1).answer")== "已完成第一步。\n…"
                assert js("state.followup.held && $('queuedReason').textContent==='已停止等待上一轮'")
            finally:
                release.set()
        tab.call("Page.reload")
        wait(lambda:js("!!document.querySelector('.markdown-answer') && typeof state!=='undefined' && state?.turns.length===3"))
        assert js("state.turns[2].status==='partial' && !state.turns[2].attachments.length && !state.turns[2].events.length")
        assert js("state.turns[2].detail.includes('已停止生成') && !$('chat').textContent.includes('synthetic')")
    delayed_publish(agent,server)
    delayed_publish(agent,server,steer=True)
    print("PASS stop before/after text, preserved preview, held queue, reload, delayed tool and publication rejection")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

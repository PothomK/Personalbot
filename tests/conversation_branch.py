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
    root=tmp/"project"
    root.mkdir()
    parent=server.dispatch("new",dict(root=str(root)))
    server.dispatch("access",dict(topic=parent,access="write"))
    with server.db() as c:
        def add(question,answer,status="done"):
            return c.execute("insert into turns(topic,question,answer,status) values(?,?,?,?)",
                             (parent,question,answer,status)).lastrowid
        add("第一条要求","保存纯文本")
        add("!直接运行","命令私有输出")
        add("失败的调用","尚未确认的结果","error")
        plan=add("/plan 确定颜色","方案已完成")
        c.execute("update turns set events=?,exchange=? where id=?",
                  (json.dumps([dict(tool="request_user_input",status="done",question="选哪种颜色？",response="深绿色")]),
                   json.dumps([dict(role="tool",content="原始工具载荷")]),plan))
        end=add("最后一个分支点","准备完毕")
        c.execute("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,?,?,?)",
                  (parent,end,"sample","使用键盘","included"))
        add("后面的消息","这句话不在分支里")
    requests=[]
    def model(cfg,messages,tools):
        requests.append(messages)
        return dict(role="assistant",content="分支继续成功")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        js("$('question').value='原对话草稿';$('question').dispatchEvent(new Event('input'))")
        js(f"$('answer-{end}').nextElementSibling.querySelector('.branch-answer').click()")
        wait(lambda:js("state.quote?.branched && state.turns.length===3"))
        child=js("active")
        seed=js("state.quote.turn")
        assert child!=parent and js("state.topics.find(t=>t.id===active).access==='read'")
        assert js("state.turns.every(t=>t.origin==='quote' && !t.events.length && !t.attachments.length)")
        assert js("state.turns.at(-1).answer==='准备完毕' && !$('question').value && !state.followup")
        assert not requests
        with server.db() as c:
            key=c.execute("select request_id from topic_quotes where topic=?",(child,)).fetchone()[0]
            assert c.execute("select count(*) from turns where topic=?",(parent,)).fetchone()[0]==6
        args=dict(topic=parent,turn=end,epoch=1,request_id=key)
        assert server.dispatch("branch_turn",args)==child
        try:
            server.dispatch("quote_turn",args)
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted a conflicting operation for a completed request")
        js("document.querySelector('.quote-origin').click()")
        wait(lambda:js(f"active==={parent} && document.activeElement.id==='question-{end}'"))
        assert js("$('question').value==='原对话草稿'")
        assert js("document.querySelector('.related-topics').textContent==='相关对话 · 1'")
        assert js("document.querySelectorAll('.related-topics').length===1")
        continuation=server.dispatch("quote_turn",dict(args,request_id="second-continuation"))
        server.dispatch("rename_topic",dict(topic=continuation,title="单轮续聊"+"A"*50))
        server.dispatch("archive",dict(topic=continuation,archived=True))
        server.dispatch("rename_topic",dict(topic=child,title="尝试另一个方案"))
        server.dispatch("rename_topic",dict(topic=parent,title="更新后的来源"))
        js("refresh(active)")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=760,deviceScaleFactor=1,mobile=True)
        js("document.querySelector('.related-topics').click()")
        assert js("document.activeElement.textContent.includes('尝试另一个方案') && $('topicMenu').children.length===2")
        assert js("$('topicMenu').scrollWidth===$('topicMenu').clientWidth && $('topicMenu').getBoundingClientRect().right<=innerWidth")
        def key(name):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name)
        key("End")
        assert js("document.activeElement.textContent.includes('已归档')")
        key("Escape")
        assert js("document.activeElement.matches('.related-topics')")
        js("document.activeElement.click();$('topicMenu').lastElementChild.click()")
        wait(lambda:js(f"active==={continuation} && $('composer').hidden"))
        assert js("document.querySelector('.quote-origin').textContent.includes('更新后的来源')")
        js("document.querySelector('.quote-origin').click()")
        wait(lambda:js(f"active==={parent} && document.activeElement.id==='question-{end}'"))
        server.dispatch("delete_topic",dict(topic=continuation))
        js("refresh(active)")
        assert js("document.querySelector('.related-topics').textContent==='相关对话 · 1'")
        js("document.querySelector('.related-topics').click();$('topicMenu').firstElementChild.click()")
        wait(lambda:js(f"active==={child} && document.activeElement.id==='question-{seed}'"))
        tab.call("Page.reload")
        wait(lambda:js("!!document.querySelector('.quote-origin') && !!state.quote?.branched"))
        js("$('question').value='请继续';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).answer==='分支继续成功'"))
        assert len(requests)==1
        material="\n".join(m["content"] for m in requests[0])
        assert all(text in material for text in ("第一条要求","保存纯文本","选哪种颜色？","深绿色","准备完毕","使用键盘","请继续"))
        assert not any(text in material for text in ("原始工具载荷","命令私有输出","尚未确认的结果","这句话不在分支里","原对话草稿"))
        js("document.querySelector('.quote-origin').click()")
        wait(lambda:js(f"active==={parent}"))
        with server.db() as c:
            c.executemany("insert into turns(topic,question,answer,status) values(?,?,'后来回答','done')",
                          [(child,f"后续 {i}") for i in range(160)])
        tab.call("Page.reload")
        wait(lambda:js("!!document.querySelector('.related-topics')"))
        js("document.querySelector('.related-topics').click();$('topicMenu').firstElementChild.click()")
        wait(lambda:js(f"active==={child} && document.activeElement.id==='question-{seed}'"))
        assert js("state.turns.length===50 && !!historical")
        js("document.querySelector('.quote-origin').click()")
        wait(lambda:js(f"active==={parent} && document.activeElement.id==='question-{end}'"))
        server.dispatch("delete_topic",dict(topic=child))
        js("refresh(active)")
        assert not js("!!document.querySelector('.related-topics')")
        assert js("$('question').value==='原对话草稿'") and len(requests)==1
        assert not list(root.iterdir())
    print("PASS scoped history branch, confirmed decisions, original draft, idempotency, reload and model context")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

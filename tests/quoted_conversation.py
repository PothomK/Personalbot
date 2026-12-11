import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import agent
    import memory
    import server
    server.initialize()
    repo=tmp/"项目"
    repo.mkdir()
    tid=server.dispatch("new",dict(root=str(repo)))
    server.dispatch("access",dict(topic=tid,access="write"))
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with server.db() as c:
        c.execute("insert into channel_topics(instance,chat,is_group,discussion,topic) values(1,'sender-A',0,'',?)",(tid,))
        owner,source_root=memory.scope(c,tid)
        c.executemany("insert into prefs(owner,text) values(?,?)",[(owner,"发送者甲偏好"),("local","本机独有偏好")])
        direct=c.execute("insert into turns(topic,question,answer,status) values(?,'!fixture','直接命令输出','done')",(tid,)).lastrowid
        turn=c.execute("""insert into turns(topic,question,answer,status,origin,exchange) values(?, ?, ?, 'done','channel',?)""",
                       (tid,"第一步\n如何做？","先运行样例。",json.dumps([dict(role="tool",content="历史工具原文")]))).lastrowid
        c.execute("insert into turns(topic,question,answer,status) values(?,'后来问题','后来答案','done')",(tid,))
    def model(cfg,messages,tools):
        text=str(messages)
        assert all(value in text for value in ("从原对话引用","第一步","先运行样例","发送者甲偏好","继续说明"))
        assert all(value not in text for value in ("直接命令输出","历史工具原文","本机独有偏好","后来答案"))
        return dict(role="assistant",content="下一步检查结果。")
    with patch.object(agent,"completion",model), open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js=tab.js
        wait(lambda:js(f"active==={tid} && document.querySelectorAll('.quote-answer').length===2"))
        js("$('question').value='留在原对话的草稿'; $('question').dispatchEvent(new Event('input'))")
        js(f"$('answer-{turn}').nextElementSibling.querySelector('.quote-answer').click()")
        wait(lambda:js("!!state.quote && state.turns.length===1"))
        child=js("active")
        assert child!=tid and js("state.turns[0].origin==='quote' && $('access').value==='read' && !$('question').value")
        assert js("state.turns[0].answer==='先运行样例。' && !!document.querySelector('button.quote-origin')")
        with server.db() as c:
            key=c.execute("select request_id from topic_quotes where topic=?",(child,)).fetchone()[0]
            assert memory.scope(c,child)==(owner,source_root), (memory.scope(c,child),owner,source_root)
            assert not c.execute("select 1 from channel_topics where topic=?",(child,)).fetchone()
            assert not c.execute("select 1 from channel_requests where topic=?",(child,)).fetchone()
        assert server.dispatch("quote_turn",dict(topic=tid,turn=turn,epoch=1,request_id=key))==child
        js("document.querySelector('button.quote-origin').click()")
        wait(lambda:js(f"active==={tid} && document.activeElement.id==='question-{turn}'"))
        assert js("$('question').value==='留在原对话的草稿'")
        js(f"select({child})")
        wait(lambda:js(f"active==={child}"))
        js("$('question').value='继续说明'; $('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).answer==='下一步检查结果。'"))
        try:
            server.dispatch("quote_turn",dict(topic=tid,turn=direct,epoch=1,request_id="cannot-copy-direct"))
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted direct terminal output")
        other=tmp/"其他项目"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        independent=server.dispatch("quote_turn",dict(topic=tid,turn=turn,epoch=2,request_id="moved-project-test"))
        with server.db() as c:
            assert memory.scope(c,independent)==(owner,"")
        server.dispatch("delete_topic",dict(topic=tid))
        js("refresh(active)")
        wait(lambda:js("document.querySelector('small.quote-origin')?.textContent.includes('原对话已删除')"))
        assert js("state.turns[0].answer==='先运行样例。'")
        with server.db() as c:
            assert memory.scope(c,child)==(owner,source_root)
    print("PASS scoped reply continuation, draft preservation, source navigation and deletion, no channel delivery or tool replay")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

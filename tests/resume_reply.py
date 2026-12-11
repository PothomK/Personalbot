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
    import agent
    import server
    server.initialize()
    root=tmp/"sample"
    root.mkdir()
    (root/"readme.txt").write_text("CURRENT_FILE")
    other=server.dispatch("new",dict(root=str(root)))
    tid=server.dispatch("new",dict(root=str(root)))
    with server.db() as c:
        def add(question,answer,status="partial",events=(),topic=tid):
            return c.execute("insert into turns(topic,question,answer,status,events) values(?,?,?,?,?)",
                             (topic,question,answer,status,json.dumps(events))).lastrowid
        def change(label):
            entry=dict(path="readme.txt",action="修改",diff="--- a\n+++ b\n@@ -1 +1 @@\n-old\n+"+label+"\n")
            return add("修改","已完成","done",[dict(tool="edit_files",status="done",changes=[entry])])
        wrong=add("other","FOREIGN",topic=other)
        command=add("!local","NOT_SHARED")
        source=add("原始长问题","开头不要重复"+('换行\n"\\🌲'*6500)+"第一份回复的断点🌲")
        for state,note in (("included","确认补充"),("unused","UNUSED_NOTE")):
            c.execute("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,?,?,?)",
                      (tid,source,state,note,state))
        c.execute("update turns set exchange=? where id=?",
                  (json.dumps([dict(role="tool",content="OLD_TOOL_RESPONSE")]),source))
        confirmed=dict(tool="request_user_input",status="done",question="哪种类型？",response="已确认方案类型")
        plan=add("/plan 规划需求","方案第一段",events=[confirmed])
        more=add(f"/plan /resume #{plan} 使用简体中文","方案第二段")
        change("ORIGINAL_DIFF")
        review=add("/review 检查写回","旧审阅断点")
        latest=change("NEWER_DIFF")
        c.execute("update topics set through_id=?,summary='更早摘要' where id=?",(latest,tid))
        location=server.topic(c,tid)["root"]
        for target in (command,wrong,plan,review,latest,latest+1,0,-1,"9999999999999999999"):
            try:
                agent.reply_material(c,tid,latest+1,location,f"/resume #{target}")
            except server.Notice:
                continue
            raise AssertionError(target)
    calls=[]
    def model(cfg,messages,tools):
        calls.append((messages,tools))
        if len(calls)==1:
            return tools_message("read_file",path="readme.txt")
        return dict(role="assistant",content="接续内容"+str(len(calls)))
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def resume(turn):
            js(f"""document.querySelector('.resume-reply[aria-label="续写第 {turn} 轮回复"]').click()""")
        def send(index):
            js("$('composer').requestSubmit()")
            wait(lambda:js(f"state.turns.at(-1).answer==='接续内容{index}'"))
        wait(lambda:js("!!document.querySelector('.resume-reply')"))
        js("$('question').value='保留草稿'")
        resume(source)
        assert js("$('question').value")=="保留草稿"
        js("$('question').value=''")
        resume(source)
        assert js("$('question').value").startswith(f"/resume #{source} ")
        js("$('question').value+='加上验证步骤'")
        send(2)
        for messages,tools in calls:
            text=str(messages)
            assert all(s in text for s in ("原始长问题","确认补充","仅提供末段","第一份回复的断点🌲","加上验证步骤"))
            assert not any(s in text for s in ("UNUSED_NOTE","OLD_TOOL_RESPONSE","开头不要重复","NOT_SHARED","FOREIGN"))
            assert agent.size([tools,messages])<=32000
        assert "CURRENT_FILE" in calls[1][0][-1]["content"]
        js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='查看原回复').click()")
        assert js("document.activeElement.id")==f"answer-{source}"
        resume(more)
        assert js("$('question').value").startswith(f"/plan /resume #{more} ")
        send(3)
        plan_text=str(calls[-1][0])
        assert all(s in plan_text for s in ("规划需求","已确认方案类型","方案第一段","使用简体中文","方案第二段"))
        js("document.querySelector('.implement-plan').click()")
        send(4)
        implementation=calls[-1][0][-1]["content"]
        assert all(s in implementation for s in ("方案第一段","方案第二段","接续内容3","已确认方案类型"))
        resume(review)
        assert js("$('question').value").startswith(f"/review /resume #{review} ")
        send(5)
        review_text=calls[-1][0][-1]["content"]
        assert "ORIGINAL_DIFF" in review_text and "NEWER_DIFF" not in review_text
        for index in (2,4):
            assert not {"run_terminal","edit_files"} & {t["function"]["name"] for t in calls[index][1]}
        destination=tmp/"other"
        destination.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(destination)))
        js("refresh(active)")
        assert not js("document.querySelector('.resume-reply')!==null")
        js(f"$('question').value='/resume #{source}';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).status==='error'"))
        assert len(calls)==5
    print("PASS reply suffix after compaction, notes, multi-step tools, chained plan, review anchor and scope isolation")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

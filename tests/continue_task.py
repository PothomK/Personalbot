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


def boundaries(server,root,tid):
    import agent
    other=server.dispatch("new",dict(root=str(root)))
    with server.db() as c:
        def add(question,events=(),status="stopped",owner=tid,origin="local"):
            return c.execute("insert into turns(topic,question,status,events,origin) values(?,?,?,?,?)",
                             (owner,question,status,json.dumps(events),origin)).lastrowid
        invalid=[add("!local"),add("direct marker",[dict(tool="run_terminal",direct=True)]),
                 add("foreign",owner=other),add("channel",origin="channel"),add("/plan draft"),
                 add("/review"),add("/init"),add("/continue #1"),add("already done",status="done")]
        plan=add("/plan build",status="done")
        c.execute("update turns set answer='APPROVED_PLAN' where id=?",(plan,))
        source=add(f"/implement #{plan} original",[
            dict(tool="run_terminal",status="error",effect=True,output="RAW_LOG",command="PRIVATE_COMMAND"),
            dict(tool="edit_files",status="done",changes=[dict(action="新增",path=".env",diff="RAW_DIFF")]),
            dict(tool="update_plan",status="done",plan=[dict(text="password=HIDDEN_SECRET",status="pending")])
        ],"error")
        child=add(f"/continue #{source} extra",[dict(tool="task_continuation",status="done",source_turn=source)])
        def read(target,location=server.topic(c,tid)["root"]):
            return agent.continuation_material(c,tid,child+1,location,"/continue #"+str(target))
        for target in invalid+[0,-2,child+1,"9999999999999999999"]:
            try:
                read(target)
            except server.Notice:
                continue
            raise AssertionError(target)
        try:
            read(child,str(root/"different"))
        except server.Notice:
            pass
        else:
            raise AssertionError("wrong project")
        turn,material=read(child)
        assert turn==child and [a["turn"] for a in material["attempts"]]==[source,child]
        assert material["attempts"][0]["operations"]["unconfirmed"]=={"run_terminal":1}
        assert material["implementation"]["plan"]=="APPROVED_PLAN"
        assert not any(token in str(material) for token in ("RAW_LOG","PRIVATE_COMMAND","RAW_DIFF",".env","HIDDEN_SECRET"))


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    root=tmp/"repo"
    root.mkdir()
    boundaries(server,root,server.dispatch("new",dict(root=str(root))))
    tid=server.dispatch("new",dict(root=str(root)))
    calls=[]
    def write(path,content):
        return tools_message("edit_files",operations=[dict(op="write",path=path,text=content)])
    def model(cfg,messages,tools):
        prompt=next(item["content"] for item in reversed(messages) if item["role"]=="user")
        calls.append((prompt,messages,tools))
        if len(calls)==1:
            return tools_message("update_plan",steps=[dict(text="写入首份文件",status="in_progress"),
                                                       dict(text="检查剩余内容",status="pending")])
        if len(calls)==2: return write("first.txt","FIRST_CONTENT")
        if len(calls)==3: return write("next.txt","REPLACED")
        if len(calls)==4: return tools_message("read_file",path="first.txt")
        if len(calls)==5: return write("next.txt","AFTER_RESUME")
        return dict(role="assistant",content="任务已经完成")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def approve():
            js("document.querySelector('.approval-card .approval-actions button').click()")
        def pending(path):
            wait(lambda:js("document.querySelector('.approval-card')?.textContent.includes("+json.dumps(path)+")"))
        js("$('question').value='分两步写入文件';$('composer').requestSubmit()")
        pending("first.txt")
        approve()
        pending("next.txt")
        js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='停止本轮').click()")
        wait(lambda:js("state.turns.at(-1).status==='stopped' && !!document.querySelector('.resume-task')"))
        source=js("state.turns.at(-1).id")
        first=root/"first.txt"
        stamp=first.stat().st_mtime_ns
        assert first.read_text()=="FIRST_CONTENT" and not (root/"next.txt").exists()
        with server.db() as c:
            for status,note in (("included","已经确认的补充"),("unused","UNUSED_NOTE")):
                c.execute("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,?,?,?)",
                          (tid,source,status,note,status))
        js("$('question').value='保留这条草稿';document.querySelector('.resume-task').click()")
        assert js("$('question').value==='保留这条草稿'")
        js("$('question').value='';document.querySelector('.resume-task').click()")
        assert js("$('question').value")==f"/continue #{source} "
        assert len(calls)==3 and js("state.turns.length===1")
        js("$('question').value+='按最新要求完成';$('composer').requestSubmit()")
        pending("next.txt")
        assert not (root/"next.txt").exists()
        prompt,messages,tools=calls[3]
        assert all(key in prompt for key in ("分两步写入文件","检查剩余内容","first.txt","按最新要求完成","已经确认的补充"))
        assert not any(key in prompt for key in ("FIRST_CONTENT","REPLACED","UNUSED_NOTE"))
        assert "先核对当前状态" in messages[0]["content"]
        assert "edit_files" in {schema["function"]["name"] for schema in tools}
        assert "FIRST_CONTENT" in calls[4][1][-1]["content"]
        approve()
        wait(lambda:js("state.turns.at(-1).answer==='任务已经完成'"))
        assert first.stat().st_mtime_ns==stamp and (root/"next.txt").read_text()=="AFTER_RESUME"
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('#chat')?.textContent.includes('查看中断位置')"))
        js("[...$('chat').querySelectorAll('button')].find(b=>b.textContent==='查看中断位置').click()")
        assert js("document.activeElement.id")=="question-"+str(source)
        destination=tmp/"other"
        destination.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(destination)))
        js("refresh(active)")
        assert not js("!!document.querySelector('.resume-task')")
        js(f"$('question').value='/continue #{source}';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.length===3 && state.turns.at(-1).status==='error'"))
        assert len(calls)==6 and not list(destination.iterdir())
    print("PASS interrupted task, confirmed notes and plan, explicit continuation, fresh approval, trace and scope isolation")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

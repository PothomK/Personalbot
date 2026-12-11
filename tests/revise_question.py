import argparse
import base64
import json
import os
from pathlib import Path
import tempfile
import uuid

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
        def add(question,answer):
            return c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                             (parent,question,answer)).lastrowid
        first=add("第一条要求","保留原格式")
        command=add("!只在本机执行","私有命令输出")
        plan=add("/plan 确定风格","方案已完成")
        c.execute("update turns set events=? where id=?",
                  (json.dumps([dict(tool="request_user_input",status="done",question="哪种颜色？",response="浅绿")]),plan))
        target=add("原先的提问","原回答")
        later=add("后面的要求","后来的回答")
        c.executemany("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,?,?,?)",
                      [(parent,target,"one","包含目录","included"),(parent,target,"two","未采用的要求","unused")])
        def attach(turn,*names):
            server.attachments.save(c,parent,turn,[
                dict(name=name,data=base64.b64encode(name.encode()).decode()) for name in names],{})
            return [f["id"] for f in server.attachments.metadata(c,parent,turn)]
        selected,omitted,draft=attach(target,"保留.txt","排除.txt","生成.txt")
        c.execute("update attachments set draft=1 where id=?",(draft,))
        foreign,=attach(later,"其他轮次.txt")
        count=c.execute("select count(*) from topics").fetchone()[0]
    requests=[]
    def model(cfg,messages,tools):
        requests.append(json.dumps(messages,ensure_ascii=False))
        return dict(role="assistant",content="改写成功")
    def rejected(args):
        try:
            server.dispatch("revise_turn",args)
        except server.Notice:
            return
        raise AssertionError("accepted invalid branch")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        stamp=js("state.connection.stamp")
        args=dict(topic=parent,turn=target,epoch=1,model_stamp=stamp,text="新要求")
        for changes in (dict(epoch=0),dict(turn=command),dict(text="/plan"),dict(text="!run"),
                        dict(text="/review"),dict(model_stamp="old"),dict(attachments=[selected,foreign]),
                        dict(attachments=[draft]),dict(attachments=[selected,selected])):
            rejected(dict(args,**changes,submission_id=str(uuid.uuid4())))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=740,deviceScaleFactor=1,mobile=True)
        js("""window.editTurn=id=>$('question-'+id).closest('.question-entry').querySelector('.revise-question');
              window.reviseText=text=>{$('revisionText').value=text;$('revisionText').dispatchEvent(new Event('input'))};
              $('question').value='保留草稿';$('question').dispatchEvent(new Event('input'))""")
        assert not js(f"!!editTurn({command})")
        js(f"editTurn({target}).click()")
        assert js("$('revisionText').value")== "原先的提问\n\n用户补充：包含目录"
        assert js("$('revisionFiles').querySelectorAll('input:checked').length===2")
        assert js("$('revisionEditor').scrollWidth<=$('revisionEditor').clientWidth && $('revisionEditor').offsetWidth<=innerWidth")
        for value in ("'!run'","'/plan'","'字'.repeat(5334)","''"):
            js(f"reviseText({value})")
            assert js("$('sendRevision').disabled")
        js("$('cancelRevision').click()")
        assert js("!$('revisionEditor').open && $('question').value==='保留草稿'")
        with server.db() as c:
            assert c.execute("select count(*) from topics").fetchone()[0]==count
            assert not c.execute("select 1 from local_submissions").fetchone()
        assert not requests
        js("""window.originalFetch=window.fetch;
              window.fetch=async (url,...args)=>{
                const response=await originalFetch(url,...args);
                if(url.endsWith('/revise_turn')){
                  window.payload=JSON.parse(args[0].body);
                  throw new TypeError('lost reply');
                }
                return response;
              }""")
        js(f"editTurn({target}).click();reviseText($('revisionText').value.replace('原先的提问','改后的提问'))")
        js("$('revisionFiles').querySelectorAll('input')[1].click();$('sendRevision').click()")
        wait(lambda:js("state.quote?.revised && state.turns.at(-1).answer==='改写成功'"))
        child=js("active")
        payload=js("payload")
        assert payload["attachments"]==[selected]
        assert js("state.turns.length===3 && state.quote.turn===state.turns.at(-1).id")
        assert js("state.topics.find(t=>t.id===active).access==='read' && !$('question').value")
        assert js("document.querySelector('.quote-origin').textContent.startsWith('改写自')")
        assert server.dispatch("revise_turn",payload)==child
        rejected(dict(payload,text="内容冲突"))
        assert len(requests)==1
        assert all(value in requests[0] for value in ("第一条要求","保留原格式","浅绿","改后的提问","包含目录","保留.txt"))
        assert not any(value in requests[0] for value in ("私有命令输出","原先的提问","原回答","未采用的要求",
                                                          "排除.txt","生成.txt","后面的要求","后来的回答","保留草稿"))
        with server.db() as c:
            copied=js("state.turns.at(-1).attachments[0].id")
            assert copied!=selected
            assert server.attachments.download(c,child,copied)==server.attachments.download(c,parent,selected)
        js("window.fetch=originalFetch;document.querySelector('.quote-origin').click()")
        wait(lambda:js(f"active==={parent} && document.activeElement.id==='question-{target}'"))
        assert js("$('question').value==='保留草稿' && !!document.querySelector('.related-topics')")
        js("""window.fetch=async (url,...args)=>{
                const response=await originalFetch(url,...args);
                if(url.endsWith('/revise_turn') || url.endsWith('/revision_received')) throw new TypeError('offline');
                return response;
              }""")
        js(f"editTurn({first}).click();reviseText('从头开始');$('sendRevision').click()")
        wait(lambda:js("$('revisionHint').textContent.includes('无法确认') && !$('sendRevision').disabled"))
        tab.call("Page.reload")
        wait(lambda:js(f"typeof editTurn==='undefined' && !!document.getElementById('question-{first}')"))
        js(f"$('question-{first}').closest('.question-entry').querySelector('.revise-question').click()")
        assert js("$('revisionText').value==='从头开始' && $('revisionHint').textContent.includes('待确认')")
        js("$('sendRevision').click()")
        wait(lambda:js("state.quote?.revised && state.turns.at(-1).answer==='改写成功'"))
        assert js("state.turns.length===1 && state.turns[0].question==='从头开始'")
        assert len(requests)==2 and "第一条要求" not in requests[1]
        assert not list(root.iterdir())
    print("PASS edited branches, selected attachments, earlier context, receipts, first turn and mobile dialog")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

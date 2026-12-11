import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    root=tmp/"project"
    root.mkdir()
    current=server.dispatch("new",dict(root=str(root)))
    with server.db() as c:
        project=c.execute("select root from topics where id=?",(current,)).fetchone()[0]
        ids=[c.execute("insert into topics(title,root,archived,touched,pinned) values(?,?,?,?,?)",
                       (f"条目 {i:03}",project if i<125 else None,int(i==126),i,int(i<=120))).lastrowid
             for i in range(127)]
        c.executemany("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                      [(current,str(i),"第一行\n\n第二行") for i in range(25)])
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js=tab.js

        def key(name,modifiers=0):
            code="Key"+name.upper() if len(name)==1 else name
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=code,modifiers=modifiers,
                         windowsVirtualKeyCode={"Enter":13,"Escape":27}.get(name,0))

        def choose(mode,scope="all"):
            js(f"$('topicScope').value='{scope}';$('topicFilter').value='{mode}';$('topicFilter').onchange()")
            assert js("document.activeElement===$('topicQuery')")
            return results()

        def results():
            return js("[...$('topicMatches').querySelectorAll('[data-result-topic]')].map(b=>+b.dataset.resultTopic)")

        assert js("active")==current
        js(f"""storeDraft({ids[122]},'未确认的草稿 <img>');storeDraft({ids[126]},'归档的草稿');
            sessionStorage.setItem('personalbot-draft-copies:'+{ids[125]},
            JSON.stringify([{{name:'file-only.md',size:3,missing:true}}]))""")
        old=js("performance.timeOrigin")
        tab.call("Page.reload")
        wait(lambda:js(f"performance.timeOrigin!=={old} && typeof active==='number' && active==={current}"))
        wait(lambda:js("!state.topics.find(t=>t.id===active).unread_turn"))
        js("$('chat').scrollTop=0")
        assert not js("nearLatest($('chat'))")
        key("k",2)
        assert js("$('topicFinder').open && !$('topicMatches').textContent.includes('未确认')")
        assert choose("pinned")==ids[120:60:-1]
        js("$('topicMatches').querySelector('.more-matches').click()")
        assert len(results())==120
        selected=js("+document.activeElement.dataset.resultTopic")
        assert selected==ids[60]
        scroll=js("$('topicMatches').scrollTop")
        assert scroll>0
        with server.db() as c:
            c.execute("update topics set title='新标题' where id=?",(selected,))
            c.commit()
            js("refresh(active)")
            assert len(results())==120 and js("+document.activeElement.dataset.resultTopic")==selected
            assert js("document.activeElement.textContent.includes('新标题') && $('topicMatches').scrollTop") == scroll
            c.execute("update topics set pinned=0 where id=?",(selected,))
            c.commit()
            js("refresh(active)")
            assert js("document.activeElement===$('topicQuery')")
            assert choose("active")==[]
            prompt=dict(tool="request_user_input",status="input",question="选择范围",options=["全部","当前"],
                        prompt_id="fixture",detail="等待选择")
            c.executemany("insert into turns(topic,question,status,events) values(?,'等待','running',?)",
                          [(ids[120],'[]'),(ids[121],'[{"status":"approval"}]'),(ids[125],json.dumps([prompt]))])
            c.executemany("insert into turns(topic,question,answer,status) values(?,'新问题','新回复','done')",
                          [(current,),(ids[126],)])
            c.commit()
            js("refresh(active)")
            assert results()==[ids[125],ids[121],ids[120]]
            assert choose("pending")==[ids[125],ids[121]]
            assert choose("pending","workspace")==[ids[121]]
            assert choose("archived")==[ids[126]]
            assert choose("unread")==[current]
            key("Enter")
            wait(lambda:js("!$('topicFinder').open && nearLatest($('chat')) && !state.topics.find(t=>t.id===active).unread_turn"))
        key("P",10)
        tab.call("Input.insertText",text="查找对话草稿")
        key("Enter")
        wait(lambda:js("$('topicFinder').open && !$('topicFilter').hidden && $('topicFilter').value==='draft'"))
        assert results()==[ids[125],ids[122],ids[126]]
        assert js("!$('topicMatches').querySelector('img')")
        assert choose("draft","workspace")==[ids[122]]
        tab.call("Input.insertText",text="未确认 project")
        assert results()==[ids[122]]
        js("$('searchMessages').click();$('searchMessages').click()")
        assert results()==[ids[122]]
        key("Enter")
        wait(lambda:js(f"active==={ids[122]} && document.activeElement===$('question')"))
        assert js("$('question').value")=="未确认的草稿 <img>"
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=700,deviceScaleFactor=1,mobile=True)
        key("k",2)
        tab.call("Input.insertText",text="file-only")
        assert results()==[]
        assert choose("draft")==[ids[125]]
        assert js("['topicFinder','topicMatches','searchFilters'].every(id=>$(id).scrollWidth<=$(id).clientWidth)")
        key("Enter")
        wait(lambda:js(f"active==={ids[125]} && !pendingSelection"))
        assert js("$('pendingFiles').textContent.includes('file-only.md')"),js("$('pendingFiles').textContent")
        key("k",2)
        assert choose("pending","workspace")==[ids[125]]
        key("Enter")
        wait(lambda:js("document.activeElement.matches('.plan-question h3')"))


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),cli.parse_args().package)

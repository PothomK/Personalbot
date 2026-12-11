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
    tid=server.dispatch("state",{})["active"]
    with server.db() as c:
        def add(question,answer,events=None):
            return c.execute("insert into turns(topic,question,answer,status,events) values(?,?,?,'done',?)",
                             (tid,question,answer,json.dumps(events or []))).lastrowid
        old=add("较早的问题","最早的 **index** 后面还有一个 `INDEX`。")
        for i in range(160):
            add("普通提问 "+str(i),"普通答复")
        event=dict(tool="request_user_input",status="done",prompt_id="fixture",question="用 INDEX 吗？",response="用 index")
        answer="先看 in**dex**。\n\n```js\nconst value = '"+"a"*450+"INDEX';\n```\n\n末尾的 index"
        turn=add("/plan Index\n"+"普通行\n"*30+"İnDEX",answer,[event])
        note=c.execute("insert into turn_inputs(topic,turn,wait,text,status) values(?,?,'fixture','补充 ındex','included')",
                       (tid,turn)).lastrowid
        def file(target,name,draft):
            return c.execute("""insert into attachments(turn,name,kind,mime,data,body,draft)
                values(?,?,'text','text/plain',?,'正文只在预览时读取',?)""",(target,name,b"data",draft)).lastrowid
        original=file(turn,"示例 Sheet.md",0)
        generated=file(turn,"SHEET 最终版.md",2)
        older=file(old,"存档 Sheet.md",1)
    assert not server.dispatch("search_messages",dict(topic=tid,query="正文只在预览时读取"))["matches"]

    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,number,modifiers=0):
            for action in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=action,key=name,code="KeyF" if name=="F" else name,
                         text="\r" if name=="Enter" and action=="keyDown" else "",
                         windowsVirtualKeyCode=number,modifiers=modifiers)
        def step(back=False):
            key("F3",114,8 if back else 0)
        def check(element,text,position):
            wait(lambda:js("document.activeElement.id")==element and position in js("$('matchPosition').textContent"))
            selected=js("""(()=>{
                const [range]=CSS.highlights.get('message-match'), area=$('chat').getBoundingClientRect();
                const rect=range.getBoundingClientRect();
                return [range.toString(),rect.top>=area.top-1 && rect.bottom<=area.bottom+1,
                    rect.left>=area.left-1 && rect.right<=area.right+1];
            })()""")
            assert selected==[text,True,True],(position,selected)
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=650,deviceScaleFactor=1,mobile=True)
        key("F",70,10)
        js("$('topicQuery').value='index';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('topicMatches').querySelectorAll('mark').length===2"))
        js("$('topicMatches').firstElementChild.click()")
        check(f"question-{turn}","Index","本轮 1/8")
        assert js("$('previousMatch').disabled && !$('nextMatch').disabled && document.documentElement.scrollWidth<=innerWidth")
        step()
        check(f"question-{turn}","İnDEX","本轮 2/8")
        step()
        check(f"input-{note}","ındex","本轮 3/8")
        step()
        check("clarification-fixture","INDEX","本轮 4/8")
        step()
        check("clarification-fixture","index","本轮 5/8")
        step()
        check(f"answer-{turn}","index","本轮 6/8")
        step()
        check(f"answer-{turn}","INDEX","本轮 7/8")
        assert js("document.querySelector('.md-code-block pre').scrollLeft>0")
        step()
        check(f"answer-{turn}","index","本轮 8/8")
        step()
        check(f"answer-{old}","index","本轮 1/2")
        assert js("!!historical && !$('nextMatch').disabled")
        js("$('nextMatch').click()")
        check(f"answer-{old}","INDEX","本轮 2/2")
        assert js("$('nextMatch').disabled")
        step(True)
        check(f"answer-{old}","index","本轮 1/2")
        step(True)
        check(f"answer-{turn}","index","本轮 8/8")
        assert js("!$('latestMessage').getClientRects().length")
        key("Escape",27)
        assert js("!CSS.highlights.has('message-match') && !historical")
        def find(field,query,count):
            key("F",70,10)
            wait(lambda:js("$('topicFinder').open"))
            js(f"""$('topicQuery').value='{query}';$('searchField').value='{field}';
                $('searchField').dispatchEvent(new Event('change'))""")
            wait(lambda:js(f"$('topicMatches').querySelectorAll('mark').length==={count}"))
            assert js("$('topicFinder').scrollWidth<=$('topicFinder').clientWidth")
            key("Enter",13)
        for field,element,text,position,count in (
            ("answer",f"answer-{turn}","index","本轮 1/3",2),
            ("question",f"question-{turn}","Index","本轮 1/2",1),
            ("input",f"input-{note}","ındex","1 / 1",1),
            ("clarification","clarification-fixture","INDEX","本轮 1/2",1),
        ):
            find(field,"index",count)
            check(element,text,position)
            key("Escape",27)
        find("attachment","sheet",2)
        check(f"attachment-{original}","Sheet","本轮 1/2")
        step()
        check(f"attachment-{generated}","SHEET","本轮 2/2")
        key("Enter",13)
        wait(lambda:js("$('attachmentPreview').open && $('attachmentText').textContent.includes('正文只在预览时读取')"))
        js("$('attachmentPreview').close()")
        step()
        check(f"attachment-{older}","Sheet","2 / 2")
        js("$('showMatches').click()")
        assert js("$('searchField').value==='attachment' && $('topicMatches').textContent.includes('附件')")
        js("$('topicFinder').close();$('closeMatches').click()")
        find("all","Sheet",2)
        check(f"attachment-{original}","Sheet","本轮 1/2")
    print("PASS multiple hits per turn, input and plan choices, syntax spans, long code scroll and paged reversal")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

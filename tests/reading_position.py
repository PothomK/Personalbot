import argparse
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
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    first=server.dispatch("state",{})["active"]
    second=server.dispatch("new",{})
    with server.db() as c:
        for i in range(180):
            c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                      (first,f"问题 {i}",f"答复 {i}\n\n"+"这是一条较长的回复。"*42))
        ids=[row[0] for row in c.execute("select id from turns where topic=? order by id",(first,))]
        c.execute("update turns set question=? where id=?",("\n".join(f"长问题 {i}" for i in range(45)),ids[145]))
    server.dispatch("select",dict(topic=first))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def position(turn):
            return js(f"$('question-{turn}')?.closest('.question-entry').getBoundingClientRect().top-$('chat').getBoundingClientRect().top")
        def read(turn):
            js(f"$('question-{turn}').closest('.question-entry').scrollIntoView({{block:'start'}});$('chat').scrollTop+=31")
            value=position(turn)
            assert abs(value+31)<=2,value
            return value
        def restored(turn,offset):
            wait(lambda:js(f"!!document.getElementById('question-{turn}') && !pendingSelection"))
            value=position(turn)
            assert abs(value-offset)<=2,(value,offset)
        def reload():
            tab.call("Page.reload")
            wait(lambda:js("document.querySelector('.topic-row [aria-current]')!==null && !pendingSelection"))
        js(f"$('question-{ids[145]}').closest('details').open=true")
        offset=read(ids[145])
        reload()
        restored(ids[145],offset)
        assert js(f"$('question-{ids[145]}').closest('details').open")
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        js("$('showQuestionIndex').click()")
        wait(lambda:js("$('questionList').children.length===40 && $('questionList').firstChild.textContent.endsWith('问题 179')"))
        js("$('moreQuestions').click()")
        wait(lambda:js("$('questionList').children.length===80 && document.activeElement.textContent.endsWith('问题 139')"))
        js("$('questionOrder').value='oldest';$('questionOrder').dispatchEvent(new Event('change'))")
        wait(lambda:js("$('questionList').children.length===40 && $('questionList').firstChild.textContent.endsWith('问题 0')"))
        assert js("document.documentElement.scrollWidth<=innerWidth && !$('questionList').textContent.includes('答复')")
        js("$('questionList').children[6].focus()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="ArrowDown",code="ArrowDown",windowsVirtualKeyCode=40)
        js("document.activeElement.click()")
        wait(lambda:js(f"historical && document.activeElement.id==='question-{ids[7]}' && !$('questionIndex').open"))
        def key(code,name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name if name=="F3" else "KeyF",
                         modifiers=modifiers,windowsVirtualKeyCode=code)
        key(70,"F",10)
        assert js("$('topicFinder').open && $('searchScope').value==='topic'")
        js("$('topicQuery').value='答复 ';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('topicMatches').querySelectorAll('mark').length===40"))
        js("$('topicMatches').children[39].click()")
        wait(lambda:js(f"document.activeElement.id==='answer-{ids[140]}' && $('matchPosition').textContent.startsWith('40 / 40+')"))
        key(114,"F3")
        wait(lambda:js(f"document.activeElement.id==='answer-{ids[139]}' && $('matchPosition').textContent.startsWith('41 / 80+')"))
        key(114,"F3",8)
        wait(lambda:js(f"document.activeElement.id==='answer-{ids[140]}' && $('matchPosition').textContent.startsWith('40 / 80+')"))
        assert js("document.documentElement.scrollWidth<=innerWidth && CSS.highlights.has('message-match')")
        js("$('closeMatches').click()")
        assert js("$('matchNav').hidden && !CSS.highlights.has('message-match') && document.activeElement===$('chat')")
        js(f"loadEarlier({ids[7]})")
        wait(lambda:js(f"!!$('question-{ids[7]}')"))
        offset=read(ids[7])
        reload()
        restored(ids[7],offset)
        assert js("historical.turns.length<=50 && state.turns.length===50")
        js(f"select({second})")
        js("history.back()")
        restored(ids[7],offset)
        js("$('findTopic').click();$('searchMessages').click();$('topicQuery').value='答复 174';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('topicMatches').querySelector('small')?.textContent.includes('答复 174')"))
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js(f"document.activeElement.id==='answer-{ids[174]}' && !historical"))
        js(f"loadEarlier({ids[7]})")
        js("$('returnToLive').click()")
        reload()
        assert js("!historical && nearLatest($('chat'))")
        js(f"loadEarlier({ids[7]})")
        read(ids[7])
        with server.db() as c:
            c.execute("delete from turns where id=?",(ids[7],))
        reload()
        assert js("!historical && nearLatest($('chat'))")
    print("PASS recent and historical reading position, back, bounded history and deleted anchor")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

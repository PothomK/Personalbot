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
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    roots=[tmp/f"team-{i}"/"project" for i in range(2)]
    for root in roots:
        root.mkdir(parents=True)
    with server.db() as c:
        c.execute("update topics set touched=0")
        ids=[c.execute("insert into topics(title,root,archived,touched,pinned) values(?,?,?,?,?)",
                       (f"今天的对话 {i:03}",str(roots[i%3]) if i%3<2 else None,int(i==71),i+1,int(i==1))).lastrowid
             for i in range(72)]
    server.dispatch("select",dict(topic=ids[70]))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)

        def switch(mode):
            js(f"$('topicView').value='{mode}';$('topicView').dispatchEvent(new Event('change'))")

        def step(offset,expected):
            for kind in ("keyDown","keyUp"):
                arrow="ArrowDown" if offset>0 else "ArrowUp"
                tab.call("Input.dispatchKeyEvent",type=kind,key=arrow,code=arrow,modifiers=1,
                         windowsVirtualKeyCode=40 if offset>0 else 38)
            wait(lambda:js(f"active==={expected} && !pendingSelection"))
            assert js("document.querySelectorAll('#topicNavigation [aria-current=page]').length===1")

        def order():
            return js("[...document.querySelectorAll('#projects .topic-row')].map(row=>+row.dataset.topic)")

        assert order()[:3]==[ids[1],ids[70],ids[67]]
        js("$('question').focus();$('question').value='跨组保留草稿';$('question').dispatchEvent(new Event('input'))")
        step(1,ids[67])
        step(-1,ids[70])
        assert js("$('question').value")=="跨组保留草稿"
        js("document.querySelectorAll('.group-toggle')[1].click()")
        with server.db() as c:
            c.execute("insert into turns(topic,question,status) values(?,'进行中的任务','running')",(ids[69],))
        js("refresh(active);")
        js("document.querySelectorAll('.group-toggle')[1].click()")
        assert js("+document.querySelector('#projects [data-activity=running]').dataset.topic")==ids[69]
        switch("recent")
        expected=[ids[1],*ids[70:1:-1],ids[0]]
        assert order()==expected[:30]
        assert js("$('independentSection').hidden && !$('topics').children.length")
        assert js("[...document.querySelectorAll('.recent-topic small')].slice(1,4).map(e=>e.textContent)")==[
            str(roots[1]),str(roots[0]),"独立对话"]
        step(1,ids[69])
        assert js("!$('question').value && document.activeElement===$('question')")
        step(-1,ids[70])
        assert js("$('question').value")=="跨组保留草稿"
        js(f"select({expected[29]})")
        step(1,expected[30])
        assert order()==expected[:31]
        js("document.querySelector('#projects .more-topics').click()")
        assert order()==expected[:60]
        js("$('findTopic').click()")
        step(-1,expected[30])
        js("$('topicFinder').close()")
        old=js("performance.timeOrigin")
        tab.call("Page.reload")
        wait(lambda:js(f"performance.timeOrigin!=={old} && !!document.querySelector('.recent-topic[aria-current]')"))
        assert js("active")==expected[30]
        assert order()==expected[:31]
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        js("$('openTopicNav').click()")
        assert js("$('topicNavigation').scrollWidth<=$('topicNavigation').clientWidth")
        js("document.querySelectorAll('.recent-topic')[1].click()")
        wait(lambda:js(f"active==={ids[70]} && !$('openTopicNav').matches('[aria-expanded=true]')"))
        assert js("$('question').value")=="跨组保留草稿"
        js("$('openTopicNav').click()")
        switch("grouped")
        assert not js("!!document.querySelector('.recent-topic')")
        assert js("document.querySelectorAll('.group-toggle').length===2 && !$('independentSection').hidden")
        js("$('archiveSection').open=true")
        wait(lambda:js(f"+$('archives').firstElementChild?.dataset.topic==={ids[71]}"))
        with server.db() as c:
            c.executemany("insert into turns(topic,question,answer,status) values(?,'问题','新回复','done')",
                          [(ids[71],),(ids[4],)])
        js("refresh(active)")
        assert js("$('unreadTopics').textContent")=="1 未读"
        js("$('conversationList').scrollTop=$('conversationList').scrollHeight")
        assert js("""$('conversationList').scrollTop>0 && $('findTopic').getBoundingClientRect().top>0 &&
                     $('openSettingsMenu').getBoundingClientRect().bottom<=innerHeight""")
        js("$('unreadTopics').click()")
        assert js("$('topicFinder').open && $('topicFilter').value==='unread'")
        assert js("$('topicMatches').childElementCount")==1
        js("$('topicMatches').firstElementChild.click()")
        wait(lambda:js(f"active==={ids[4]} && $('unreadTopics').hidden && !document.body.classList.contains('topic-navigation-open')"))
        js("$('openTopicNav').click()")
        assert js("""(()=>{
            const row=$('conversationList').querySelector('[aria-current=page]').getBoundingClientRect();
            const list=$('conversationList').getBoundingClientRect();
            return row.top>=list.top && row.bottom<=list.bottom;
        })()""")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),cli.parse_args().package)

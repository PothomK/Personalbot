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
    repo=tmp/"project"
    other=tmp/"other"
    repo.mkdir()
    other.mkdir()
    first,second,outside=[server.dispatch("new",dict(root=str(p))) for p in (repo,repo,other)]
    results=[]
    with server.db() as c:
        for tid,name in [(first,"查找示例"),(second,"校对"),(outside,"查找示例")]:
            c.execute("update topics set title=? where id=?",(name,tid))
        def insert(tid,answer):
            return c.execute("insert into turns(topic,question,answer,status) values(?,'核对',?,'done')",(tid,answer)).lastrowid
        for i in range(85):
            tid=first if i%2==0 else second
            marker="INDEX 核对 index" if i==45 else "Index"
            results.insert(0,(tid,insert(tid,f"第 {i} 次 {marker} · 💫 BetaX beta Beta beta_ Beta")))
        archived=insert(outside,"项目外 INDEX")
        c.execute("update topics set archived=1 where id=?",(outside,))
    server.dispatch("select",dict(topic=first))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,number,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyF" if name=="F" else name,
                         windowsVirtualKeyCode=number,modifiers=modifiers)
        def search(scope):
            key("F",70,10)
            wait(lambda:js("$('topicFinder').open && $('searchMessages').checked"))
            js(f"$('searchScope').value='{scope}';$('topicQuery').value='index';$('topicQuery').dispatchEvent(new Event('input'))")
            wait(lambda:js("$('topicMatches').querySelectorAll('[data-hit]').length===40"))
        def at(item,label):
            tid,turn=item
            wait(lambda:js(f"active==={tid} && document.activeElement.id==='answer-{turn}' && !$('showMatches').disabled"))
            assert label in js("$('matchPosition').textContent"),js("$('matchPosition').textContent")
            assert js("CSS.highlights.get('message-match').values().next().value.toString().toLowerCase()==='index'")
        def back(turn,count):
            js("$('showMatches').click()")
            wait(lambda:js("$('topicFinder').open && document.activeElement.getAttribute('aria-current')==='true'"))
            assert js("document.activeElement.dataset.hit")==str(turn)
            assert js("$('topicMatches').querySelectorAll('[data-hit]').length")==count
            assert js("$('topicQuery').value==='index' && $('searchMessages').checked")
            assert js("""(()=>{const row=document.activeElement.getBoundingClientRect(),pane=$('topicMatches').getBoundingClientRect();
                    return row.top>=pane.top-1 && row.bottom<=pane.bottom+1})()""")
        js("$('question').value='第一份草稿';$('question').dispatchEvent(new Event('input'))")
        search("workspace")
        js("$('topicMatches').children[39].click()")
        at(results[39],"本轮 1/2")
        js("$('question').value='第二份草稿';$('question').dispatchEvent(new Event('input'))")
        key("F3",114)
        at(results[39],"本轮 2/2")
        key("F3",114)
        at(results[40],"41 / 80+")
        assert js("$('question').value==='第一份草稿'")
        key("F3",114,8)
        at(results[39],"本轮 2/2")
        assert js("$('question').value==='第二份草稿'")
        back(results[39][1],80)
        assert js("$('searchScope').value==='workspace'")
        js("document.activeElement.click()")
        at(results[39],"本轮 2/2")
        back(results[39][1],80)
        js("$('topicMatches').querySelector('.more-matches').click()")
        wait(lambda:js("$('topicMatches').children.length===85"))
        js("$('topicMatches').lastElementChild.click()")
        at(results[-1],"85 / 85")
        assert js("$('nextMatch').disabled")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=690,deviceScaleFactor=1,mobile=True)
        back(results[-1][1],85)
        assert js("$('topicFinder').scrollWidth<=$('topicFinder').clientWidth")
        js("$('topicFinder').close()")
        server.dispatch("move",dict(topic=second,root=str(other)))
        for endpoint in ("select","search_messages"):
            try:
                server.dispatch(endpoint,dict(topic=second,search_root=str(repo),scope="workspace",query="index"))
            except server.Notice:
                pass
            else:
                raise AssertionError("a stale workspace search reached a moved topic")
        js("refresh(active)")
        wait(lambda:js("$('matchPosition').textContent.startsWith('43 / 43')"))
        assert js("document.documentElement.scrollWidth<=innerWidth")
        back(results[-1][1],43)
        assert js("!$('topicMatches').textContent.includes('校对')")
        js("$('topicFinder').close();$('closeMatches').click()")
        search("all")
        assert js("$('topicMatches').firstElementChild.textContent.includes('已归档') && $('topicMatches').firstElementChild.textContent.includes('other')")
        js("$('topicMatches').firstElementChild.click()")
        at((outside,archived),"全部对话")
        key("F3",114)
        at(results[0],"2 / 40+")
        back(results[0][1],40)
        server.dispatch("delete_topic",dict(topic=outside))
        js("refresh(active)")
        wait(lambda:js("!$('topicMatches').textContent.includes('已归档') && $('topicMatches').querySelectorAll('[data-hit]').length===39"))
        assert js("document.activeElement.dataset.hit")==str(results[0][1])
        js("$('topicFinder').close()")
        assert js("$('matchPosition').textContent.startsWith('1 / 39+')")
        js(f"select({second})")
        assert js("$('matchNav').hidden && !CSS.highlights.has('message-match')")
        key("F",70,10)
        wait(lambda:js("$('topicFinder').open && !$('messageOptions').hidden"))
        js("""$('searchScope').value='all';$('topicQuery').value='Beta';
            $('messageCase').click();$('messageWord').click()""")
        wait(lambda:js("$('topicMatches').querySelectorAll('[data-hit]').length===40"))
        assert js("""$('topicMatches').querySelector('mark').previousSibling.textContent.endsWith('💫 BetaX beta ') &&
            $('topicFinder').scrollWidth<=$('topicFinder').clientWidth""")
        js("$('topicMatches').children[39].click()")
        wait(lambda:js("$('matchPosition').textContent.includes('本轮 1/2') && !$('nextMatch').disabled"))
        key("F3",114)
        wait(lambda:js("$('matchPosition').textContent.includes('本轮 2/2')"))
        key("F3",114)
        wait(lambda:js("$('matchPosition').textContent.includes('41 / 80+ · 本轮 1/2')"))
        assert js("CSS.highlights.get('message-match').values().next().value.toString()==='Beta'")
        js("$('showMatches').click()")
        wait(lambda:js("document.activeElement.getAttribute('aria-current')==='true'"))
        assert js("findOptions('message').whole_word && findOptions('message').case_sensitive")
        js("$('messageCase').click()")
        wait(lambda:js("$('topicMatches').querySelector('mark')?.textContent==='beta'"))
        js("$('topicMatches').firstElementChild.click()")
        wait(lambda:js("$('matchPosition').textContent.includes('本轮 1/3')"))
        assert js("CSS.highlights.get('message-match').values().next().value.toString()==='beta'")
    print("PASS all and workspace search, archived hits, 85 rows, F3, resumed list, drafts, moved topics and mobile")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

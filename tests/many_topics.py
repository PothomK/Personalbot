import argparse
import os
from pathlib import Path
import statistics
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def check_refresh(tab,server,chosen):
    js=tab.js
    size=js("""(async()=>{
        const args={topic:active,read_marks:true,recent:true};
        const full=await api('state',args);
        const delta=await api('state',{...args,known_catalog:full.catalog_stamp});
        const bytes=x=>new TextEncoder().encode(JSON.stringify(x)).length;
        return [bytes(full),bytes(delta),full.topics.length,'topics' in delta];
    })()""")
    assert size[2:]==[1801,False] and size[1]<size[0]//10,size
    print(f"State response (UTF-8): {size[0]} bytes full, {size[1]} bytes with matching catalog")
    with server.db() as c:
        c.execute("begin immediate")
        c.execute("update topics set title='另一个窗口更名' where id=?",(chosen,))
        assert js("api('state',{topic:active,known_catalog:state.catalog_stamp,read_marks:true}).then(s=>!s.topics)")
        c.commit()
        js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).title")== "另一个窗口更名"
        turn=c.execute("insert into turns(topic,question,status) values(?,'测试活动状态','running')",(chosen,)).lastrowid
        c.commit()
        js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).activity")=="running"
        stamp=js("state.catalog_stamp")
        c.execute("update turns set events=? where id=?",('[{"status":"running","detail":"line 42"}]',turn))
        c.commit()
        assert js("api('state',{topic:active,known_catalog:state.catalog_stamp,read_marks:true}).then(s=>!s.topics)")
        c.execute("update turns set events=? where id=?",('[{"status":"approval"}]',turn))
        c.commit()
        js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).activity")=="approval"
        assert js("state.catalog_stamp")!=stamp
        c.execute("update turns set events=? where id=?",('[{"status":"input"}]',turn))
        c.commit();js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).activity")=="input"
        c.execute("update turns set events=? where id=?",('[{"status":"input","response":"accepted"}]',turn))
        c.commit();js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).activity")=="running"
        c.execute("update turns set status='done',events='[]' where id=?",(turn,))
        c.commit()
        js("refresh(active)")
        assert js(f"state.topics.find(t=>t.id==={chosen}).unread_turn")==turn
        result=js("api('state',{topic:-1,recover_selection:true,read_marks:true,known_catalog:state.catalog_stamp}).then(s=>[s.active,!s.topics])")
        assert result==[js("active"),True]
        assert js("api('state',{topic:active,known_catalog:state.catalog_stamp}).then(s=>s.topics.length)") == 1801
        c.execute("update topics set title='对话 0003' where id=?",(chosen,))
        c.commit()
        js("refresh(active)")


def exercise(tmp,measure,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    root=tmp/"project"
    root.mkdir()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with server.db() as c:
        for i in range(1800):
            c.execute("insert into topics(title,root,archived,touched,pinned) values(?,?,?,?,?)",
                      (f"对话 {i:04}",str(root) if i%3==0 else None,int(i%3==2),i,int(i==0)))
        chosen=c.execute("select id from topics where title='对话 0003'").fetchone()[0]
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        if not measure:
            check_refresh(tab,server,chosen)
        timings=js("""Array.from({length:3},()=>{
            const t=performance.now(); renderSidebar(); return performance.now()-t;
        })""")
        count=js("document.querySelectorAll('#topicNavigation .topic-row').length")
        js("$('findTopic').click()")
        results=js("$('topicMatches').querySelectorAll('button').length")
        print(f"1801 topics: {count} sidebar rows, {results} initial search buttons, median synchronous sidebar render {statistics.median(timings):.2f} ms")
        if measure:
            return
        assert count<=65 and results<=61 and not js("$('archives').childElementCount")
        js("$('topicMatches').querySelector('.more-matches').click()")
        assert js("$('topicMatches').querySelectorAll('button').length")>results
        js("$('topicQuery').value='对话 0003';$('topicQuery').dispatchEvent(new Event('input'))")
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js("active")==chosen)
        assert js("document.querySelector('.workspace .topic-row [aria-current=page]').textContent.includes('0003')")
        assert js("document.querySelector('.workspace .topic-row button').textContent.includes('0000')")
        js("document.querySelector('.workspace .more-topics').click()")
        assert js("document.querySelectorAll('.workspace .topic-row').length>=60")
        assert js("document.activeElement.closest('.topic-row')!==null")
        js("$('archiveSection').open=true")
        wait(lambda:js("$('archives').querySelectorAll('.topic-row').length===30"))
        js("$('archiveSection').open=false")
        wait(lambda:js("!$('archives').childElementCount"))
        assert js("document.querySelectorAll('#topicNavigation [aria-current=page]').length===1")
        js("showSettings('archivedChats')")
        assert js("$('archiveRows').childElementCount") == 40
        assert '600' in js("$('archiveCount').textContent")
        js("$('moreArchives').click()")
        assert js("$('archiveRows').childElementCount") == 80
        assert js("document.activeElement.closest('.archived-chat')===$('archiveRows').children[40]")

        def search(value):
            js(f"$('archiveQuery').value='{value}';$('archiveQuery').dispatchEvent(new Event('input'))")

        search('对话 0002')
        assert js("$('archiveRows').childElementCount") == 1
        js("$('archiveRows').querySelector('.archive-open').click()")
        wait(lambda:js("$('settingsPage').hidden && !$('restore').hidden"))
        assert js("state.topics.find(t=>t.id===active).title") == '对话 0002'
        js("showSettings('archivedChats')")
        assert js("$('archiveQuery').value") == '对话 0002'
        search('无此名称')
        assert js("!$('archiveRows').childElementCount && $('moreArchives').hidden")
        search('')
        assert js("$('archiveRows').childElementCount") == 40


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--measure",action="store_true")
    cli.add_argument("--package",type=Path)
    options=cli.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),options.measure,options.package)

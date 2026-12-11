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

    def add(topic,question):
        with server.db() as c:
            return c.execute("insert into turns(topic,question,answer,status) values(?,?,'完成','done')",
                             (topic,question)).lastrowid

    def branch(topic,turn,name,quoted=False):
        child=server.dispatch("quote_turn" if quoted else "branch_turn",dict(
            topic=topic,turn=turn,epoch=0,request_id="family-fixture-request-"+name))
        server.dispatch("rename_topic",dict(topic=child,title=name))
        return child

    root=server.dispatch("new",{})
    server.dispatch("rename_topic",dict(topic=root,title="入口设计"))
    turn=add(root,"设计第一版")
    one=branch(root,turn,"多级菜单")
    two=branch(root,turn,"快捷搜索",True)
    other=branch(root,add(root,"替换入口"),"独立面板")
    second=add(one,"菜单按哪种方式分组")
    grand=branch(one,second,"按使用频率")
    leaf=branch(grand,add(grand,"怎样记住最近使用"),"只留最近四项",True)
    server.dispatch("archive",dict(topic=two,archived=True))
    unrelated=server.dispatch("new",{})
    server.dispatch("rename_topic",dict(topic=unrelated,title="快捷搜索"))
    with server.db() as c:
        hits=[c.execute("insert into turns(topic,question,answer,status) values(?,?,'确定','done')",
                        (one if i%2 else leaf,f"关联搜索 {i}")).lastrowid for i in range(45)]
    add(unrelated,"关联搜索 不能显示")
    server.dispatch("select",dict(topic=leaf))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js=tab.js

        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code="KeyP" if name=="P" else name,
                         modifiers=modifiers,windowsVirtualKeyCode=13 if name=="Enter" else 0)

        def family():
            key("P",10)
            tab.call("Input.insertText",text="查看对话分支")
            key("Enter")
            wait(lambda:js("$('topicFinder').open && $('topicScope').value==='family'"))

        def results():
            return js("[...$('topicMatches').querySelectorAll('.family-topic')].map(b=>+b.dataset.resultTopic)")

        def choose(topic,target):
            js("$('topicQuery').select()")
            tab.call("Input.insertText",text="#"+str(topic))
            assert results()==[topic]
            key("Enter")
            wait(lambda:js(f"active==={topic} && document.activeElement.id==='question-{target}'"))

        js("""$('question').value='叶节点草稿';$('question').dispatchEvent(new Event('input'));
            document.querySelector('#topicNavigation [aria-current=page]').nextElementSibling.click();
            [...$('topicMenu').children].find(b=>b.textContent==='查看对话分支').click()""")
        assert results()==[root,one,grand,leaf,two,other]
        assert js("+document.querySelector('.family-topic[aria-current]').dataset.resultTopic")==leaf
        choose(root,turn)
        family()
        js("$('topicFilter').value='archived';$('topicFilter').onchange()")
        assert results()==[two]
        with server.db() as c:
            seed=c.execute("select turn from topic_quotes where topic=?",(two,)).fetchone()[0]
            leaf_seed=c.execute("select turn from topic_quotes where topic=?",(leaf,)).fetchone()[0]
        choose(two,seed)
        assert js("$('composer').hidden")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        family()
        assert js("$('topicMatches').scrollWidth<=$('topicMatches').clientWidth")
        choose(leaf,leaf_seed)
        assert js("$('question').value")=="叶节点草稿"
        family()
        choose(one,second)
        family()
        js("$('searchMessages').click()")
        assert js("$('searchScope').value")=="family"
        tab.call("Input.insertText",text="关联搜索")
        wait(lambda:js("$('topicMatches').querySelectorAll('[data-hit]').length===40"))
        js("$('topicMatches').querySelector('.more-matches').click()")
        wait(lambda:js("$('topicMatches').querySelectorAll('[data-hit]').length===45"))
        assert js("[...$('topicMatches').children].map(b=>+b.dataset.hit)")==hits[::-1]
        js("$('topicMatches').firstElementChild.click()")
        wait(lambda:js(f"active==={leaf} && document.activeElement.id==='question-{hits[-1]}'"))
        assert js("$('matchPosition').textContent.includes('同源对话')")
        key("F3")
        wait(lambda:js(f"active==={one} && document.activeElement.id==='question-{hits[-2]}'"))
        js("$('showMatches').click()")
        assert js("$('searchScope').value==='family' && $('topicMatches').childElementCount===45")
        js("$('searchMessages').click();$('topicQuery').select()")
        assert js("$('topicScope').value==='family'")
        js("$('topicQuery').value='';$('topicQuery').dispatchEvent(new Event('input'))")
        server.dispatch("delete_topic",dict(topic=root))
        js("refresh(active)")
        assert results()==[one,grand,leaf,two,other]
        assert js("$('topicMatches').textContent.includes('来源已删除') && !$('topicMatches').textContent.includes('入口设计')")
        server.dispatch("delete_topic",dict(topic=grand))
        assert not js(f"api('select',{{topic:{leaf},search_family:{one}}}).then(()=>true,()=>false)")
        js("refresh(active)")
        assert results()==[one,two,other]
        js("$('searchMessages').click()")
        tab.call("Input.insertText",text="关联搜索")
        wait(lambda:js("$('topicMatches').querySelectorAll('[data-hit]').length===22"))
        assert js("[...$('topicMatches').children].map(b=>+b.dataset.hit)")==hits[-2::-2]
        js(f"$('topicFinder').close();select({unrelated})")
        js("$('findTopic').click()")
        assert js("$('topicScope').options[2].hidden && $('topicScope').value==='all'")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),cli.parse_args().package)

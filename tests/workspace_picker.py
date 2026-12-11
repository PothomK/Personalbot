import argparse
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    tmp=tmp.resolve()
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    roots=[tmp/"alpha"/"client",tmp/"beta"/"client",tmp/"delta"/"sample-old",tmp/"delta"/"sample"]
    for root in roots:
        root.mkdir(parents=True)
    def new(index):
        return server.dispatch("new",dict(root=str(roots[index])))
    new(0)
    new(0)
    server.dispatch("rename_workspace",dict(root=str(roots[0]),title="产品研发"))
    beta=new(1)
    server.dispatch("access",dict(topic=beta,access="write"))
    archived=new(2)
    server.dispatch("archive",dict(topic=archived,archived=True))
    parent=server.dispatch("new",{})
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,code):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name,windowsVirtualKeyCode=code)
        def query(text):
            js("$('workspaceQuery').value="+json.dumps(text)+";$('workspaceQuery').dispatchEvent(new Event('input'))")
        def select_new():
            js("$('newInWorkspace').click()")
            assert js("$('project').open && document.activeElement===$('workspaceQuery')")
        def selected():
            return js("$($('workspaceQuery').getAttribute('aria-activedescendant')).dataset.root")
        def expect(index):
            wait(lambda:js("!$('project').open && !pendingSelection && state.topics.find(t=>t.id===active).root==="+json.dumps(str(roots[index]))))
            return js("active")
        js("$('question').value='原来的草稿';$('question').dispatchEvent(new Event('input'))")
        select_new()
        assert js("$('recentWorkspaces').childElementCount===3 && $('recentWorkspaces').textContent.includes('已归档')")
        top=js("$('project').getBoundingClientRect().top")
        query("研发 alpha")
        assert selected()==str(roots[0])
        assert js("$('recentWorkspaces').textContent.includes('2 个对话')")
        assert js("$('project').getBoundingClientRect().top")==top
        query("CLIENT")
        assert selected()==str(roots[1])
        key("ArrowDown",40)
        assert selected()==str(roots[0])
        key("ArrowUp",38)
        key("Enter",13)
        child=expect(1)
        assert child!=beta and js("state.topics.find(t=>t.id===active).access==='read' && !$('question').value")
        js(f"select({parent})")
        assert js("$('question').value==='原来的草稿'")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=650,deviceScaleFactor=1,mobile=True)
        js("$('openTopicNav').click()")
        select_new()
        assert js("$('project').scrollWidth<=$('project').clientWidth")
        query('"'+roots[3].as_posix()+'"')
        assert selected()==roots[3].as_posix()
        key("Enter",13)
        assert expect(3)!=parent
        assert js("!document.body.classList.contains('topic-navigation-open') && document.activeElement===$('question')")
        js(f"select({parent})")
        js("$('startWorkspace').click()")
        query(str(tmp/"missing"))
        key("Enter",13)
        wait(lambda:js("$('project').open && !!$('workspaceStatus').textContent && !$('browse').disabled"))
        js("""window.originalApi=api;
          api=async(name,args)=>name==='pick_workspace'?new Promise(r=>window.lateFolder=r):originalApi(name,args);
          $('browse').click()""")
        wait(lambda:js("!!window.lateFolder"))
        js("$('project').close();$('startWorkspace').click();api=originalApi;lateFolder("+json.dumps(str(roots[1]))+")")
        assert js("$('project').open && !$('browse').disabled && !state.topics.find(t=>t.id===active).root")
        query("产品")
        key("Enter",13)
        assert expect(0)==parent
        assert js("$('question').value==='原来的草稿'")
        js("$('plus').click();$('chooseWorkspace').click()")
        query("beta/client")
        key("Enter",13)
        wait(lambda:js("$('transfer').open"))
        js("$('transfer').querySelector('[data-close]').click()")
        assert expect(0)==parent
        js("$('openTopicNav').click()")
        select_new()
        query("产品")
        latest=server.dispatch("state",dict(topic=parent))["topics"]
        source=next(t for t in latest if t["root"]==str(roots[0]))
        server.dispatch("access",dict(topic=source["id"],access="write"))
        key("Enter",13)
        wait(lambda:js("$('workspaceStatus').textContent.includes('来源对话')"))
        assert js("active")==parent and server.dispatch("state",{})["active"]==parent
    print("PASS named and duplicate workspace search, direct path, draft, stale native result, transfer, permissions and mobile")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

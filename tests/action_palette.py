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
    server.dispatch("settings",dict(provider="自定义",model="offline",base="http://127.0.0.1:1/v1"))
    project=tmp/"sample"
    project.mkdir()
    parent=server.dispatch("new",dict(root=str(project)))
    server.dispatch("access",dict(topic=parent,access="write"))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def key(name,modifiers=0):
            code="Key"+name.upper() if len(name)==1 else name
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=code,modifiers=modifiers,
                         windowsVirtualKeyCode={"Enter":13,"ArrowDown":40,"ArrowUp":38,"Escape":27}.get(name,0))
        def palette():
            key("P",10)
            wait(lambda:js("$('topicFinder').open && $('topicQuery').getAttribute('role')==='combobox'"))
        def query(text):
            js("$('topicQuery').select()")
            tab.call("Input.insertText",text=text)
        def focused():
            assert js("document.activeElement===$('topicQuery')")
            return js("$('topicQuery').getAttribute('aria-activedescendant')")
        js("$('question').value='保留这份草稿';$('question').dispatchEvent(new Event('input'))")
        palette()
        assert focused()=="action-focus"
        top=js("$('topicFinder').getBoundingClientRect().top")
        key("ArrowDown")
        assert focused()=="action-workspace"
        query("模型")
        assert focused()=="action-model"
        key("ArrowDown")
        assert focused()=="action-config"
        tab.call("Input.insertText",text="连接")
        assert focused()=="action-config"
        assert abs(js("$('topicFinder').getBoundingClientRect().top")-top)<1
        key("k",2)
        assert js("!$('searchFilters').hidden && !$('topicQuery').hasAttribute('aria-activedescendant')")
        query("sample")
        palette()
        assert js("$('topicQuery').value==='模型连接'")
        key("k",2)
        assert js("$('topicQuery').value==='sample'")
        palette()
        for term,action in [("ctrl+p","files"),("review","changes"),("推理 强度","model"),("用量","status"),
                            ("设置 终端","localPanel"),("skill","plugins"),("/diff","changes")]:
            query(term)
            assert focused()=="action-"+action,term
        key("Enter")
        wait(lambda:js("$('changeHistory').open"))
        js("$('changeHistory').close()")
        palette()
        assert focused()=="action-changes"
        query("/model")
        key("Enter")
        wait(lambda:js("$('modelPicker').open"))
        js("$('modelPicker').close()")
        palette()
        query("当前工作区")
        key("Enter")
        wait(lambda:js(f"active!=={parent} && !pendingSelection"))
        child=js("active")
        assert js("state.topics.find(t=>t.id===active).root===state.topics.find(t=>t.access==='write').root")
        assert js("state.topics.find(t=>t.id===active).access==='read' && !$('question').value")
        js(f"select({parent})")
        assert js("$('question').value==='保留这份草稿'")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=700,deviceScaleFactor=1,mobile=True)
        palette()
        assert js("$('topicFinder').scrollWidth<=$('topicFinder').clientWidth && $('topicMatches').scrollWidth<=$('topicMatches').clientWidth")
        assert focused()=="action-workspace"
        key("n",3)
        assert js(f"active==={parent} && $('topicFinder').open")
        query("search")
        key("Enter")
        wait(lambda:js("$('topicFinder').open && $('searchMessages').checked && $('searchScope').value==='topic'"))
        js("$('topicFinder').close()")
        js("""window.originalFetch=window.fetch;window.newCount=0;
              window.fetch=async (url,...args)=>{
                if (url.endsWith('/new')) {newCount++;await new Promise(resolve=>window.resumeNew=resolve);}
                return originalFetch(url,...args);
              }""")
        key("n",3)
        wait(lambda:js("!!window.resumeNew"))
        key("n",3)
        js(f"select({child})")
        js("resumeNew()")
        wait(lambda:js("!creatingChat"))
        assert js(f"window.newCount===1 && active==={child}")
        assert server.dispatch("state",{})["active"]==child
        js("window.fetch=originalFetch")
        server.dispatch("access",dict(topic=child,access="write"))
        key("n",3)
        wait(lambda:js("$('notice').textContent.includes('来源对话')"))
        assert js(f"active==={child}")
        js("refresh(active)")
        key("n",3)
        wait(lambda:js(f"active!=={child} && !pendingSelection"))
        assert js("!!state.topics.find(t=>t.id===active).root")
        js("$('new').click()")
        wait(lambda:js("!pendingSelection && !state.topics.find(t=>t.id===active).root"))
        palette()
        assert js("!$('action-workspace') && !$('action-files') && !$('action-changes')")
        assert js("!sessionStorage.getItem(recentActionsKey).includes('sample')")
        query("外观")
        key("Enter")
        wait(lambda:js("!$('settingsPage').hidden && !$('appearance').hidden"))
        assert js("!state.turns.length")
    print("PASS action matching, keyboard focus, recent commands, project scope, draft, duplicate and delayed creation")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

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
    other=tmp/"elsewhere"
    root.mkdir()
    other.mkdir()
    (root/"only.txt").write_text("after",encoding="utf8")
    def new(title,location=root):
        tid=server.dispatch("new",dict(root=str(location)))
        server.dispatch("rename_topic",dict(topic=tid,title=title))
        return tid
    archived=new("以前的对话")
    visitor=new("独立身份")
    moved=new("曾经在另一个目录",other)
    unrelated=new("无关对话",other)
    source=new("代码重构")
    current=new("验证入口")
    scope=dict(topic=current,epoch=0)
    with server.db() as c:
        def write(tid,path,text="示例写回"):
            diff=f"--- {path}\n+++ {path}\n@@ -1 +1 @@\n-before\n+after\n"
            change=dict(path=path,action="修改",diff=diff)
            event=dict(tool="edit_files",status="done",changes=[change])
            return c.execute("insert into turns(topic,question,status,events) values(?,?,'done',?)",
                             (tid,text,json.dumps([event]))).lastrowid
        first=write(source,"src/Straße.py","重构路径匹配")
        c.execute("insert into channel_topics(instance,chat,is_group,discussion,topic) values(1,'visitor',0,'',?)",(visitor,))
        private=write(visitor,"hidden-private")
        write(archived,"hidden-archived")
        write(unrelated,"hidden-unrelated")
        write(moved,"hidden-before-move")
        write(source,"other/only.txt")
        write(source,"only.txt.bak")
        for i in range(21):
            write(source,f"view-{i}.js")
        for i in range(60):
            c.execute("insert into turns(topic,question,status) values(?,?,'done')",(source,f"后续 {i}"))
        write(source,"local.txt","!PRIVATE_COMMAND")
        write(current,"only.txt")
    server.dispatch("archive",dict(topic=archived,archived=True))
    server.dispatch("move",dict(topic=moved,root=str(root)))
    def project(**args):
        return server.dispatch("change_history",dict(scope,workspace=True,**args))
    assert project(query="hidden")=={"matches":[],"more":False}
    assert len(project(query="only.txt")["matches"])==3
    assert len(project(query='"ONLY.txt"')["matches"])==1
    destination=dict(source_topic=source,source_epoch=0,turn=first)
    def denied(**args):
        try:
            server.dispatch("change_detail",{**scope,**destination,**args})
        except server.Notice:
            return
        raise AssertionError("unexpected access")
    denied(source_topic=visitor,turn=private)
    denied(source_topic=current)
    denied(source_epoch=1)
    with server.db() as c:
        c.execute("insert into memory_self values(1,'visitor')")
    assert project(query="hidden")["matches"][0]["turn"]==private
    with server.db() as c:
        c.execute("delete from memory_self")
    assert "PRIVATE_COMMAND" not in str(project())
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        js("$('question').value='保留原对话草稿';$('question').dispatchEvent(new Event('input'));$('showChangeHistory').click()")
        wait(lambda:js("$('changeMatches').textContent.includes('only.txt')"))
        assert js("$('changeMatches').childElementCount===1")
        js("$('changeScope').value='workspace';$('changeScope').dispatchEvent(new Event('change'))")
        wait(lambda:js("$('changeMatches').querySelectorAll('section').length===20 && !$('moreChanges').hidden"))
        assert js("$('changeRange').hidden && $('changeMatches').textContent.includes('代码重构') && !$('changeMatches').textContent.includes('PRIVATE_COMMAND')")
        js("$('moreChanges').click()")
        wait(lambda:js("$('changeMatches').querySelectorAll('section').length===26 && $('moreChanges').hidden"))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        js(r"""$('changeQuery').value='src\\strasse';$('changeQuery').dispatchEvent(new Event('input'))""")
        wait(lambda:js("$('changeMatches').querySelectorAll('.change-file').length===1"))
        assert js("$('changeHistory').scrollWidth<=$('changeHistory').clientWidth")
        js("document.querySelector('.change-file').click()")
        wait(lambda:js("$('changeReview').open && $('reviewRoot').textContent.includes('代码重构')"))
        assert js("""$('reviewTitle').textContent.includes('只读') && $('reviewPatch').textContent.includes('after') &&
            !$('reviewActions').querySelector('.review-restore,.review-add-note') && $('restoreMultiple').hidden &&
            !$('reviewActions').textContent.includes('在输入框引用') && $('question').value==='保留原对话草稿'""")
        js("$('reviewActions').querySelector('.review-mark').click();$('backToChanges').click()")
        assert js("$('changeHistory').open && document.activeElement.textContent==='src/Straße.py'")
        js("$('changeMatches').querySelector('.change-origin').click()")
        wait(lambda:js(f"active==={source} && document.activeElement.id==='question-{first}'"))
        assert js("!$('question').value")
        js("window.operations.browseChanges('strasse')")
        wait(lambda:js("!!document.querySelector('.change-file')"))
        js("document.querySelector('.change-file').click()")
        wait(lambda:js("$('changeReview').open && !!$('reviewActions').querySelector('.review-add-note')"))
        assert js("$('reviewActions').querySelector('.review-mark').getAttribute('aria-pressed')==='true'")
        js(f"$('changeReview').close();select({current})")
        assert js("$('question').value==='保留原对话草稿'")
        js("preview(null,'only.txt',null,$('plus'))")
        wait(lambda:js("$('sourceSheet').open"))
        js("$('moreSource').click()")
        wait(lambda:js("$('sourceMenu').matches(':popover-open') && $('sourceMenu').contains(document.activeElement)"))
        js("document.querySelector('.source-changes').click()")
        wait(lambda:js("$('changeHistory').open && !!document.querySelector('.change-file')"))
        assert js("""$('changeScope').value==='workspace' && $('changeQuery').value==='"only.txt"' &&
            $('changeMatches').querySelectorAll('section').length===1""")
        js("document.querySelector('.change-file').click()")
        wait(lambda:js("$('changeReview').open && !!$('reviewActions').querySelector('.review-add-note')"))
        js("$('backToChanges').click();$('changeHistory').close()")
        assert js("$('sourceSheet').open && $('source').textContent.includes('after')")
        js("document.querySelector('.source-changes').click()")
        wait(lambda:js("!!document.querySelector('.change-origin')"))
        js("document.querySelector('.change-origin').click()")
        wait(lambda:js("!$('sourceSheet').open && document.activeElement.id.startsWith('question-')"))
        js("window.operations.browseChanges('strasse',true)")
        wait(lambda:js("!!document.querySelector('.change-file')"))
        server.dispatch("move",dict(topic=source,root=str(other)))
        js("document.querySelector('.change-file').click()")
        wait(lambda:js("$('notice').textContent.includes('来源已变化')"))
        assert js("$('changeHistory').open && !$('changeReview').open")
        server.dispatch("move",dict(topic=source,root=str(root)))
        denied()
        js("$('changeMatches').querySelector('.change-origin').click()")
        wait(lambda:js("!$('changeMatches').querySelector('.change-origin').disabled && !pendingSelection"))
        assert js("active")==current
    print("PASS workspace write history, identity/root checks, paging, read-only diff, same review mark, old source and stale jump")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

import argparse
import os
from pathlib import Path
import tempfile
from unittest.mock import patch
import uuid

from browser_flow import wait
from restore_files import record
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    import workspace
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    root=tmp/"project"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    def entry(name,before,after):
        return workspace.Change(name,before,None,after).preview(record=True)
    first=record(server,tid,entry("app.py",b"original\r\n",b"middle\r\n"),
                 entry("app2.py",None,b"second"),entry("readme.md",b"draft",b"final"))
    last=record(server,tid,entry("app.py",b"middle\r\n",b"current\n"),
                entry("app3.py",None,b"third"),entry("app4.py",b"recovered",None))
    files={"app.py":b"current\n","app2.py":b"second","app3.py":b"third","readme.md":b"final"}
    for path,content in files.items():
        (root/path).write_bytes(content)
    def actual():
        return {path.name:path.read_bytes() for path in root.iterdir()}
    paths=["app.py","app2.py","app3.py","app4.py"]
    args=dict(topic=tid,epoch=0,first=first,last=last,paths=paths)
    def rejected(name,body):
        try:
            server.dispatch(name,body)
        except server.Notice:
            return
        raise AssertionError("unexpected restore")
    for extra in (dict(paths=[]),dict(paths=paths+["APP.py"]),dict(path="readme.md"),
                  dict(paths=["outside.md"]),dict(paths=["../file"]),dict(paths=["a"]*33)):
        rejected("restore_preview",dict(args,**extra))
    page=server.dispatch("restore_preview",args)
    assert page["count"]==5 and page["confirm_losses"]==paths[1:3]
    request=dict(args,submission_id=str(uuid.uuid4()),token=page["token"])
    rejected("restore_apply",request)
    rejected("restore_apply",dict(request,confirm_losses=["app2.py"]))
    request["confirm_losses"]=page["confirm_losses"]
    for extra in (dict(paths=paths[::-1]),dict(paths=paths[:-1]),dict(paths=["app.py","readme.md"])):
        rejected("restore_apply",dict(request,**extra))
    write=workspace._write
    def fail(f,data):
        if data==b"recovered":
            raise OSError("injected late failure")
        write(f,data)
    with patch.object(workspace,"_write",fail):
        try:
            server.dispatch("restore_apply",request)
        except OSError as exc:
            assert "injected" in str(exc)
        else:
            raise AssertionError("unexpected commit")
    assert actual()==files and not server.dispatch("submission_received",request)
    with server.db() as c:
        assert c.execute("select count(*) from turns where topic=?",(tid,)).fetchone()[0]==2
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        js("""$('question').value='原草稿';$('question').dispatchEvent(new Event('input'));
              $('showChangeHistory').click()""")
        wait(lambda:js("$('changeMatches').querySelectorAll('input').length===2"))
        js("""$('chooseRange').click();for(const field of $('changeMatches').querySelectorAll('input'))field.click();
              $('openRange').click()""")
        wait(lambda:js("$('changeReview').open && !$('restoreMultiple').hidden"))
        js("""$('reviewFilter').value='.py';$('reviewFilter').dispatchEvent(new Event('input'));
              $('restoreMultiple').click()""")
        assert js("$('restoreReview').open && $('applyRestore').disabled && $('restoreChoices').children.length===4")
        js("$('restoreAll').click();$('restoreChoices').querySelector('input').click()")
        assert js("$('restoreAll').indeterminate && $('restoreStatus').textContent.includes('3 / 4')")
        def preview():
            js("$('applyRestore').click()")
            wait(lambda:js("!$('restoreLoss').hidden && $('restorePicker').hidden"))
            assert js("$('applyRestore').disabled && !$('confirmLoss').checked")
        preview()
        assert js("$('restoreDiff').children.length===3 && !$('restoreDiff').textContent.includes('app.py')")
        js("$('reviseRestore').click();$('restoreAll').click()")
        preview()
        assert js("$('restoreDiff').children.length===4 && $('restoreScope').textContent.includes('5 次改动')")
        assert actual()==files
        (root/"app3.py").write_bytes(b"changed in editor")
        js("$('confirmLoss').click();$('applyRestore').click()")
        wait(lambda:js("$('restoreStatus').textContent.includes('app3.py') && !$('reviseRestore').disabled"))
        assert actual()=={**files,"app3.py":b"changed in editor"}
        js("$('reviseRestore').click()")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        assert js("$('restoreReview').scrollWidth<=$('restoreReview').clientWidth")
        js("""[...$('restoreChoices').querySelectorAll('input')].find(field=>field.value==='app3.py').click()""")
        preview()
        assert js("$('restoreReview').scrollWidth<=$('restoreReview').clientWidth")
        js("""window.originalFetch=window.fetch;
              window.fetch=async(url,args)=>{
                const response=await originalFetch(url,args);
                if(url.endsWith('/restore_apply') && response.ok) {
                   window.repeatBody=JSON.parse(args.body);
                   throw new TypeError('lost receipt');
                }
                return response;
              };
              $('confirmLoss').click();$('applyRestore').click();$('applyRestore').click()""")
        wait(lambda:js("state.turns.length===3 && !$('changeReview').open"))
        assert js("state.turns.at(-1).origin==='restore' && state.turns.at(-1).events[0].changes.length===3")
        assert js("$('question').value==='原草稿'")
        assert server.dispatch("restore_apply",js("window.repeatBody"))
        assert actual()=={"app.py":b"original\r\n","app3.py":b"changed in editor",
                          "app4.py":b"recovered","readme.md":b"final"}
        js("window.fetch=originalFetch;document.querySelectorAll('button.file-result')[2].click()")
        wait(lambda:js("$('changeReview').open && !$('restoreMultiple').hidden"))
        js("$('restoreMultiple').click();$('restoreAll').click()")
        preview()
        js("$('confirmLoss').click();$('applyRestore').click()")
        wait(lambda:js("state.turns.length===4"))
        assert actual()=={**files,"app3.py":b"changed in editor"}
    print("PASS multi-file range restore, filters, separate deletion consent, stale disk, rollback, receipt, mobile and redo")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

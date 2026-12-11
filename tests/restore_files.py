import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import tempfile
import uuid

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def record(server,tid,*changes):
    events=[dict(tool="edit_files",changes=[change],status="done") for change in changes]
    with server.db() as c:
        return c.execute("insert into turns(topic,question,status,events) values(?,'修改文件','done',?)",
                         (tid,json.dumps(events))).lastrowid


def check_backend(tmp,server):
    import memory
    from workspace import Change,commit,snapshot_file
    root=tmp/"isolated"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    other=server.dispatch("new",dict(root=str(root)))
    def change(name,before,after):
        return Change(name,before,None,after).preview(record=True)
    def request(path,first,last=None):
        return dict(topic=tid,epoch=0,path=path,first=first,last=last or first)
    def prepare(args):
        preview=server.dispatch("restore_preview",args)
        return dict(args,token=preview["token"],submission_id=str(uuid.uuid4()))
    def reject(action,args):
        try:
            server.dispatch(action,args)
        except server.Notice:
            return
        raise AssertionError((action,args))
    def latest():
        return server.dispatch("state",dict(topic=tid))["turns"][-1]
    name="文件.txt"
    path=root/name
    old="\ufeff开始\r\n+\r\n末行".encode()
    new="变更\r\n变化\n".encode()
    first=record(server,tid,change(name,old,b"middle\n"))
    last=record(server,tid,change(name,b"middle\n",b"next"),change(name,b"next",new))
    path.write_bytes(new)
    args=request(name,first,last)
    ready=prepare(args)
    for extra in (dict(path="../outside"),dict(topic=other),dict(first=last+1),dict(epoch=1)):
        reject("restore_preview",dict(args,**extra))
    for extra in (dict(token="invalid"),dict(first=last),dict(submission_id=None),dict(path="another.txt")):
        reject("restore_apply",dict(ready,**extra))
    assert not server.dispatch("submission_received",ready)
    path.write_bytes(b"manual edit")
    reject("restore_apply",ready)
    assert path.read_bytes()==b"manual edit"
    path.write_bytes(new)
    os.utime(path,(1600000000,1600000000))
    reject("restore_apply",ready)
    ready=prepare(args)
    def attempt(body):
        try:
            return server.dispatch("restore_apply",body)
        except server.Notice:
            return False
    with ThreadPoolExecutor(2) as pool:
        assert all(pool.map(attempt,[ready,ready]))
    assert path.read_bytes()==old
    restored=latest()
    assert restored["origin"]=="restore" and restored["id"]==last+1
    reject("restore_apply",dict(ready,submission_id=str(uuid.uuid4())))
    with server.db() as c:
        assert not c.execute("select 1 from turns where id=? and "+memory.ELIGIBLE,(restored["id"],)).fetchone()
    redo=prepare(request(name,restored["id"]))
    assert attempt(redo) and path.read_bytes()==new
    reject("restore_apply",dict(ready,submission_id=str(uuid.uuid4())))
    for i,(before,after) in enumerate([(None,b""),(b"",None),(b"old",None),(None,b"new"),(b"plain\n",b"")]):
        target=root/f"sample-{i}.txt"
        if after is not None:
            target.write_bytes(after)
        turn=record(server,tid,change(target.name,before,after))
        body=prepare(request(target.name,turn))
        assert attempt(body)
        assert (target.read_bytes() if target.exists() else None)==before
    for filename,before,after in [(".env",b"a",b"b"),("raw.bin",b"\0a",b"\0b"),
                                  ("secret.txt",b"password=fixture-only",b"new"),
                                  ("legacy.txt",b"x",b"y"),("tampered.txt",b"x",b"y")]:
        (root/filename).write_bytes(after)
        entry=change(filename,before,after)
        if filename=="legacy.txt":
            entry.pop("before_hash")
        if filename=="tampered.txt":
            entry["diff"]=entry["diff"].replace("-x","-injected")
        reject("restore_preview",request(filename,record(server,tid,entry)))
    broken=record(server,tid,change(name,b"one",b"intermediate"),change(name,b"off record",new))
    reject("restore_preview",request(name,broken))
    def fail():
        raise OSError("simulated receipt failure")
    for before,after in [(new,old),(new,None),(None,new)]:
        target=root/"rollback.txt"
        if before is not None:
            target.write_bytes(before)
        else:
            target.unlink()
        data,version=snapshot_file(root,target.name)
        try:
            commit(root,[Change(target.name,data,version,after)],on_applied=fail)
        except OSError as error:
            assert "receipt" in str(error)
        else:
            raise AssertionError("missed receipt failure")
        assert (target.read_bytes() if target.exists() else None)==before


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    from workspace import Change
    server.initialize()
    check_backend(tmp,server)
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    root=tmp/"browser-project"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    path=root/"main.py"
    path.write_bytes(b"final\n")
    added=root/"created.md"
    added.write_text("added",encoding="utf8")
    changes=[Change(path.name,b"original\r\n",None,b"middle\n"),Change(path.name,b"middle\n",None,b"final\n"),
             Change(added.name,None,None,b"added")]
    record(server,tid,*(item.preview(record=True) for item in changes))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def review(index):
            js(f"document.querySelectorAll('.file-result')[{index}].click()")
            wait(lambda:js("$('changeReview').open && !!document.querySelector('.review-restore')"))
        def preview():
            js("if (document.querySelector('.review-restore').hidden) document.querySelector('.review-more').click()")
            assert js("document.querySelector('.review-restore').getClientRects().length===1")
            js("document.querySelector('.review-restore').click()")
            wait(lambda:js("$('restoreReview').open"))
            assert js("document.activeElement===$('cancelRestore')")
        js("$('question').value='原有草稿';$('question').dispatchEvent(new Event('input'))")
        review(0)
        assert js("document.querySelector('.review-restore').hidden")
        preview()
        assert js("$('restoreDiff').textContent.includes('+original') && $('restoreDiff').textContent.includes('-final')")
        assert path.read_bytes()==b"final\n"
        js("$('cancelRestore').click()")
        assert js("!$('restoreReview').open && $('changeReview').open && state.turns.length===1")
        preview()
        path.write_bytes(b"other editor")
        js("$('applyRestore').click()")
        wait(lambda:js("$('restoreStatus').textContent.includes('已变化') && $('applyRestore').disabled"))
        assert path.read_bytes()==b"other editor"
        js("$('cancelRestore').click()")
        path.write_bytes(b"final\n")
        preview()
        js("""window.originalFetch=window.fetch;
            window.fetch=async(url,options)=>{
              const response=await originalFetch(url,options);
              if (url==='/api/restore_apply' && response.ok) throw TypeError('lost acknowledgement');
              return response;
            };
            $('applyRestore').click();$('applyRestore').click()""")
        wait(lambda:js("!$('restoreReview').open && !$('changeReview').open && state.turns.length===2"))
        assert js("$('question').value==='原有草稿' && state.turns.at(-1).origin==='restore'")
        assert path.read_bytes()==b"original\r\n" and added.exists()
        js("window.fetch=originalFetch")
        tab.call("Page.reload")
        wait(lambda:js("document.querySelectorAll('.file-result').length===2"))
        review(1)
        assert not js("$('reviewActions').textContent.includes('请助手审阅')")
        preview()
        js("$('applyRestore').click()")
        wait(lambda:js("state.turns.length===3"))
        assert path.read_bytes()==b"final\n"
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=640,deviceScaleFactor=1,mobile=True)
        review(0)
        js("document.querySelector('.review-more').click()")
        js("$('toggleReviewFiles').click();$('reviewFiles').lastElementChild.click()")
        assert js("document.querySelector('.review-restore').hidden && $('changeReview').scrollWidth<=$('changeReview').clientWidth")
        js("document.querySelector('.review-more').click();document.querySelector('.review-restore').focus()")
        tab.call("Input.dispatchKeyEvent",type="keyDown",key="Escape",code="Escape",windowsVirtualKeyCode=27)
        tab.call("Input.dispatchKeyEvent",type="keyUp",key="Escape",code="Escape",windowsVirtualKeyCode=27)
        assert js("$('changeReview').open && document.activeElement.matches('.review-more') && document.querySelector('.review-restore').hidden")
        preview()
        assert js("$('applyRestore').textContent==='确认删除文件' && $('restoreReview').scrollWidth<=$('restoreReview').clientWidth")
        js("$('applyRestore').click()")
        wait(lambda:js("state.turns.length===4"))
        assert not added.exists() and path.read_bytes()==b"final\n"
        review(3)
        preview()
        other=tmp/"other"
        other.mkdir()
        server.dispatch("move",dict(topic=tid,root=str(other)))
        js("refresh(active)")
        wait(lambda:js("!$('changeReview').open && !$('restoreReview').open && !$('restoreDiff').childElementCount"))
        assert not added.exists() and not (other/added.name).exists()
    print("PASS restore preview, rollback, tamper and stale rejection, duplicate and lost receipt, redo, mobile deletion")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

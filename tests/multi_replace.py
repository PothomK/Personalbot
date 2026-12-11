import argparse
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

from browser_flow import wait
from operations_flow import tools_message
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    import workspace
    server.initialize()
    repo=tmp/"repo"
    repo.mkdir()
    code=repo/"main.py"
    other=repo/"notes.md"
    old=b"\xef\xbb\xbffirst = 1\r\nkeep = 2\nlast = 3\r\n"
    expected=b"\xef\xbb\xbflast = 3\r\nsecond = 4\r\nkeep = 2\nfirst = 1\r\n"
    code.write_bytes(old)
    other.write_bytes(b"draft")
    def replace(old,new,path="main.py"):
        return dict(op="replace",path=path,old=old,new=new)
    batch=[replace("last = 3","first = 1"),replace("draft","final","notes.md"),
           replace("first = 1","last = 3\nsecond = 4","./main.py")]
    overlap=[replace("first = 1","changed"),replace("1\nkeep","conflict")]
    for invalid in (overlap,[replace("first","other"),replace("other","more")],
                    [replace(" = ","x")],[replace("1","a"),replace("2","b","MAIN.py")],
                    [replace("first","ok"),dict(op="delete",path="main.py")],
                    [dict(op="move",path="notes.md",to="main.py"),batch[0]]):
        try:
            workspace.prepare(repo,invalid)
        except server.Notice:
            continue
        raise AssertionError("conflicting edits passed")
    changes=workspace.prepare(repo,batch)
    assert [ch.path for ch in changes]==["main.py","notes.md"]
    assert changes[0].after==expected
    assert workspace.reverse_text(expected,changes[0].preview()["diff"])==old
    write=workspace._write
    def fail_second(f,data):
        if data==b"final":
            raise OSError("injected failure after first write")
        write(f,data)
    with patch.object(workspace,"_write",fail_second):
        try:
            workspace.commit(repo,changes)
        except OSError as exc:
            assert "injected" in str(exc)
        else:
            raise AssertionError("unexpected commit")
    assert code.read_bytes()==old and other.read_bytes()==b"draft"
    server.dispatch("new",dict(root=str(repo)))
    results=[]
    def model(cfg,messages,tools):
        if messages[-1]["role"]=="user":
            ops=overlap if "冲突" in messages[-1]["content"] else batch
            return tools_message("edit_files",operations=ops)
        result=json.loads(messages[-1]["content"])
        results.append(result)
        return dict(role="assistant",content=result.get("error","已处理"))
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def submit(text):
            js("$('question').value="+json.dumps(text)+";$('composer').requestSubmit()")
            wait(lambda:js("state.turns.at(-1)?.question")==text)
        def done():
            wait(lambda:js("state.turns.at(-1).status==='done'"))
        def card(previous=None):
            return wait(lambda:js("state.turns.at(-1)?.events.at(-1)?.card?.id") if
                        js("!!document.querySelector('.approval-actions') && state.turns.at(-1)?.events.at(-1)?.card?.id!=="+
                           json.dumps(previous)) else None)
        submit("检查冲突")
        done()
        assert "重叠" in results[-1]["error"] and code.read_bytes()==old
        submit("拒绝本批")
        card()
        assert js("document.querySelectorAll('.approval-card pre').length===2")
        js("document.querySelectorAll('.approval-actions button')[1].click()")
        done()
        assert code.read_bytes()==old and other.read_bytes()==b"draft"
        submit("批准本批")
        first=card()
        external=b"# latest\r\n"
        code.write_bytes(external+old)
        js("document.querySelector('.approval-actions button').click()")
        card(first)
        assert code.read_bytes()==external+old and other.read_bytes()==b"draft"
        assert js("document.querySelector('.approval-card').textContent.includes('latest')")
        js("document.querySelector('.approval-actions button').click()")
        done()
        assert results[-1]=={"changed":["main.py","notes.md"]}
        assert code.read_bytes()==external+expected and other.read_bytes()==b"final"
        assert js("state.turns.at(-1).events.at(-1).changes.length===2")
        assert js("document.querySelectorAll('#chat button.file-result').length===1")
    print("PASS multi-replace, swaps, mixed newlines, overlaps, rollback, rejection, renewed approval and one result per path")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

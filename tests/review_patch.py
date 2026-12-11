import argparse
import json
import os
from pathlib import Path
import subprocess
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    from workspace import Change
    server.initialize()
    root=tmp/"project"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    samples=[
        ("子目录/带 空格.txt","旧行\r\n相同\r\n末行".encode(),"新行\r\n相同\r\n最后".encode()),
        ("new.txt",None,b"added\n"),
        ("gone.txt",b"deleted",None),
        ("empty-new.txt",None,b""),
        ("empty-old.txt",b"",None),
        ("unicode.txt","line\u2028separator\rbefore\n".encode(),"line\u2028different\rafter\n".encode()),
    ]
    changes=[Change(name,before,None,after).preview(record=True) for name,before,after in samples]
    for name,new in (("secret.env","password=hidden-fixture"),("raw.bin","binary\x00value")):
        changes.append(Change(name,None,None,new.encode()).preview(record=True))
    with server.db() as c:
        c.execute("insert into turns(topic,question,status,events) values(?,'样本','done',?)",
                  (tid,json.dumps([dict(tool="edit_files",status="done",changes=changes)])))
        repeated=Change("new.txt",b"added\n",None,b"edited again\n").preview(record=True)
        events=[dict(tool="edit_files",status="done",changes=changes[:len(samples)]),
                dict(tool="edit_files",status="done",changes=[repeated])]
        turn=c.execute("insert into turns(topic,question,status,events) values(?,'文本修改','done',?)",
                       (tid,json.dumps(events))).lastrowid
        unique=c.execute("insert into turns(topic,question,status,events) values(?,'不同文件','done',?)",
                         (tid,json.dumps(events[:1]))).lastrowid
        other=Change("new.txt",b"external\n",None,b"user-saved\n").preview(record=True)
        divergent=[dict(tool="edit_files",status="done",changes=[changes[1],other])]
        c.execute("insert into turns(topic,question,status,events) values(?,'中途有其他写入','done',?)",(tid,json.dumps(divergent)))
        reverted=[Change("back.txt",a,None,b).preview(record=True) for a,b in
                  ((b"original",b"changed"),(b"changed",b"original"))]
        c.execute("insert into turns(topic,question,status,events) values(?,'改回原样','done',?)",
                  (tid,json.dumps([dict(tool="edit_files",status="done",changes=reverted)])))
        def step(path,before,after,legacy=False):
            change=Change(path,before,None,after).preview(record=True)
            if legacy: change.pop("before_hash")
            data=json.dumps([dict(tool="edit_files",status="done",changes=[change])])
            return c.execute("insert into turns(topic,question,status,events) values(?,'范围样本','done',?)",(tid,data)).lastrowid
        first=step("multi-step.txt",b"start\n",b"middle\n")
        middle=step("also-included.txt",None,b"include\n")
        outside=step("foreign-file.txt",None,b"other\n")
        c.execute("update turns set source_root='another-project' where id=?",(outside,))
        last=step("multi-step.txt",b"middle\n",b"finish\n")
        legacy=step("multi-step.txt",b"finish\n",b"legacy\n",legacy=True)
        direct=step("local-only.txt",None,b"private-terminal-result\n")
        c.execute("update turns set question='!local' where id=?",(direct,))
        after_direct=step("after.txt",None,b"after\n")
    for extra in (dict(first=last,last=first),dict(last=outside),dict(epoch=1)):
        args=dict(topic=tid,epoch=0,first=first,last=last)
        args.update(extra)
        try:
            server.dispatch("change_range",args)
        except server.Notice:
            pass
        else:
            raise AssertionError("accepted invalid range")
    downloads=tmp/"downloads"
    downloads.mkdir()
    checkout=tmp/"verify"
    checkout.mkdir()
    def git(*args):
        result=subprocess.run(["git","-c","core.autocrlf=false",*args],cwd=checkout,capture_output=True)
        assert result.returncode==0,(args,result.stderr.decode("utf8","replace"))
        return result
    git("init","-q")
    calls=[]
    def model(cfg,messages,tools):
        calls.append((messages,{tool["function"]["name"] for tool in tools}))
        return dict(role="assistant",content="范围审阅完成。")
    with model_connection(server,None,model),open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Page.setDownloadBehavior",behavior="allow",downloadPath=str(downloads))
        js("document.querySelector('.file-result').click()")
        wait(lambda:js("$('changeReview').open"))
        assert js("$('downloadTurnPatch').hidden")
        for index,(name,before,after) in enumerate(samples):
            js(f"$('reviewFiles').children[{index}].click();$('reviewPatch').querySelector('.diff-export').click()")
            patch=downloads/(Path(name).name+".patch")
            wait(lambda:patch.is_file() and patch.stat().st_size)
            path=checkout/name
            path.parent.mkdir(parents=True,exist_ok=True)
            if before is not None:
                path.write_bytes(before)
            git("apply","--check",str(patch))
            git("apply","--whitespace=nowarn",str(patch))
            assert (path.read_bytes() if path.exists() else None)==after,name
            git("apply","--reverse","--check",str(patch))
            git("apply","--reverse","--whitespace=nowarn",str(patch))
            assert (path.read_bytes() if path.exists() else None)==before,name
        for index in range(len(samples),len(changes)):
            js(f"$('reviewFiles').children[{index}].click()")
            assert not js("$('reviewPatch').querySelector('.diff-export')!==null")
        js("$('changeReview').close();document.querySelectorAll('.file-result')[1].click()")
        wait(lambda:js("$('changeReview').open && !$('downloadTurnPatch').hidden"))
        def action(label):
            js("(()=>{const button=[...$('reviewActions').children].find(b=>b.textContent==="+json.dumps(label)+");"
               "if(button.hidden) document.querySelector('.review-more').click();button.click()})()")
        js("$('reviewFiles').children[1].click()")
        for kind in ("keyDown","keyUp"):
            tab.call("Input.dispatchKeyEvent",type=kind,key="F",code="KeyF",modifiers=10)
        assert js("$('diffScope').value==='list' && document.activeElement===$('diffQuery')")
        js("$('diffQuery').value='ed';$('diffQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('diffCount').textContent==='1 / 5'"))
        js("$('diffFindPrev').click()")
        assert js("$('reviewPath').textContent==='gone.txt' && $('diffCount').textContent==='5 / 5' && !!document.querySelector('.diff-remove mark')")
        js("$('reviewFilter').value='new.txt';$('reviewFilter').dispatchEvent(new Event('input'))")
        assert js("$('reviewPath').textContent==='new.txt' && $('diffCount').textContent==='1 / 4'")
        action("合并查看")
        assert js("$('diffCount').textContent==='1 / 2'")
        js("$('reviewFilter').value='';$('reviewFilter').dispatchEvent(new Event('input'))")
        assert js("$('diffCount').textContent==='1 / 3'")
        js("$('diffFindPrev').click();$('diffFindNext').click()")
        assert js("$('reviewPath').textContent==='new.txt' && !!document.querySelector('.diff-add mark')")
        action("逐次查看")
        js("$('closeDiffFind').click()")
        js("$('openDiffFind').click();$('diffQuery').value='added';$('diffQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('diffCount').textContent==='1 / 2'"))
        js("$('diffFindNext').click()")
        assert js("!!document.querySelector('#reviewPatch .file-difference:nth-child(2) .diff-remove mark')")
        action("合并查看")
        assert js("$('diffCount').textContent==='无匹配' && !document.querySelector('#reviewPatch mark')")
        assert js("document.activeElement.textContent==='逐次查看' && $('reviewPatch').querySelectorAll('.file-difference').length===1")
        js("$('closeDiffFind').click()")
        assert js("$('reviewPatch').textContent.includes('edited again') && !$('reviewPatch').textContent.includes('added')")
        js("$('reviewPatch').querySelector('.diff-gutter').click()")
        action("添加意见")
        assert js("$('reviewNoteList').textContent.includes('合并后，变更后第 1 行')")
        js("$('reviewFiles').firstElementChild.click();$('reviewFiles').children[1].click()")
        assert js("$('reviewActions').querySelector('.merge-toggle').textContent==='逐次查看' && $('reviewPath').textContent==='new.txt'")
        action("逐次查看")
        assert js("$('reviewPatch').querySelectorAll('.file-difference').length===2 && $('reviewNoteList').textContent.includes('合并后')")
        js("$('reviewFilter').value='unicode';$('reviewFilter').dispatchEvent(new Event('input'));$('downloadTurnPatch').click()")
        patch=downloads/f"Personalbot-{turn}.patch"
        wait(lambda:patch.is_file() and patch.stat().st_size)
        assert patch.read_bytes().count(b"diff --git ")==len(samples)
        git("apply","--check",str(patch))
        git("apply","--whitespace=nowarn",str(patch))
        for name,before,after in samples:
            path=checkout/name
            expected=b"edited again\n" if name=="new.txt" else after
            assert (path.read_bytes() if path.exists() else None)==expected,name
        git("apply","--reverse","--check",str(patch))
        git("apply","--reverse","--whitespace=nowarn",str(patch))
        for name,before,after in samples:
            path=checkout/name
            assert (path.read_bytes() if path.exists() else None)==before,name
        js("$('changeReview').close();document.querySelectorAll('.file-result')[2].click()")
        wait(lambda:js("$('changeReview').open && !$('downloadTurnPatch').hidden"))
        js("$('downloadTurnPatch').click()")
        batch=downloads/f"Personalbot-{unique}.patch"
        wait(lambda:batch.is_file() and batch.stat().st_size)
        git("apply","--check",str(batch))
        git("apply","--whitespace=nowarn",str(batch))
        git("apply","--reverse","--check",str(batch))
        git("apply","--reverse","--whitespace=nowarn",str(batch))
        js("$('changeReview').close();document.querySelectorAll('.file-result')[3].click()")
        wait(lambda:js("$('changeReview').open && !$('downloadTurnPatch').hidden"))
        js("$('downloadTurnPatch').click()")
        assert js("$('notice').textContent.includes('两次写回之间') && $('reviewPatch').querySelectorAll('.diff-export').length===2")
        action("合并查看")
        assert js("$('reviewActions').querySelector('.merge-toggle').textContent==='合并查看' && $('reviewPatch').querySelectorAll('.file-difference').length===2")
        js("$('changeReview').close();document.querySelectorAll('.file-result')[4].click()")
        wait(lambda:js("$('changeReview').open && !$('downloadTurnPatch').hidden"))
        action("合并查看")
        assert js("$('reviewPatch').textContent.includes('相互抵消') && !$('reviewPatch').querySelector('.diff-export')")
        js("$('downloadTurnPatch').click()")
        assert js("$('notice').textContent.includes('没有需要导出的净改动')")
        action("逐次查看")
        assert js("$('reviewPatch').querySelectorAll('.file-difference').length===2")
        js("$('changeReview').close();operations.browseChanges('multi-step')")
        wait(lambda:js("$('changeHistory').open && !$('changeRange').hidden"))
        assert js("$('changeMatches').querySelectorAll('section').length") == 3
        js("""window.endpoint=id=>[...$('changeMatches').querySelectorAll('input')].find(f=>Number(f.value)===id);
            $('chooseRange').click()""")
        js(f"endpoint({last}).click();endpoint({first}).click()")
        assert js(f"endpoint({legacy}).disabled && !$('openRange').disabled && $('rangeHint').textContent.includes('筛选外')")
        js("$('openRange').click()")
        wait(lambda:js("$('changeReview').open && $('downloadTurnPatch').textContent==='下载范围补丁'"))
        assert js("$('reviewProgress').textContent.includes('3 轮有写回')")
        assert js("[...$('reviewFiles').children].map(b=>b.dataset.path)")==["multi-step.txt","also-included.txt"]
        assert not js("$('reviewActions').textContent.includes('审阅本轮')")
        action("合并查看")
        assert js("$('reviewPatch').textContent.includes('+finish') && !$('reviewPatch').textContent.includes('middle')")
        js("$('reviewPatch').querySelector('.diff-add button').click()")
        action("添加意见")
        js("""const n=$('reviewNoteList').querySelector('textarea');n.value='复核终值';n.dispatchEvent(new Event('input'));
            $('downloadTurnPatch').click()""")
        patch=downloads/f"Personalbot-{first}-{last}.patch"
        wait(lambda:patch.is_file() and patch.stat().st_size)
        (checkout/"multi-step.txt").write_bytes(b"start\n")
        git("apply","--check",str(patch))
        git("apply",str(patch))
        assert (checkout/"multi-step.txt").read_bytes()==b"finish\n"
        assert (checkout/"also-included.txt").read_bytes()==b"include\n"
        assert not (checkout/"foreign-file.txt").exists()
        git("apply","--reverse",str(patch))
        assert (checkout/"multi-step.txt").read_bytes()==b"start\n"
        assert not (checkout/"also-included.txt").exists()
        js("$('reviewFiles').lastElementChild.click()")
        action("核对磁盘版本")
        wait(lambda:js("document.querySelector('.disk-comparison')?.textContent.includes('删除或移走')"))
        js("$('copyReviewNotes').click()")
        assert js("$('question').value")==f"关于第 {first} 至 {last} 轮的改动：\n「multi-step.txt」（合并后，变更后第 1 行）：复核终值"
        js("operations.browseChanges('multi-step')")
        wait(lambda:js("!$('changeRange').hidden"))
        js(f"$('chooseRange').click();endpoint({first}).click();endpoint({legacy}).click();$('openRange').click()")
        wait(lambda:js("$('changeReview').open"))
        js("$('downloadTurnPatch').click()")
        assert js("$('notice').textContent.includes('缺少版本指纹')")
        js("$('backToChanges').click()")
        assert js("document.activeElement===$('openRange') && $('changeMatches').querySelectorAll(':checked').length===2")
        assert not (downloads/f"Personalbot-{first}-{legacy}.patch").exists()
        js("$('changeHistory').close();$('question').value='';$('question').dispatchEvent(new Event('input'));operations.browseChanges()")
        wait(lambda:js(f"!!endpoint({after_direct})"))
        js(f"$('chooseRange').click();endpoint({first}).click();endpoint({after_direct}).click();$('openRange').click()")
        wait(lambda:js("$('changeReview').open"))
        assert not js("$('reviewActions').textContent.includes('请助手审阅')")
        js(f"$('backToChanges').click();endpoint({after_direct}).click();endpoint({last}).click();$('openRange').click()")
        wait(lambda:js("$('changeReview').open"))
        action("请助手审阅范围")
        assert js("$('question').value")==f"/review #{first}..#{last} " and not calls
        js("$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).answer==='范围审阅完成。'"))
        assert len(calls)==1
        messages,tools=calls[0]
        assert not {"run_terminal","edit_files"}.intersection(tools)
        assert "private-terminal-result" not in str(messages)
        prompt=messages[-1]["content"]
        assert all(name not in prompt for name in ("foreign-file.txt","after.txt","legacy"))
        assert [item["turn"] for item in json.loads(prompt.splitlines()[-1])]==[first,middle,last]
        js(f"$('question').value='/review #{first}..#{after_direct}';$('composer').requestSubmit()")
        wait(lambda:js("state.turns.at(-1).detail.includes('直接命令或其他来源')"))
        assert len(calls)==1
        assert not list(root.iterdir())
    print("PASS browser patch downloads, forward and reverse Git application, unchanged original project")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

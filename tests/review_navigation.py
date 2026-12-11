import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def check_change_history(server,tid,epoch):
    def history(query=""):
        return server.dispatch("change_history",dict(topic=tid,epoch=epoch,query=query))["matches"]
    paths=["src/入口.py","src/Straße.py","src/entry.py"]
    done=dict(status="done",changes=[dict(path=p) for p in paths+[paths[0]]])
    rejected=dict(status="error",changes=[dict(path="unwritten.txt")])
    with server.db() as c:
        for name in ("index_new_changes","index_edited_changes","delete_change_paths"):
            c.execute(f"drop trigger {name}")
        c.execute("drop table turn_change_paths")
        sample=c.execute("insert into turns(topic,question,status,events) values(?,'!local','error',?)",
                         (tid,json.dumps([done,rejected]))).lastrowid
    server.initialize()
    assert history()[0]==dict(turn=sample,direct=True,paths=paths,excerpt="")
    assert history(r"SRC\STRASSE")[0]["paths"]==[paths[1]]
    assert not history("unwritten")
    with server.db() as c:
        c.execute("update turns set status='running',events=? where id=?",(json.dumps([rejected]),sample))
    assert not history("src/")
    with server.db() as c:
        c.execute("update turns set events=? where id=?",(json.dumps([done]),sample))
    assert history()[0]["paths"]==paths
    with server.db() as c:
        c.execute("update turns set status='stopped' where id=?",(sample,))
    assert history()[0]["paths"]==paths
    with server.db() as c:
        c.execute("delete from turns where id=?",(sample,))
        assert not c.execute("select 1 from turn_change_paths where turn=?",(sample,)).fetchone()
    assert not history("src/")


def exercise(tmp,package=None):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",model="fixture",base="http://127.0.0.1:1/v1"))
    root=tmp/"project"
    root.mkdir()
    tid=server.dispatch("new",dict(root=str(root)))
    changes=[]
    for path,total in (("long.txt",2100),("short.txt",3)):
        diff=f"--- {path}\n+++ {path}\n@@ -1,1 +1,{total} @@\n-old\n"
        diff+="".join(f"+new {i}\n" for i in range(1,total+1))
        changes.append(dict(path=path,action="修改",diff=diff))
    changes[1]["diff"]=("--- short.txt\n+++ short.txt\n@@ -10,3 +12,4 @@\n 相同\n-旧值\n+新值\n+额外 😀[a]*.[a]*.\n 保留\n"
                        "@@ -55 +61 @@\n-末行\n+尾行\n\\ 文件结尾无换行\n")
    events=[dict(tool="read_file",status="done",path=f"step{i}.txt") for i in range(120)]
    events.extend([dict(tool="run_terminal",status="done",command="test",output="fixture log",exit_code=0),
                   dict(tool="edit_files",status="done",changes=changes)])
    with server.db() as c:
        c.execute("insert into turns(topic,question,status,answer,events) values(?,?,'done',?,?)",
                  (tid,"替换样本","已修改",json.dumps(events)))
    request=dict(topic=tid,recent=True)
    full=server.dispatch("state",request)
    small=server.dispatch("state",dict(request,defer_diffs=True))
    turn_id=full["turns"][0]["id"]
    epoch=next(t["epoch"] for t in full["topics"] if t["id"]==tid)
    check_change_history(server,tid,epoch)
    from workspace import Change
    target=root/"comparison.txt"
    initial=b"version A"
    revision=Change(target.name,None,None,initial).preview(record=True)
    assert revision["after_size"]==len(initial)
    sample_event=dict(tool="edit_files",status="done",changes=[revision])
    with server.db() as c:
        sample=c.execute("insert into turns(topic,question,status,events) values(?,'磁盘版本','done',?)",
                         (tid,json.dumps([sample_event]))).lastrowid
    def check(**args):
        return server.dispatch("check_recorded_file",dict(topic=tid,epoch=epoch,turn=sample,path=target.name,**args))
    target.write_bytes(initial)
    assert "一致" in check(expected=revision["after_hash"])
    target.write_bytes(b"version B")
    assert "不同" in check()
    target.write_bytes(b"Z"*(3*1024*1024))
    assert "不同" in check()
    revision.pop("after_size")
    with server.db() as c:
        c.execute("update turns set events=? where id=?",(json.dumps([sample_event]),sample))
    assert "不同" in check()
    target.unlink()
    assert "删除或移走" in check()
    revision["after_hash"]=None
    with server.db() as c:
        c.execute("update turns set events=? where id=?",(json.dumps([sample_event]),sample))
    assert "仍已删除" in check(expected=None)
    target.write_bytes(b"")
    assert "重新出现" in check()
    try:
        check(expected=hashlib.sha256(initial).hexdigest())
    except server.Notice as error:
        assert "更新的写回" in str(error)
    else:
        raise AssertionError("verification accepted a stale displayed revision")
    with server.db() as c:
        c.execute("delete from turns where id=?",(sample,))
    def size(data):
        return len(json.dumps(data,ensure_ascii=False,separators=(",",":")).encode())
    assert size(full)-size(small)>20000
    for page in (small,server.dispatch("state",dict(request,defer_diffs=True,from_turn=turn_id))):
        event=page["turns"][0]["events"][-1]
        assert event["diff_event"]==121 and "diff" not in event["changes"][0]
    assert full["turns"][0]["events"][-1]["changes"]==changes
    assert server.dispatch("change_detail",dict(topic=tid,epoch=epoch,turn=turn_id,event=121))["changes"]==changes
    print(f"State payload with 2100 changed lines: {size(full)} -> {size(small)} UTF-8 bytes")
    with open_ui(tmp,server,package) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def key(name,modifiers=0):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name,modifiers=modifiers)
        def find(text,count):
            js("$('diffQuery').value="+json.dumps(text)+";$('diffQuery').dispatchEvent(new Event('input'))")
            wait(lambda:js("$('diffCount').textContent")==count)
        def jump(number,side="after"):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key="g",code="KeyG",modifiers=2,windowsVirtualKeyCode=71)
            assert js("document.activeElement.matches('#reviewPatch .line-jump input')")
            js(f"""(()=>{{const field=document.activeElement;
                field.form.querySelector('select').value='{side}';
                field.value='{number}';field.dispatchEvent(new Event('input'));field.form.requestSubmit()}})()""")
        assert js("!document.querySelector('.agent-activity .operation')")
        js("document.querySelector('.agent-activity summary').click()")
        wait(lambda:js("document.querySelectorAll('.agent-activity .operation').length===122"))
        js("document.querySelector('.agent-activity .operation:last-child details summary').click()")
        wait(lambda:js("document.querySelector('.agent-activity .operation:last-child details').textContent.includes('+new 190')"))
        js("""window.stepFilter=document.querySelector('.activity-filter input');
            window.filterSteps=text=>{stepFilter.value=text;stepFilter.dispatchEvent(new Event('input'))};
            window.visibleSteps=()=>[...document.querySelectorAll('.agent-activity .operation')].filter(row=>row.getClientRects().length).length;
            filterSteps('SHORT.TXT')""")
        assert js("visibleSteps()===1 && document.querySelector('.operation:not([hidden]) details[open]')!==null")
        js("filterSteps('fixture LOG')")
        assert js("visibleSteps()===1 && document.querySelector('.activity-filter output').textContent==='1 / 122 步'")
        js("window.copyStep=document.querySelector('.agent-activity .terminal-copy button');copyStep.focus()")
        assert js("document.activeElement===copyStep")
        events.append(dict(tool="read_file",status="done",path="last.txt"))
        with server.db() as c:
            c.execute("update turns set events=? where topic=?",(json.dumps(events),tid))
        js("refresh(active)")
        updated=js("[document.activeElement===copyStep,copyStep.isConnected,document.querySelectorAll('.agent-activity .operation').length,state.turns[0].events.length]")
        assert updated==[True,True,123,123],updated
        assert js("visibleSteps()===1 && document.querySelector('.activity-filter output').textContent==='1 / 123 步'")
        events.extend([dict(tool="run_terminal",status="done",command="build",output="fixture log",exit_code=2),
                       dict(tool="read_file",status="error",path="src/error.txt",detail="无法打开文件")])
        with server.db() as c:
            c.execute("update turns set events=? where topic=?",(json.dumps(events),tid))
        js("refresh(active)")
        assert js("visibleSteps()===2")
        js("document.querySelector('.activity-filter button').click()")
        assert js("visibleSteps()===1 && document.querySelector('.agent-activity .operation:not([hidden])').textContent.includes('build')")
        js("filterSteps('')")
        assert js("visibleSteps()===2")
        js(r"filterSteps('src\\error');stepFilter.focus()")
        assert js("visibleSteps()===1")
        key("Escape")
        assert js("visibleSteps()===125 && document.activeElement===stepFilter && !stepFilter.value")
        js("filterSteps('no results')")
        assert js("visibleSteps()===0 && document.querySelector('.activity-filter output').textContent==='0 / 125 步'")
        js("document.querySelector('.agent-activity summary').click()")
        wait(lambda:js("!document.querySelector('.agent-activity .operation')"))
        js("document.querySelector('.agent-activity summary').click()")
        wait(lambda:js("document.querySelectorAll('.agent-activity .operation').length===125"))
        assert js("visibleSteps()===0 && stepFilter.value==='no results'")
        js("document.querySelector('.agent-activity summary').click()")
        wait(lambda:js("!document.querySelector('.agent-activity .operation')"))
        js("document.querySelector('.file-result').click()")
        wait(lambda:js("$('changeReview').open"))
        assert js("$('reviewFiles').firstElementChild.textContent.includes('+2100−1')")
        def filter_files(text):
            js(f"$('reviewFilter').focus();$('reviewFilter').value='{text}';$('reviewFilter').dispatchEvent(new Event('input'))")
        filter_files('SHort txt')
        assert js("$('reviewFiles').querySelectorAll('button:not([hidden])').length===1 && $('reviewPath').textContent==='short.txt'")
        key("ArrowDown")
        key("Home")
        assert js("document.activeElement.dataset.path==='short.txt'")
        js("$('reviewUnseen').click();$('reviewActions').querySelector('.review-mark').click()")
        assert js("!$('reviewEmpty').hidden && $('reviewBody').hidden && document.activeElement===$('reviewUnseen')")
        js("$('reviewFilter').focus()")
        key("Escape")
        assert js("$('changeReview').open && !$('reviewBody').hidden && $('reviewPath').textContent==='long.txt'")
        assert js("$('reviewProgress').textContent.includes('1 / 2') && $('reviewProgress').textContent.includes('筛选出 1')")
        js("$('reviewUnseen').click();$('reviewFiles').lastElementChild.click();$('reviewActions').querySelector('.review-mark').click();$('reviewFiles').firstElementChild.click()")
        js("document.querySelector('.split-toggle').click()")
        assert js("document.querySelector('.split-toggle').getAttribute('aria-pressed')==='true'")
        key("f",2)
        assert js("document.activeElement===$('diffQuery')")
        find("NEW","1 / 2000+")
        key("F3",8)
        assert js("$('diffCount').textContent==='2000 / 2000+' && document.querySelector('#reviewPatch mark').previousElementSibling.title==='变更后第 2000 行'")
        key("Enter")
        assert js("$('diffCount').textContent==='1 / 2000+' && document.activeElement===$('diffQuery')")
        js("$('diffCase').click()")
        assert js("$('diffCount').textContent==='无匹配' && !document.querySelector('#reviewPatch mark')")
        prefix_hits=sum(str(i).startswith("2") for i in range(1,2101))
        find("new 2",f"1 / {prefix_hits}")
        js("$('diffWord').click()")
        assert js("$('diffCount').textContent==='1 / 1' && document.querySelector('#reviewPatch mark').textContent==='new 2'")
        js("$('diffWord').click();$('diffCase').click()")
        find("new 2100","1 / 1")
        assert js("$('reviewPath').textContent==='long.txt' && document.querySelector('#reviewPatch mark').textContent==='new 2100'")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("!document.querySelector('.split-toggle') && $('reviewPatch').querySelector('mark')?.textContent==='new 2100'"))
        assert js("$('changeReview').scrollWidth<=$('changeReview').clientWidth && $('reviewPatch').textContent.includes('11 / 11 页')")
        tab.call("Emulation.clearDeviceMetricsOverride")
        wait(lambda:js("!!document.querySelector('.split-preview mark')"))
        find("old","1 / 1")
        assert js("!!document.querySelector('#reviewPatch .diff-remove mark')")
        find("long.txt","无匹配")
        key("Escape")
        assert js("$('changeReview').open && $('diffFind').hidden && document.activeElement===$('openDiffFind')")
        js("document.querySelector('.split-line button').focus()")
        assert js("document.activeElement.title==='变更前第 1 行'")
        key("ArrowRight")
        assert js("document.activeElement.title==='变更后第 1 行'")
        key("ArrowDown")
        assert js("document.activeElement.title==='变更后第 2 行'")
        js("document.activeElement.click()")
        assert js("$('reviewPath').textContent.includes('变更后第 2 行')")
        jump(199)
        key("ArrowDown")
        assert js("document.activeElement.title==='变更后第 200 行' && $('reviewPatch').querySelector('.diff-pages span').textContent==='2 / 11 页'")
        key("ArrowUp")
        assert js("document.activeElement.title==='变更后第 199 行'")
        assert js("getComputedStyle(document.querySelector('.split-line')).display==='grid'")
        for _ in range(10):
            js("$('reviewPatch').querySelector('.diff-pages button:last-child').click()")
        assert js("document.querySelector('.split-line:last-child button').title==='变更后第 2100 行'")
        jump(2082)
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("!document.querySelector('.split-toggle, .split-preview') && $('changeReview').open"))
        assert js("document.activeElement.title==='变更后第 2082 行' && document.activeElement.getAttribute('aria-pressed')==='true'")
        assert js("!$('reviewNavigation').getClientRects().length && $('toggleReviewFiles').getAttribute('aria-expanded')==='false'")
        tab.call("Emulation.clearDeviceMetricsOverride")
        wait(lambda:js("!!document.querySelector('.split-preview')"))
        assert js("document.activeElement.title==='变更后第 2082 行' && $('reviewPath').textContent.includes('2082')")
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=790,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("!document.querySelector('.split-toggle')"))
        js("$('toggleReviewFiles').click()")
        assert js("!!$('reviewNavigation').getClientRects().length")
        filter_files("missing")
        assert js("!$('reviewEmpty').hidden && $('toggleReviewFiles').disabled")
        filter_files("")
        js("$('reviewFiles').lastElementChild.click()")
        assert js("!$('reviewNavigation').getClientRects().length && $('reviewPath').textContent==='short.txt'")
        assert js("$('changeReview').scrollWidth<=$('changeReview').clientWidth && $('reviewPatch').clientHeight>120")
        tab.call("Emulation.clearDeviceMetricsOverride")
        wait(lambda:js("!!document.querySelector('.split-preview')"))
        js("$('openDiffFind').click()")
        find("相同","1 / 1")
        find("[a]*.","1 / 2")
        key("Enter",8)
        assert js("$('diffCount').textContent==='2 / 2' && document.querySelector('#reviewPatch mark').previousSibling.data.endsWith('😀[a]*.')")
        js("$('closeDiffFind').click()")
        assert js("!document.querySelector('#reviewPatch mark')")
        sides=js("[...document.querySelectorAll('.split-line')].map(row=>[...row.children].map(cell=>cell.querySelector('button')?.title || ''))")
        assert sides==[["变更前第 10 行","变更后第 12 行"],["变更前第 11 行","变更后第 13 行"],
                       ["","变更后第 14 行"],["变更前第 12 行","变更后第 15 行"],["变更前第 55 行","变更后第 61 行"]]
        assert js("$('reviewPatch').textContent.includes('文件结尾无换行')")
        jump(55,"before")
        assert js("document.activeElement.title==='变更前第 55 行' && $('reviewPath').textContent.includes('变更前第 55 行')")
        jump(61)
        assert js("document.activeElement.title==='变更后第 61 行'")
        jump(32)
        assert js("document.activeElement.validationMessage.includes('没有对应行')")
        key("Escape")
        assert js("$('changeReview').open && $('reviewPath').textContent.includes('变更后第 61 行')")
        js("$('reviewFiles').firstElementChild.click()")
        js("document.querySelector('.split-toggle').click()")
        assert js("!document.querySelector('.split-preview')")
        js("$('reviewFiles').firstElementChild.focus()")
        key("ArrowDown")
        assert js("$('reviewPath').textContent==='short.txt' && document.activeElement.dataset.path==='short.txt'")
        key("Home")
        assert js("$('reviewPatch').querySelector('.diff-pages span').textContent==='1 / 11 页'")
        jump(2098)
        assert js("document.activeElement.title==='变更后第 2098 行' && $('reviewPatch').querySelector('.diff-pages span').textContent==='11 / 11 页'")
        jump(1,"before")
        assert js("document.activeElement.title==='变更前第 1 行' && $('reviewPatch').querySelector('.diff-pages span').textContent==='1 / 11 页'")
        jump(196)
        key("ArrowDown")
        assert js("document.activeElement.title==='变更后第 197 行'")
        key("ArrowUp")
        assert js("document.activeElement.title==='变更后第 196 行'")
        for _ in range(10):
            js("$('reviewPatch').querySelector('.diff-pages button:last-child').click()")
        assert js("$('reviewPatch').querySelector('.diff-pages button:last-child').disabled")
        assert js("$('reviewPatch').querySelectorAll('.diff-gutter').length < 200")
        assert js("$('reviewPatch').querySelectorAll('.diff-gutter[tabindex=\"0\"]').length===1")
        js("$('reviewPatch').querySelector('.diff-gutter').focus()")
        key("End")
        assert js("document.activeElement.title==='变更后第 2100 行'")
        js("document.activeElement.click()")
        def action(label):
            js("[...$('reviewActions').children].find(b=>b.textContent==="+json.dumps(label)+").click()")
        def write(selector,value):
            js("(()=>{const input=document.querySelector("+json.dumps(selector)+");input.value="+
               json.dumps(value)+";input.dispatchEvent(new Event('input'))})()")
        def review():
            wait(lambda:js("!!document.querySelector('.file-result')"))
            js("document.querySelector('.file-result').click()")
            wait(lambda:js("$('changeReview').open"))
        def disk(label):
            js("[...$('reviewDisk').querySelectorAll('button')].find(b=>b.textContent==="+json.dumps(label)+").click()")
        long_file=root/"long.txt"
        original="".join(f"new {i}\n" for i in range(1,2101))
        long_file.write_text(original,encoding="utf-8")
        action("查看当前文件")
        wait(lambda:js("$('reviewDisk').textContent.includes('文字一致')"))
        assert js("document.querySelector('.disk-anchor').textContent.trim()")=="2100  new 2100"
        disk("上段")
        wait(lambda:js("$('reviewDisk').textContent.includes('当前磁盘第 2073–2099 行')"))
        disk("跳到行")
        write("#reviewDisk .line-jump input","1200")
        js("$('reviewDisk').querySelector('form').requestSubmit()")
        wait(lambda:js("document.activeElement.matches('.disk-lines') && document.querySelector('.disk-anchor').textContent.trim()==='1200  new 1200'"))
        tab.call("Emulation.setDeviceMetricsOverride",width=320,height=720,deviceScaleFactor=1,mobile=True)
        wait(lambda:js("innerWidth===320"))
        assert js("!$('reviewDisk').hidden && document.querySelector('.disk-anchor').textContent.includes('1200')")
        disk("返回差异")
        assert js("document.activeElement.textContent==='查看当前文件' && $('reviewPatch').textContent.includes('11 / 11 页')")
        assert js("$('reviewPatch').querySelector('[aria-pressed=true]').title==='变更后第 2100 行'")
        tab.call("Emulation.clearDeviceMetricsOverride")
        wait(lambda:js("!!document.querySelector('.split-toggle')"))
        long_file.write_text(original.replace("new 2100","changed 2100"),encoding="utf-8")
        action("查看当前文件")
        wait(lambda:js("$('reviewDisk').textContent.includes('文字已变化')"))
        disk("返回差异")
        long_file.write_bytes(b"short\n")
        action("查看当前文件")
        wait(lambda:js("$('reviewDisk').textContent.includes('没有内容')"))
        disk("回到开头")
        wait(lambda:js("$('reviewDisk').querySelector('pre').textContent.includes('short')"))
        disk("返回差异")
        write("#question","测"*5333)
        action("在输入框引用")
        assert js("$('changeReview').open && $('question').value.length===5333")
        write("#question","")
        action("添加意见")
        assert js("document.activeElement.tagName==='TEXTAREA' && $('copyReviewNotes').disabled")
        write("#reviewNoteList textarea","核实最后一行的返回值")
        js("[...$('reviewActions').children].find(b=>b.textContent==='在输入框引用').click()")
        assert js("!$('changeReview').open && $('question').value.includes('变更后第 2100 行')")
        review()
        js("$('reviewFiles').lastElementChild.click()")
        action("添加意见")
        write("#reviewNoteList > :last-child textarea","补上空输入用例")
        tab.call("Page.reload")
        review()
        note_values="[...document.querySelectorAll('#reviewNoteList textarea')].map(e=>e.value)"
        assert js(note_values)==["核实最后一行的返回值","补上空输入用例"]
        write("#question","!echo test")
        js("$('copyReviewNotes').click()")
        assert js("$('changeReview').open && $('question').value==='!echo test'")
        write("#question","测"*5330)
        js("$('copyReviewNotes').click()")
        assert js("$('changeReview').open && $('question').value.length===5330")
        write("#question","已有草稿")
        js("$('copyReviewNotes').click()")
        result=js("$('question').value")
        assert result.startswith("已有草稿\n\n") and "long.txt」（变更后第 2100 行）：核实最后一行的返回值" in result
        assert "short.txt」：补上空输入用例" in result
        review()
        assert js("$('reviewNotes').hidden")
        action("添加意见")
        write("#reviewNoteList textarea","旧版本意见")
        js("$('reviewFiles').lastElementChild.click()")
        action("添加意见")
        write("#reviewNoteList > :last-child textarea","第二个文件保留")
        changes[0]["diff"]+="+new revision\n"
        with server.db() as c:
            c.execute("update turns set events=? where topic=?",(json.dumps(events),tid))
        tab.call("Page.reload")
        review()
        assert js(note_values)==["第二个文件保留"]
        js("$('reviewNoteList').querySelector('button').click()")
        assert js("$('reviewNotes').hidden && $('question').value")==result
        assert js("state.turns.length===1")
        js("$('changeReview').close()")
        with server.db() as c:
            for i in range(24):
                change=dict(path=f"folder/entry-{i}.txt",action="修改",diff="history example")
                c.execute("insert into turns(topic,question,status,events) values(?,?,'done',?)",
                          (tid,"!local" if i==2 else "历史操作",json.dumps([dict(tool="edit_files",status="done",changes=[change])])))
            c.execute("insert into turns(topic,question,status,events) values(?,'拒绝','done',?)",
                      (tid,json.dumps([dict(tool="edit_files",status="error",changes=[dict(path="denied.txt")])])))
        js("refresh(active)")
        js("$('question').value='/diff folder/entry-23';$('question').dispatchEvent(new Event('input'));$('send').click()")
        wait(lambda:js("$('changeHistory').open && $('changeMatches').querySelectorAll('.change-file').length===1"))
        assert js("$('changeQuery').value==='folder/entry-23' && !$('question').value && $('changeMatches').textContent.includes('entry-23.txt')")
        key("Escape")
        wait(lambda:js("$('changeMatches').querySelectorAll('section').length===20"))
        js("$('moreChanges').click()")
        wait(lambda:js("$('moreChanges').hidden && $('changeMatches').querySelectorAll('section').length===25"))
        assert js("!$('changeMatches').textContent.includes('denied.txt') && $('changeMatches').textContent.includes('直接命令')")
        js("$('changeQuery').focus()")
        key("ArrowDown")
        key("End")
        js("window.older=document.activeElement;window.historyScroll=$('changeMatches').scrollTop;older.click()")
        wait(lambda:js("$('changeReview').open && !$('backToChanges').hidden"))
        js("$('backToChanges').click()")
        assert js("$('changeHistory').open && document.activeElement===older && $('changeMatches').scrollTop===historyScroll && $('moreChanges').hidden")
        key("Home")
        key("ArrowUp")
        assert js("document.activeElement===$('changeQuery')")
        js("$('changeQuery').value='short';$('changeQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("$('changeMatches').querySelectorAll('.change-file').length===1"))
        assert js("$('changeMatches').querySelector('h3').textContent.includes('替换样本')")
        js("$('changeMatches').querySelector('.change-origin').click()")
        wait(lambda:js(f"document.activeElement.id==='question-{turn_id}' && !$('changeHistory').open"))
        js("operations.browseChanges('short')")
        wait(lambda:js("!!$('changeMatches').querySelector('.change-file')"))
        js("$('changeMatches').querySelector('.change-file').click()")
        wait(lambda:js("$('changeReview').open && $('reviewPath').textContent==='short.txt'"))
        assert not js("$('changeHistory').open")
        js("$('backToChanges').click()")
        assert js("$('changeHistory').open && $('changeQuery').value==='short' && document.activeElement.textContent==='short.txt'")
        js("document.activeElement.click()")
        wait(lambda:js("$('changeReview').open && $('reviewPath').textContent==='short.txt'"))
        other=tmp/"other-project"
        other.mkdir()
        action("查看当前文件")
        wait(lambda:js("!$('reviewDisk').hidden && !$('reviewDisk').textContent.includes('正在读取')"))
        assert not js("$('reviewDisk').querySelector('pre').textContent")
        server.dispatch("move",dict(topic=tid,root=str(other)))
        js("refresh(active)")
        assert not js("$('changeReview').open")
        assert not js("$('changeHistory').open")
        js("$('showChangeHistory').click()")
        wait(lambda:js("$('changeMatches').textContent.includes('还没有')"))
    print("PASS 2100-line keyboard review, multi-file anchored notes, reload, revision isolation and draft limits")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    options=parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),options.package)

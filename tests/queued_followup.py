import argparse
import os
from pathlib import Path
import sqlite3
import tempfile
import threading

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui
from terminal_browser import model_connection


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"] = str(tmp / "profile")
    import server

    profile=tmp/"profile/Personalbot"
    profile.mkdir(parents=True,exist_ok=True)
    with sqlite3.connect(profile/"personalbot.db") as previous:
        previous.execute("""create table followups(topic integer primary key,after_turn integer not null,epoch integer not null,
                         model text not null,text text not null,held integer not null default 0,revision text,reason text not null default '')""")
        previous.execute("insert into followups values(1,1,0,'{}','旧版待发草稿',0,'previous-revision','')")
    server.initialize()
    old=server.dispatch("state",{})["followup"]
    assert old["revision"]=="previous-revision" and old["held"] and old["text"]=="旧版待发草稿"
    server.dispatch("remove_followup",dict(topic=1,revision=old["revision"]))
    go = threading.Event()
    def model(*args):
        assert go.wait(15)
        return {"role":"assistant","content":"第一条完成"}
    with model_connection(server,None,model), open_ui(tmp,server,package) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js = tab.js
        def queue_text(text,count):
            tab.call("Input.insertText",text=text)
            js("$('send').click()")
            wait(lambda:js(f"!$('question').readOnly && !$('question').value && (state.remaining_followups?.length||0)+1==={count}"))
        try:
            js("$('question').value='第一条'; $('composer').requestSubmit()")
            wait(lambda: js("!!state.turns.at(-1)?.model_wait"))
            assert js("document.querySelector('.topic-row[data-activity=running] .topic-activity').textContent") == "正在处理"
            js("$('question').focus()")
            tab.call("Input.insertText",text="请记住：分点回答")
            assert js("$('send').getAttribute('aria-label')") == "回复后发送"
            js("$('send').click()")
            wait(lambda: js("!$('queuedMessage').hidden && $('question').value===''"))
            first=js("state.followup.revision")
            js("""window.realFetch=window.fetch; window.fetch=async(url,options)=>{
                const response=await realFetch(url,options);
                if (url==='/api/remove_followup' && response.ok) throw TypeError('lost take acknowledgement');
                return response;
            }; $('takeQueued').click()""")
            wait(lambda: js("$('queuedMessage').hidden && $('question').value==='请记住：分点回答'"))
            js("window.fetch=realFetch")
            assert js("!pendingTake(active) && $('recoverTaken').hidden")
            js("$('send').click()")
            wait(lambda: js("!$('queuedMessage').hidden"))
            assert first != js("state.followup.revision")
            try:
                server.dispatch("remove_followup",dict(topic=js("active"),revision=first))
            except server.Notice:
                pass
            else:
                raise AssertionError("a stale tab canceled the replacement message")
            tab.call("Page.reload")
            wait(lambda:js("document.querySelector('#queuedText')?.textContent==='请记住：分点回答'"))
            js("$('question').focus()")
            queue_text("中间待撤回的消息",2)
            js("$('question').focus()")
            queue_text("请记住：先给示例",3)
            js("$('queuedChoice').selectedIndex=2;$('queuedChoice').dispatchEvent(new Event('change'));$('editQueued').click()")
            assert js("$('queueEditor').open && $('queueEditText').value==='请记住：先给示例' && $('saveQueueEdit').disabled")
            js("window.editPending=value=>{$('queueEditText').value=value;$('queueEditText').dispatchEvent(new Event('input'))}")
            js("editPending('!命令')")
            assert js("$('saveQueueEdit').disabled")
            js("editPending('中'.repeat(5334))")
            assert js("$('queueEditHint').textContent.includes('超出 2 字节') && $('saveQueueEdit').disabled")
            js("editPending('请记住：先给结论');$('saveQueueEdit').click()")
            wait(lambda:js("!$('queueEditor').open && $('queuedChoice').selectedIndex===2 && $('queuedText').textContent==='请记住：先给结论'"))
            unchanged=js("api('state',{topic:active,known_queue:state.queue_stamp}).then(s=>s.queue_stamp===state.queue_stamp && !('followup' in s) && !('remaining_followups' in s))")
            assert unchanged
            stamp=js("state.queue_stamp")
            js("""window.placeAt=index=>{$('queuePosition').value=index;$('queuePosition').dispatchEvent(new Event('change'))};
                $('editQueued').click();placeAt(1)""")
            assert js("!$('queuePositionLabel').hidden && !$('saveQueueEdit').disabled && $('steerQueued').disabled")
            js("$('saveQueueEdit').click()")
            wait(lambda:js("!$('queueEditor').open && state.followup.text==='请记住：先给结论' && $('queuedChoice').selectedIndex===0"))
            assert js("state.remaining_followups.map(item=>item.text)")==["请记住：分点回答","中间待撤回的消息"]
            assert js("state.queue_stamp")!=stamp
            js("$('queuedChoice').selectedIndex=1;$('editQueued').click();placeAt(3);editPending('待保存的文字')")
            server.dispatch("edit_followup",dict(topic=js("active"),epoch=0,revision=js("state.remaining_followups[1].revision"),
                                                  text="仍然待撤回的消息"))
            js("$('saveQueueEdit').click()")
            wait(lambda:js("$('queueEditHint').textContent.includes('顺序已变化')"))
            assert js("$('queueEditor').open && $('queueEditText').value==='待保存的文字'")
            js("$('closeQueueEdit').click();refresh(active)")
            assert js("state.remaining_followups.map(item=>item.text)")==["请记住：分点回答","仍然待撤回的消息"]
            js("$('queuedChoice').selectedIndex=1;$('editQueued').click();placeAt(3);editPending('请记住：分点回答');$('saveQueueEdit').click()")
            wait(lambda:js("!$('queueEditor').open && $('queuedChoice').selectedIndex===2 && state.remaining_followups[1].text==='请记住：分点回答'"))
            stamp=js("state.queue_stamp")
            js("$('queuedChoice').selectedIndex=1;$('queuedChoice').dispatchEvent(new Event('change'));$('cancelQueued').click()")
            wait(lambda:js("$('queuedChoice').options.length===2 && !$('queuedChoice').textContent.includes('待撤回')"))
            assert js("state.queue_stamp")!=stamp
            tab.call("Page.reload")
            wait(lambda:js("document.getElementById('queuedChoice')?.options.length===2 && $('queuedStatus').textContent==='待发送 · 2'"))
            tab.call("Emulation.setDeviceMetricsOverride",width=320,height=790,deviceScaleFactor=1,mobile=True)
            assert js("document.documentElement.scrollWidth<=innerWidth && $('queuedChoice').getBoundingClientRect().right<=$('composer').getBoundingClientRect().right")
            assert js("$('takeQueued').getBoundingClientRect().top===$('cancelQueued').getBoundingClientRect().top")
            js("$('question').focus()")
            queue_text("原本排到第三条",3)
            js("$('question').value='另写的草稿';$('question').dispatchEvent(new Event('input'));$('queuedChoice').selectedIndex=2;$('queuedChoice').dispatchEvent(new Event('change'));$('editQueued').click()")
            assert js("!$('steerQueued').hidden && !$('steerQueued').disabled && $('queueEditor').scrollWidth<=$('queueEditor').clientWidth")
            js("$('queueEditText').value='/plan 不作为补充';$('queueEditText').dispatchEvent(new Event('input'))")
            assert js("$('steerQueued').disabled && !$('saveQueueEdit').disabled")
            js("$('queueEditText').value='在本轮采用这句';$('queueEditText').dispatchEvent(new Event('input'))")
            js("""window.originalFetch=window.fetch;window.fetch=async(url,opts)=>{
               const response=await originalFetch(url,opts);
               if(url==='/api/steer_wait' && response.ok) throw TypeError('lost acknowledgement');
               return response;};$('steerQueued').click()""")
            wait(lambda:js("!$('queueEditor').open && state.turns.at(-1).inputs?.[0].status==='pending' && $('queuedChoice').options.length===2"))
            assert js("state.turns.at(-1).inputs[0].text==='在本轮采用这句' && $('question').value==='另写的草稿'")
            js("window.fetch=originalFetch")
            tab.call("Emulation.clearDeviceMetricsOverride")
            original=js("active")
            js("$('new').click()")
            wait(lambda:js("state.turns.length===0"))
            assert js("document.querySelector('.topic-row[data-activity=running]').dataset.topic")==str(original)
        finally:
            go.set()
        wait(lambda:js("!document.querySelector('.topic-row[data-activity]')"))
        wait(lambda:js("document.querySelector('.topic-row[data-unread]')?.dataset.topic")==str(original))
        assert js("document.querySelector('.topic-row[data-unread] button').getAttribute('aria-label').includes('未读更新')")
        assert js("active")!=original
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('.topic-row[data-unread]')?.dataset.topic")==str(original))
        js(f"document.querySelector('[data-topic=\"{original}\"] button').click()")
        wait(lambda:js("state.turns.length===3 && state.turns[2].status==='done' && !state.followup"))
        assert js("state.turns[1].answer") == "已保存全局偏好：先给结论"
        assert js("state.turns[2].answer") == "已保存全局偏好：分点回答"
        assert js("!document.querySelector('.topic-row[data-activity]')")
        wait(lambda:js("!document.querySelector('.topic-row[data-unread]')"))
        current=js("state.turns.map(t=>t.id)")
        server.dispatch("mark_read",dict(topic=original,turn=current[0]))
        with server.db() as c:
            assert c.execute("select read_through from topics where id=?",(original,)).fetchone()[0]==current[-1]
        tid=js("active")
        go.clear()
        try:
            js("$('question').value='再来一条'; $('composer').requestSubmit()")
            wait(lambda: js("!!state.turns.at(-1)?.model_wait"))
            js("$('question').focus()")
            tab.call("Input.insertText",text="等待模型设置")
            js("$('send').click()")
            wait(lambda:js("!$('queuedMessage').hidden"))
            js("$('question').focus()")
            queue_text("同一批次的另一条",2)
            js("$('editQueued').click()")
            server.dispatch("settings",dict(provider="自定义",model="下一模型",base="http://127.0.0.1:1/v1"))
            js("$('steerQueued').click()")
            wait(lambda:js("$('queueEditHint').textContent.includes('模型连接已变化')"))
            assert js("!state.turns.at(-1).inputs?.length && !!state.followup")
            js("$('closeQueueEdit').click()")
        finally:
            go.set()
        wait(lambda:js("!$('queuedReason').hidden && $('queuedReason').textContent==='模型配置已变化'"))
        assert js("state.remaining_followups[0].held && state.remaining_followups[0].reason==='模型配置已变化'")
        js("$('editQueued').click()")
        assert js("$('steerQueued').hidden && $('queuePositionLabel').hidden")
        server.dispatch("edit_followup",dict(topic=tid,revision=js("state.followup.revision"),epoch=0,text="已在另一个标签页修改"))
        js("$('queueEditText').value='尚未保存的修改';$('queueEditText').dispatchEvent(new Event('input'));$('saveQueueEdit').click()")
        wait(lambda:js("$('queueEditHint').textContent.includes('被修改')"))
        assert js("$('queueEditor').open && $('queueEditText').value==='尚未保存的修改'")
        js("$('closeQueueEdit').click();refresh(active)")
        assert js("state.followup.held && state.followup.text==='已在另一个标签页修改'")
        js("$('queuedChoice').selectedIndex=1;$('queuedChoice').dispatchEvent(new Event('change'));$('cancelQueued').click()")
        wait(lambda:js("$('queuedChoice').hidden && $('queuedText').textContent==='已在另一个标签页修改'"))
        js("$('question').focus()")
        tab.call("Input.insertText",text="另一条草稿")
        assert js("$('takeQueued').disabled && !$('cancelQueued').disabled")
        js("$('cancelQueued').click()")
        wait(lambda:js("$('queuedMessage').hidden && $('question').value==='另一条草稿'"))
        with server.db() as c:
            running=c.execute("insert into turns(topic,question,status) values(?,'恢复样例','running')",(tid,)).lastrowid
        server.dispatch("queue_followup",dict(topic=tid,turn=running,epoch=0,text="重启后保留"))
        server.dispatch("queue_followup",dict(topic=tid,turn=running,epoch=0,text="取回时断线"))
        server.dispatch("queue_followup",dict(topic=tid,turn=running,epoch=0,text="另一页已删除"))
        server.initialize()
        after = server.dispatch("state",dict(topic=tid))
        assert len(after["turns"])==5 and after["followup"]["held"] and after["followup"]["text"]=="重启后保留"
        assert after["followup"]["reason"]=="服务已重启"
        js("$('question').value='';$('question').dispatchEvent(new Event('input'));refresh(active)")
        js("""window.realFetch=window.fetch;window.fetch=async(url,options)=>{
            if (url==='/api/remove_followup') throw TypeError('request did not arrive');
            return realFetch(url,options);
        };$('takeQueued').click()""")
        wait(lambda:js("!$('recoverTaken').hidden && $('recoverTaken').textContent==='重试取回'"))
        assert js("!$('question').value && state.followup.text==='重启后保留'")
        js("window.fetch=realFetch;$('recoverTaken').click()")
        wait(lambda:js("$('question').value==='重启后保留' && !$('question').readOnly && state.followup.text==='取回时断线'"))
        js("""$('question').value='';$('question').dispatchEvent(new Event('input'));
            window.fetch=async(url,options)=>{
                if (url==='/api/submission_received') throw TypeError('offline');
                const response=await realFetch(url,options);
                if (url==='/api/remove_followup') throw TypeError('connection ended');
                return response;
            };$('takeQueued').click()""")
        wait(lambda:js("!$('recoverTaken').hidden && !$('question').readOnly && state.followup.text==='另一页已删除'"))
        js("$('question').value='断线期间的新草稿';$('question').dispatchEvent(new Event('input'))")
        tab.call("Page.reload")
        wait(lambda:js("document.getElementById('recoverTaken')?.hidden===false"))
        assert js("$('question').value==='断线期间的新草稿' && pendingTake(active).confirmed")
        js("$('question').value='';$('question').dispatchEvent(new Event('input'));$('recoverTaken').click()")
        assert js("$('question').value==='取回时断线' && !pendingTake(active)")
        js("$('question').value='';$('question').dispatchEvent(new Event('input'))")
        server.dispatch("remove_followup",dict(topic=tid,revision=js("state.followup.revision")))
        js("$('takeQueued').click()")
        wait(lambda:js("!state.followup && !$('question').readOnly"))
        assert js("!$('question').value && !pendingTake(active) && $('recoverTaken').hidden")
    print("PASS queue, revision checks, cancel beside a draft, model-change hold, serial dispatch and restart")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),parser.parse_args().package)

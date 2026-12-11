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
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    topic=server.dispatch("state",{})["active"]
    original="\n".join(f"第 {i} 行内容" for i in range(170))+"\n最终校对标记"
    with server.db() as c:
        turn=c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                       (topic,original,"已阅读")).lastrowid
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        assert js("!document.querySelector('.long-question').open && document.querySelector('.long-question').offsetHeight<180")
        js("window.action=name=>[...document.querySelector('.question-actions').children].find(b=>b.textContent===name)")
        js("Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>window.copied=text}});action('复制提问').click()")
        assert js("window.copied")==original
        js("$('question').value='已有草稿';$('question').dispatchEvent(new Event('input'));action('放回输入框').click()")
        assert js("$('question').value")== "已有草稿"
        js("$('findTopic').click();$('searchMessages').click();$('topicQuery').value='最终校对标记';$('topicQuery').dispatchEvent(new Event('input'))")
        wait(lambda:js("!!$('topicMatches').querySelector('mark')"))
        js("$('topicMatches').querySelector('button').click()")
        wait(lambda:js(f"document.querySelector('.long-question').open && document.activeElement.id==='question-{turn}'"))
        assert js("CSS.highlights.get('message-match').values().next().value.toString()")== "最终校对标记"
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        js("document.querySelector('.long-question summary').click()")
        assert js("!document.querySelector('.long-question').open && document.documentElement.scrollWidth<=innerWidth")
        js("$('question').value='';$('question').dispatchEvent(new Event('input'));action('放回输入框').click()")
        assert js("$('question').value")==original
        assert js("state.turns.length===1 && document.activeElement===$('question')")
        tab.call("Page.reload")
        wait(lambda:js("document.querySelector('#question')?.value.endsWith('最终校对标记')"))
        assert server.dispatch("state",dict(topic=topic))["turns"][0]["question"]==original
        import attachments
        with server.db() as c:
            second=c.execute("insert into turns(topic,question,status) values(?,'核对附件','done')",(topic,)).lastrowid
            attachments.save(c,topic,second,[dict(name="old.txt",data="SGVsbG8=")],{})
            c.execute("insert into turns(topic,question,status) values(?,'!local command','done')",(topic,))
            c.execute("insert into turns(topic,question,status,origin) values(?,'分支引用','done','quote')",(topic,))
            other=c.execute("insert into turns(topic,question,status) values(?,'其他项目内容','done')",(topic,)).lastrowid
            c.execute("update turns set source_root='other' where id=?",(other,))
        tab.call("Page.reload")
        wait(lambda:js("typeof state!=='undefined' && state?.turns.length===5"))
        def key(name,code):
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name,windowsVirtualKeyCode=code)
        js("$('question').focus()")
        key("ArrowUp",38)
        assert js("$('appMentions').hidden") and js("$('question').value")==original
        js("$('question').value='';$('question').dispatchEvent(new Event('input'))")
        key("ArrowUp",38)
        assert js("$('appMentions').children.length===2 && $('appMentions').lastChild.textContent==='核对附件1 个附件'")
        assert js("$('question').getAttribute('aria-activedescendant')===$('appMentions').lastChild.id")
        key("ArrowDown",40)
        assert js("$('appMentions').hidden && !$('question').value")
        key("ArrowUp",38)
        key("ArrowUp",38)
        key("Tab",9)
        assert js("$('question').value")==original
        js("$('question').value='';$('question').dispatchEvent(new Event('input'))")
        key("ArrowUp",38)
        key("Enter",13)
        assert js("$('question').value==='核对附件' && $('pendingFiles').textContent.includes('old.txt') && state.turns.length===5")
        js("$('question').value='';$('question').dispatchEvent(new Event('input'))")
        key("ArrowUp",38)
        assert js("$('appMentions').hidden && $('pendingFiles').textContent.includes('old.txt')")
    print("PASS folded long question, full text copy, search-to-line, draft protection, mobile reuse and reload")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

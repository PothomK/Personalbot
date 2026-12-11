import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    with open_ui(tmp,server,None) as (_,entry), browser(entry,tmp/"chrome") as tab:
        js=tab.js
        first=js("active")
        tab.call("Runtime.evaluate",expression="window.peer=window.open(location.href,'second-chat'); !!peer",userGesture=True)
        wait(lambda:js("!!peer.document.querySelector('.topic-row [aria-current]')"))
        wait(lambda:js("document.hidden"))
        js("window.stateReads=0;window.realFetch=fetch;window.fetch=(url,...args)=>{if(url==='/api/state') stateReads++;return realFetch(url,...args)}")
        assert js("refresh(active,undefined,true).then(()=>stateReads)") == 0
        tab.call("Page.bringToFront")
        wait(lambda:js("stateReads>0"))
        js("peer.document.querySelector('#new').click()")
        wait(lambda:js("state.topics.length===2"))
        assert js("active")==first
        js("document.querySelector('#question').value='旧话题草稿'; $('question').dispatchEvent(new Event('input'))")
        js("peer.api('rename_topic',{topic:active,title:'改名后'})")
        wait(lambda:js("$('title').textContent==='改名后'"))
        assert js("$('question').value")=="旧话题草稿"
        js("peer.api('delete_topic',{topic:active})")
        wait(lambda:js("state.topics.length===1 && $('question').value===''"))
        assert js("active")!=first
        js("$('openSettingsMenu').click(); document.querySelector('[data-panel=appearance]').click()")
        def size(field,n):
            js(f"$('{field}Size').value='{n}'; $('{field}Size').dispatchEvent(new Event('change'))")
            wait(lambda:js(f"state.reading_sizes.{field}==={n} && !$('{field}Size').disabled"))
        size("prose",20)
        size("code",18)
        js("$('readingWidth').value='wide';$('readingWidth').dispatchEvent(new Event('change'))")
        wait(lambda:js("document.body.classList.contains('wide-reading') && !$('readingWidth').disabled"))
        assert js("document.querySelector('main').clientWidth-$('composer').offsetWidth<=80")
        tab.call("Runtime.evaluate",expression="peer.focus()",userGesture=True)
        wait(lambda:js("peer.getComputedStyle(peer.document.documentElement).getPropertyValue('--reading-code')==='18px'"))
        tab.call("Page.bringToFront")
        js("peer.close()")
        assert js("getComputedStyle(document.querySelector('.reading-preview p')).fontSize==='20px'")
        assert js("getComputedStyle(document.querySelector('.reading-preview pre')).fontSize==='18px'")
        tab.call("Page.reload")
        wait(lambda:js("document.documentElement.style.getPropertyValue('--reading-prose')==='20px'"))
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        js("$('openTopicNav').click(); $('openSettingsMenu').click()")
        wait(lambda:js("!$('appearance').hidden && $('resetReading').getClientRects().length"))
        assert js("document.documentElement.scrollWidth<=innerWidth && $('appearance').scrollWidth<390")
        js("$('resetReading').click()")
        wait(lambda:js("state.reading_sizes.prose===15 && state.reading_sizes.code===14"))
        assert server.dispatch("state",{})["reading_sizes"]==dict(prose=15,code=14)
        assert server.dispatch("state",{})["reading_width"]=="standard"
    print("PASS same-origin tab updates, independent selection and draft, active chat deletion fallback")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder))

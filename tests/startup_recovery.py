import argparse
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from local_session import browser_url
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    topic=server.dispatch("new",{})
    server.dispatch("new",{})
    if not package:
        original=server.Handler.do_GET
        failures=["/attachments.js"]

        def transient(handler):
            if handler.path in failures:
                failures.remove(handler.path)
                return handler.send_error(503)
            return original(handler)

        server.Handler.do_GET=transient
    with open_ui(tmp,server,package) as (url,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        tab.call("Page.enable")
        tab.call("Network.enable")
        if not package:
            assert not failures and js("typeof AttachmentUI==='object' && !location.hash")
            assert js("performance.getEntriesByType('navigation')[0].type")=="reload"
        js(f"select({topic})")
        js("""$('question').value='启动恢复后继续编辑';
              $('question').dispatchEvent(new Event('input'))""")
        tab.call("Page.addScriptToEvaluateOnNewDocument",source="""
            sessionStorage.setItem('countLoads',String(Number(sessionStorage.getItem('countLoads'))+1))
        """)

        def blocked(name):
            js("sessionStorage.removeItem('countLoads')")
            tab.call("Network.setBlockedURLs",urls=["*/"+name])
            tab.call("Page.reload")
            wait(lambda:js("!!document.querySelector('#startupError[open]')"))
            loads=js("sessionStorage.getItem('countLoads')")
            assert loads=="2",(name,loads)
            assert js("document.body.inert && document.activeElement.matches('#startupError button')")
            assert js("!document.querySelector('.topic-row') && !location.hash")

        def recover():
            tab.call("Network.setBlockedURLs",urls=[])
            point=js("""(()=>{
                const b=document.querySelector('#startupError button').getBoundingClientRect();
                return {x:b.x+b.width/2,y:b.y+b.height/2};
            })()""")
            for action in ("mousePressed","mouseReleased"):
                tab.call("Input.dispatchMouseEvent",type=action,button="left",clickCount=1,**point)
            wait(lambda:js("!!document.querySelector('.topic-row [aria-current]') && !document.body.inert"))
            assert js("!sessionStorage.getItem('personalbot-startup-retry') && !$('startupError').open")
            assert js("active")==topic
            assert js("!state.turns.length && typeof AttachmentUI==='object' && !$('browserLogin')")

        for asset in ("attachments.js","settings.js","app.js","sidebar.css"):
            blocked(asset)
            recover()
            assert js("$('question').value")=="启动恢复后继续编辑"
        if package:
            fresh=browser_url(url,tmp/"profile"/"Personalbot")
            tab.call("Network.setBlockedURLs",urls=["*/attachments.js"])
            tab.call("Page.navigate",url="about:blank")
            wait(lambda:js("location.href==='about:blank'"))
            tab.call("Page.navigate",url=fresh)
            wait(lambda:js("!!document.querySelector('#startupError[open]')"))
            assert js("!location.hash")
            recover()
            assert js("!$('question').value")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory),cli.parse_args().package)

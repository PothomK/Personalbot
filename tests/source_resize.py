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
    root=tmp/"repo"
    root.mkdir()
    (root/"sample.py").write_text("value = 42\n"*100,encoding="utf8")
    server.dispatch("new",dict(root=str(root)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        tab.call("Emulation.setFocusEmulationEnabled",enabled=True)
        def layout(width):
            tab.call("Emulation.setDeviceMetricsOverride",width=width,height=670,deviceScaleFactor=1,mobile=width<=780)
            js("new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(()=>r(true))))")
        def open_file():
            assert js("!$('sourceWidth').offsetWidth")
            js("browseProjectFiles('sample.py:45')")
            wait(lambda:js("!!$('workspaceFileList').querySelector('.file')"))
            js("$('workspaceFileList').querySelector('.file').click()")
            wait(lambda:js("!sourceDrawer.hidden && $('source').textContent.includes('value = 42')"))
        def key(name):
            js("$('sourceWidth').focus()")
            for kind in ("keyDown","keyUp"):
                tab.call("Input.dispatchKeyEvent",type=kind,key=name,code=name)
        def check(width):
            wait(lambda:js(f"sourceDrawer.offsetWidth==={width} && +$('sourceWidth').getAttribute('aria-valuenow')==={width}"))
            sizes=js("""[document.querySelector('main').offsetWidth,sourceDrawer.scrollWidth-sourceDrawer.clientWidth,
                document.body.scrollWidth-innerWidth,$('sourceWidth').classList.contains('resizing')]""")
            assert sizes[0]>=400 and sizes[1:] == [0,0,False],(width,sizes)

        layout(1440)
        open_file()
        initial=js("sourceDrawer.offsetWidth")
        x=js("$('sourceWidth').getBoundingClientRect().left+3")
        js("$('sourceWidth').addEventListener('pointerdown',e=>window.dragPointer=e.pointerId,{once:true})")
        tab.call("Input.dispatchMouseEvent",type="mousePressed",button="left",buttons=1,clickCount=1,x=x,y=320)
        tab.call("Input.dispatchMouseEvent",type="mouseMoved",buttons=1,x=x-12,y=320)
        js("if ($('sourceWidth').hasPointerCapture(dragPointer)) $('sourceWidth').releasePointerCapture(dragPointer)")
        tab.call("Input.dispatchMouseEvent",type="mouseMoved",buttons=1,x=x-86,y=320)
        tab.call("Input.dispatchMouseEvent",type="mouseReleased",button="left",x=x-86,y=320)
        check(initial+86)
        key("ArrowLeft")
        check(initial+102)
        key("ArrowRight")
        check(initial+86)
        tab.call("Page.reload")
        wait(lambda:js("document.getElementById('question') && typeof state!=='undefined' && state?.topics?.length"))
        open_file()
        check(initial+86)
        key("End")
        check(800)
        assert js("$('topicNavigation').offsetWidth===240")
        assert js("document.querySelector('#topicNavigation .brand span').getClientRects().length===1")
        js("$('toggleSidebar').click()")
        key("End")
        check(1040)
        js("$('toggleSidebar').click()")
        check(800)
        layout(1101)
        check(461)
        layout(781)
        check(381)
        js("$('toggleSidebar').click()")
        assert js("!$('sourceWidth').offsetWidth && !sourceDrawer.offsetWidth")
        js("$('toggleSidebar').click()")
        layout(780)
        assert js("$('sourceSheet').open && !$('sourceWidth').offsetWidth")
        layout(1440)
        check(800)
        key("Home")
        check(344)
        key("Enter")
        check(initial)
        assert js("!localStorage.getItem('personalbot-source-width')")
        js("$('closeSource').click()")
        assert js("!$('sourceWidth').offsetWidth && $('topicNavigation').offsetWidth===370")
    print("PASS source panel drag, keyboard sizing, saved width, three-column limits and mobile sheet")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

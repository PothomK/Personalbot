import argparse
import base64
import json
import os
from pathlib import Path
import tempfile

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui


def exercise(tmp,package,captures):
    os.environ["LOCALAPPDATA"]=str(tmp/"profile")
    import server
    server.initialize()
    server.dispatch("settings",dict(provider="自定义",base="http://127.0.0.1:1/v1",model="fixture"))
    repo=tmp/"sample"
    repo.mkdir()
    tid=server.dispatch("new",dict(root=str(repo)))
    answer="已把默认值改为 2。\n\n```python\n# 本机示例\ndef count():\n    return 2\n```"
    diff="--- main.py\n+++ main.py\n@@ -1 +1 @@\n-return 1\n+return 2\n"
    events=[dict(status="done",tool="edit_files",changes=[dict(path="main.py",action="修改",diff=diff)])]
    with server.db() as c:
        c.execute("insert into turns(topic,question,answer,events,status) values(?,?,?,?,'done')",
                  (tid,"修改默认值",answer,json.dumps(events)))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def capture(name):
            if captures:
                captures.mkdir(exist_ok=True,parents=True)
                (captures/name).write_bytes(base64.b64decode(tab.call("Page.captureScreenshot",format="png")["data"]))
        def emulated(value):
            tab.call("Emulation.setEmulatedMedia",features=[dict(name="prefers-color-scheme",value=value)])
        def scheme(value):
            wait(lambda:js("getComputedStyle(document.body).colorScheme")==value)
        def settings():
            js("$('openSettingsMenu').click();document.querySelector('[data-panel=appearance]').click()")
        def set_theme(value):
            js(f"$('readingTheme').value='{value}';$('readingTheme').dispatchEvent(new Event('change'))")
            wait(lambda:js(f"state.reading_theme==='{value}' && !$('readingTheme').disabled"))
        js("""window.contrast=selector=>{
            const el=document.querySelector(selector),c=document.createElement('canvas').getContext('2d');
            const fill=color=>{c.fillStyle=color;c.fillRect(0,0,1,1)};
            const lum=()=>{const [r,g,b]=Array.from(c.getImageData(0,0,1,1).data).map(n=>{
                const x=n/255;return x<=.04045?x/12.92:((x+.055)/1.055)**2.4
            });return .2126*r+.7152*g+.0722*b};
            const parents=[];for(let p=el;p;p=p.parentElement)parents.unshift(p);
            fill('white');parents.forEach(p=>fill(getComputedStyle(p).backgroundColor));
            const background=lum();fill(getComputedStyle(el).color);const text=lum();
            return (Math.max(background,text)+.05)/(Math.min(background,text)+.05);
        }""")
        emulated("light");scheme("dark")
        settings();set_theme("system");scheme("light")
        for selector in ("#settingsHeading","#appearance label","#readingTheme","#resetReading"):
            ratio=js(f"contrast('{selector}')")
            assert ratio>=4.5,(selector,ratio)
        capture("浅色-设置.png")
        emulated("dark");scheme("dark")
        set_theme("light");scheme("light")
        js("$('settingsBack').click()")
        for selector in ("#title","#projectSection h2",".group-add",".fold-icon","#chat .user",".markdown-answer p",".syntax-comment",".syntax-keyword","#topicModel","#composer #access"):
            ratio=js(f"contrast('{selector}')")
            assert ratio>=4.5,(selector,ratio)
        capture("浅色-桌面对话.png")
        js("document.querySelector('.file-result').click()")
        wait(lambda:js("$('changeReview').open"))
        for selector in ("#reviewPath","#reviewFiles [aria-current]",".diff-add",".diff-remove"):
            ratio=js(f"contrast('{selector}')")
            assert ratio>=4.5,(selector,ratio)
        capture("浅色-文件差异.png")
        js("$('changeReview').close()")
        tab.call("Page.reload")
        wait(lambda:js("document.documentElement.dataset.theme==='light'"))
        scheme("light")
        tab.call("Emulation.setDeviceMetricsOverride",width=390,height=844,deviceScaleFactor=1,mobile=True)
        assert js("document.documentElement.scrollWidth<=innerWidth")
        capture("浅色-窄屏对话.png")
        js("$('openTopicNav').click()")
        settings();js("$('resetReading').click()");scheme("dark")
        assert server.dispatch("state",dict(topic=tid))["reading_theme"]=="dark"
    print("PASS explicit and system themes, live OS changes, reload, mobile, reset, and measured chat/settings/diff text contrast")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    cli.add_argument("--screenshots",type=Path)
    options=cli.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),options.package,options.screenshots)

import json
import os
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import urllib.request

from attachment_flow import Chrome
from browser_flow import connect, wait
from local_session import browser_url
from release_upgrade import digest, release


@contextmanager
def browser(url, profile):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    process = subprocess.Popen([
        str(chrome), "--headless=new", "--no-first-run", "--disable-background-networking",
        "--window-size=1400,1000", "--remote-debugging-port=0", "--user-data-dir="+str(profile), "about:blank",
    ], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port = wait(lambda: (profile/"DevToolsActivePort").read_text().splitlines()[0])
        def page():
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/list") as response:
                return next((tab for tab in json.load(response) if tab["type"]=="page" and tab["url"]=="about:blank"), None)
        with connect(wait(page)["webSocketDebuggerUrl"], proxy=None) as ws:
            chrome_tab = Chrome(ws)
            navigation=chrome_tab.call("Page.navigate",url=url)
            if navigation.get("errorText"):
                raise AssertionError("Workbench navigation failed: "+navigation["errorText"])
            wait(lambda: chrome_tab.js("!!document.querySelector('.topic-row [aria-current]')"))
            yield chrome_tab
    finally:
        process.terminate()
        process.wait(timeout=15)


def fixture(api, data, project, other):
    api("settings", provider="自定义", model="fixture", base="http://127.0.0.1:1/v1")
    result = {}
    with sqlite3.connect(data/"Personalbot/personalbot.db") as c:
        for group, root in (("independent", None), ("workspace", str(project))):
            for name in "CBA":
                tid = api("state")["active"] if group=="independent" and name=="C" else api("new", root=root)
                result[group,name] = tid
                c.execute("update topics set title=? where id=?", (name, tid))
                c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                          (tid, "Question "+group+name, "History "+group+name))
                c.commit()
    api("new", root=str(other))
    api("select", topic=result["independent","A"])
    return result


def order(tab):
    return tab.js("""({
        groups: [...document.querySelectorAll('.group-toggle')].map(b=>b.title),
        topics: [...document.querySelectorAll('.topic-row')].map(r=>r.dataset.topic)
    })""")


def verify_selection(tab, tid, group, name, expected):
    wait(lambda: tab.js("document.querySelector('.msg:not(.user)')?.textContent") == "History "+group+name)
    assert tab.js("document.querySelector('#title').textContent") == name
    assert tab.js("document.querySelector('.msg.user').textContent") == "Question "+group+name
    selected = tab.js("""[...document.querySelectorAll('.topic-row button[aria-current="page"]')]
                         .map(b=>b.parentElement.dataset.topic)""")
    assert selected == [str(tid)], selected
    assert order(tab) == expected
    row = tab.js("""[...document.querySelectorAll('.topic-row')].map(r=>({
        id:r.dataset.topic, color:getComputedStyle(r).backgroundColor, hovered:r.matches(':hover')
    }))""")
    current = next(r for r in row if r["id"]==str(tid))
    assert not current["hovered"] and current["color"] != "rgba(0, 0, 0, 0)", current
    assert all(r["color"]!=current["color"] for r in row if r["id"]!=str(tid)), row


def click_topic(tab, tid):
    selector = f'[data-topic="{tid}"] button:first-child'
    point = tab.js("""(()=>{const b=document.querySelector("""+json.dumps(selector)+""");
        b.scrollIntoView({block:'nearest'});const r=b.getBoundingClientRect();
        return {x:r.left+r.width/2,y:r.top+r.height/2}})()""")
    for event in ("mousePressed","mouseReleased"):
        tab.call("Input.dispatchMouseEvent", type=event, button="left", clickCount=1, **point)
    tab.call("Input.dispatchMouseEvent", type="mouseMoved", x=700, y=80)


def exercise(package, temp):
    data = temp/"user-data"
    project, other = temp/"group-one", temp/"group-two"
    project.mkdir()
    other.mkdir()
    for phase in range(3):
        with release(package,temp/f"install-{phase}",data) as (api,url):
            if phase==0:
                ids = fixture(api,data,project,other)
            signed = (temp/f"install-{phase}/Personalbot/app/ui_auth.py").exists()
            entry = browser_url(url,data/"Personalbot") if signed else url
            with browser(entry,temp/f"chrome-{phase}") as tab:
                if phase==0:
                    expected = order(tab)
                    assert len(expected["groups"])==2
                    for group in ("independent","workspace"):
                        subset = {str(ids[group,n]) for n in "ABC"}
                        assert [i for i in expected["topics"] if i in subset] == [str(ids[group,n]) for n in "ABC"]
                else:
                    previous = "independent" if phase==1 else "workspace"
                    verify_selection(tab,ids[previous,"B"],previous,"B",expected)
                    print("PASS restart restores",previous,"B with the same sidebar order")
                if phase<2:
                    group = "independent" if phase==0 else "workspace"
                    for name in "CB":
                        tid = ids[group,name]
                        click_topic(tab,tid)
                        verify_selection(tab,tid,group,name,expected)
                    print("PASS",group,"A/B/C: click C then B, stable groups and rows, unique highlight after mouse leaves, matching history")
    print("SHA256",digest(package))


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
        exercise(Path(sys.argv[1]).resolve(), Path(tmp).resolve())

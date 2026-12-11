from pathlib import Path
import sqlite3
import sys
import tempfile

from browser_flow import wait
from local_session import browser_url
from release_upgrade import release
from sidebar_selection import browser


def exercise(package, temp):
    data = temp / "profile"
    project = temp / "project"
    project.mkdir()
    marker = project / "keep.txt"
    marker.write_text("keep")
    with release(package,temp / "install",data) as (api,url):
        api("settings",provider="自定义",model="fixture",base="http://127.0.0.1:1/v1")
        ids = []
        for title in ("第一条","第二条","第三条"):
            tid = api("new",root=str(project))
            api("rename_topic",topic=tid,title=title)
            ids.append(tid)
        with sqlite3.connect(data / "Personalbot/personalbot.db") as c:
            c.execute("insert into turns(topic,question,answer,status) values(?,?,?,'done')",
                      (ids[0],"question","history"))
        entry = browser_url(url,data / "Personalbot")
        with browser(entry,temp / "chrome") as tab:
            js = tab.js

            def menu(label):
                point = js("""(()=>{const r=document.querySelector('.group-name').getBoundingClientRect();
                    return {x:r.left+r.width/2,y:r.top+r.height/2}})()""")
                for event in ("mousePressed","mouseReleased"):
                    tab.call("Input.dispatchMouseEvent",type=event,button="right",clickCount=1,**point)
                wait(lambda: js("$('topicMenu').matches(':popover-open')"))
                js(f"[...$('topicMenu').children].find(b=>b.textContent==='{label}').click()")

            def archive_action(title,label):
                js(f"""[...document.querySelectorAll('.archived-chat')].find(row=>
                    row.querySelector('strong').textContent==='{title}')
                    .querySelector('.archive-{'restore' if label=='恢复' else 'remove'}').click()""")

            js("document.querySelector('.group-toggle').click()")
            menu("重命名")
            js("$('renameInput').value='项目别名'; $('renameForm').requestSubmit()")
            wait(lambda: js("document.querySelector('.group-name').textContent") == "项目别名")
            assert js("document.querySelector('.group-toggle').getAttribute('aria-expanded')") == "false"
            js("location.reload()")
            wait(lambda: js("document.querySelector('.group-name')?.textContent") == "项目别名")
            menu("归档")
            js("$('confirmDelete').click()")
            wait(lambda: js("!$('deleteDialog').open && !$('projects').children.length"))
            js("""$('openSettingsMenu').click(); document.querySelector('[data-panel=archivedChats]').click()""")
            assert js("document.querySelectorAll('.archived-chat').length") == 3
            archive_action("第一条","恢复")
            wait(lambda: js("document.querySelectorAll('.archived-chat').length") == 2)
            assert js("document.activeElement.classList.contains('archive-restore')")
            assert api("state",topic=ids[0])["turns"][0]["answer"] == "history"
            archive_action("第二条","删除")
            js("$('deleteDialog').querySelector('[data-close]').click()")
            wait(lambda:js("document.activeElement.classList.contains('archive-remove')"))
            assert js("document.querySelectorAll('.archived-chat').length") == 2
            archive_action("第二条","删除")
            js("$('confirmDelete').click()")
            wait(lambda: js("!$('deleteDialog').open && document.querySelectorAll('.archived-chat').length===1"))
            js("$('settingsBack').click()")
            assert js("document.querySelector('.group-name').textContent") == "项目别名"
            menu("删除")
            assert "2 条对话" in js("$('deleteDetail').textContent")
            js("$('confirmDelete').click()")
            wait(lambda: js("!$('deleteDialog').open && !$('projects').children.length"))
            assert not set(ids).intersection(t["id"] for t in api("state")["topics"])
            assert marker.read_text() == "keep"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(sys.argv[1]).resolve(),Path(folder))
    print("PASS packaged workspace and archive interactions")

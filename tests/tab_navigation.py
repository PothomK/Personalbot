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
    first=server.dispatch("state",{})["active"]
    second=server.dispatch("new",{})
    third=server.dispatch("new",{})
    server.dispatch("select",dict(topic=first))
    with open_ui(tmp,server,package) as (_,entry),browser(entry,tmp/"chrome") as tab:
        js=tab.js
        def showing(topic):
            wait(lambda:js(f"typeof active!=='undefined' && active==={topic} && !pendingSelection"))
        def choose(topic):
            js(f"document.querySelector('.topic-row[data-topic=\"{topic}\"] button').click()")
            showing(topic)
        def draft(value):
            js(f"$('question').value='{value}';$('question').dispatchEvent(new Event('input'))")
        showing(first)
        draft("第一个草稿")
        choose(second)
        draft("第二个草稿")
        tab.call("Runtime.evaluate",expression="window.peer=window.open(location.href,'peer');!!peer",userGesture=True)
        wait(lambda:js("!!peer.document.querySelector('.topic-row [aria-current]')"))
        js(f"peer.select({third})")
        tab.call("Page.bringToFront")
        tab.call("Page.reload")
        wait(lambda:js("!!document.querySelector('.topic-row [aria-current]')"))
        assert js("active") == second, "reload followed the other tab's selection"
        assert js("$('question').value")=="第二个草稿"
        choose(third)
        js("history.back()")
        showing(second)
        assert js("$('question').value")=="第二个草稿"
        js("history.back()")
        showing(first)
        assert js("$('question').value")=="第一个草稿"
        js("history.go(2)")
        showing(third)
        js(f"api('delete_topic',{{topic:{second}}})")
        js("history.back()")
        wait(lambda:js("history.state?.topic===active && active!=="+str(second)+" && !state.topics.some(t=>t.id==="+str(second)+")"))
        assert js("location.hash==='' && location.search===''")
        assert js("Object.keys(history.state).sort()")==["scope","topic"]
        assert js("!JSON.stringify(history.state).includes(sessionStorage.getItem('personalbot-ui-session'))")
    print("PASS per-tab reload, native back/forward, restored drafts and deleted destination recovery")


if __name__=="__main__":
    cli=argparse.ArgumentParser()
    cli.add_argument("--package",type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),cli.parse_args().package)

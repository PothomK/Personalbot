from pathlib import Path
import tempfile
import sys

from browser_flow import wait
from local_session import browser_url
from release_upgrade import release
from sidebar_selection import browser


def exercise(folder, old, new):
    data = folder/"data"
    with release(old,folder/"old",data) as (api,_):
        tid = api("state")["active"]
        api("chat",topic=tid,text="记住：验收时保持简短")
        wait(lambda:api("state",topic=tid)["turns"][-1]["status"]=="done")
        previous = api("state",topic=tid)
    with release(new,folder/"new",data) as (api,url):
        current = api("state",topic=tid)
        assert current["prefs"]==previous["prefs"]
        for before,after in zip(previous["topics"],current["topics"],strict=True):
            assert all(after[k]==v for k,v in before.items())
            assert after["pinned"]==before.get("pinned",0)
        before,after = previous["turns"][0],current["turns"][0]
        assert all(after[k]==v for k,v in before.items()) and after["origin"]=="local"
        with browser(browser_url(url,data/"Personalbot"),folder/"chrome") as tab:
            assert "验收时保持简短" in tab.js("document.querySelector('#chat').textContent")
        assert api("channel_state")["accounts"]==[]
    print("PASS existing V4 ZIP -> chat ZIP: same topic, preference and turn visible in Chrome")


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder),Path(sys.argv[1]).resolve(),Path(sys.argv[2]).resolve())


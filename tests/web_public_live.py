"""Explicit online acceptance probe. Real Windows WebUI + public search/reading, no model."""
import json
import os
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path
from zipfile import ZipFile

from websockets.sync.client import connect
from attachment_flow import Chrome, wait
from local_session import api_headers, browser_url


def exercise(temp, release=None):
    env = dict(os.environ, LOCALAPPDATA=str(temp / "data"))
    app = [sys.executable, str(Path(__file__).resolve().parents[1] / "app/server.py")]
    if release:
        with ZipFile(release) as archive:
            archive.extractall(temp / "extracted")
        app = [str(temp / "extracted/Personalbot/Personalbot.exe")]
        env.update(PATH=os.environ["SystemRoot"] + "/System32", PYTHONHOME="invalid", PYTHONPATH="invalid")
    server = subprocess.Popen(app + ["--no-browser"], env=env, cwd=temp)
    chrome = None
    try:
        url = wait(lambda: (temp / "data/Personalbot/instance.txt").read_text())
        profile = temp / "chrome"
        chrome = subprocess.Popen([r"C:\Program Files\Google\Chrome\Application\chrome.exe", "--headless=new",
                                   "--disable-gpu", "--disable-extensions", "--no-first-run", "--disable-background-networking",
                                   "--remote-debugging-port=0", "--user-data-dir=" + str(profile), browser_url(url,temp/"data/Personalbot")],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        port = wait(lambda: (profile / "DevToolsActivePort").read_text().splitlines()[0])
        def target():
            with urllib.request.urlopen("http://127.0.0.1:" + port + "/json/list") as response:
                return next((item for item in json.load(response) if item["url"] == url + "/"), None)
        tab = wait(target)
        with connect(tab["webSocketDebuggerUrl"], proxy=None) as socket:
            js = Chrome(socket).js
            wait(lambda: js("Boolean(document.querySelector('#config')?.hidden === false && document.querySelector('#openWebTools'))"))
            js("$('settingsBack').click();$('openWebTools').click()")
            wait(lambda: js("!$('webToolsDialog').hidden && !$('webToolsDialog').inert"))
            assert js("$('webProvider').value === 'bing' && !$('webEnabled').checked")
            assert js("Array.from($('webProvider').options, option=>option.value)") == ["bing", "brave"]
            js("$('webEnabled').click();"
               "$('webQuery').value='site:docs.python.org unittest';$('webSearchForm').requestSubmit()")
            wait(lambda: js("!$('webQuery').disabled"), 60)
            print("SEARCH", js("$('webReport').textContent")[:550], flush=True)
            assert js("$('webReport').textContent.includes('仅取得搜索摘要')")
            found = js("Array.from($('webReport').querySelectorAll('a')).find(a => a.hostname === 'docs.python.org' && a.pathname.includes('unittest'))?.href")
            assert found, "Actual search output did not include the official documentation."
            js("$('webUrl').value=" + json.dumps(found) + ";$('webReadForm').requestSubmit()")
            wait(lambda: js("!$('webUrl').disabled"), 65)
            report = js("$('webReport').textContent")
            print("READ", report[:510], "…", report[-70:], flush=True)
            assert "已读取正文" in report and "unittest" in report and found in report
            assert js("$('webReport').querySelector('details div').textContent").startswith("本机")
            assert js("$('webReport').querySelector('pre').textContent.length") > 150
            js("$('webUrl').value='http://127.0.0.1:80';$('webReadForm').requestSubmit()")
            wait(lambda: js("!$('webUrl').disabled"), 15)
            assert "已阻止" in js("$('webReport').textContent")
            print("PRIVATE ADDRESS REJECTED", flush=True)
    finally:
        if (temp/"data/Personalbot/instance.txt").exists():
            req = urllib.request.Request(url+"/api/quit",data=b"{}",headers=api_headers(url,temp/"data/Personalbot"))
            urllib.request.urlopen(req,timeout=5).close()
        for proc in (chrome, server):
            if proc and proc.poll() is None:
                proc.terminate()
                proc.wait(timeout=15)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="personalbot-live-web-", ignore_cleanup_errors=True) as path:
        exercise(Path(path), sys.argv[1] if len(sys.argv) > 1 else None)

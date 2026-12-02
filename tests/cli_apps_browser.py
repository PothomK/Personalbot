"""Exercise the CLI Apps catalog with Chrome, genuine UI confirmations, and local Docker."""
import json
import os
from pathlib import Path
import sys
import tempfile
import urllib.request

from browser_flow import connect, wait
from terminal_browser import test_ui as browser
from terminal_docker import cleanup_test_volumes

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


class Page:
    def __init__(self, ws):
        self.ws = ws
        self.seq = 0
        self.confirms = []
        self.expected = None
        self.call("Page.enable")
        self.call("Emulation.setDeviceMetricsOverride", width=1440, height=960, deviceScaleFactor=1, mobile=False)

    def call(self, method, **params):
        self.seq += 1
        seq = self.seq
        self.ws.send(json.dumps(dict(id=seq, method=method, params=params)))
        while True:
            packet = json.loads(self.ws.recv(timeout=15))
            if packet.get("method") == "Page.javascriptDialogOpening":
                msg = packet["params"]["message"]
                accept = self.expected is not None and all(v in msg for v in self.expected)
                self.seq += 1
                self.ws.send(json.dumps(dict(id=self.seq, method="Page.handleJavaScriptDialog",
                                             params=dict(accept=accept))))
                assert accept, ("Unexpected confirmation", msg)
                self.confirms.append(msg)
                self.expected = None
            if packet.get("id") == seq:
                if "error" in packet:
                    raise AssertionError(packet["error"])
                return packet["result"]

    def js(self, expression):
        response = self.call("Runtime.evaluate", expression=expression, returnByValue=True)
        if "exceptionDetails" in response:
            raise AssertionError(response["exceptionDetails"])
        return response["result"].get("value")

    def until(self, expression):
        try:
            return wait(lambda: self.js(expression), 45)
        except AssertionError:
            print("Waiting for", expression, "status", self.js(
                "document.querySelector('.ext-message')?.textContent"), flush=True)
            print(self.js("document.body.innerText.slice(0,1000)"), flush=True)
            raise

    def click(self, expression):
        elem = f"({expression})"
        self.until(f"{elem} && !{elem}.disabled")
        rect = self.js(f"""(() => {{const e={elem};e.scrollIntoView({{block:'center'}});
            const r=e.getBoundingClientRect();return [r.x+r.width/2,r.y+r.height/2]}})()""")
        for kind in ("mousePressed", "mouseReleased"):
            self.call("Input.dispatchMouseEvent", type=kind, x=rect[0], y=rect[1], button="left", clickCount=1)


def check(folder):
    import server
    server.initialize()
    project = folder / "project"
    project.mkdir()
    tid = server.dispatch("new", dict(root=str(project)))
    with server.db() as c:
        stored_root = c.execute("select root from topics where id=?", (tid,)).fetchone()[0]
    row = "[...document.querySelectorAll('article')].find(e=>e.querySelector('h3')?.textContent==='Python')"

    def control(label):
        return f"({row})?.querySelector('[aria-label={json.dumps(label)}]')"

    def text(selector, label):
        return f"[...document.querySelectorAll({json.dumps(selector)})].find(b=>b.textContent.trim()==={json.dumps(label)})"

    with browser(folder, None, server) as (url, _):
        profile = folder / "chrome"
        port = wait(lambda: (profile / "DevToolsActivePort").read_text().splitlines()[0])
        target = wait(lambda: next((tab for tab in json.load(urllib.request.urlopen(
            "http://127.0.0.1:" + port + "/json/list")) if tab["url"] == url), None))
        with connect(target["webSocketDebuggerUrl"], proxy=None) as ws:
            page = Page(ws)
            page.until(f"typeof state!=='undefined' && state?.active==={tid}")
            page.click("$('settings')")
            page.click("$('terminal-detect')")
            page.until("$('terminal-result').textContent.includes('检测通过')")
            page.js("$('config').close()")
            page.click("$('extensionsOpen')")
            page.expected = (stored_root, "断网执行", "--help", "确认安装")
            page.click(control("安装应用"))
            page.click(control("在此工作区启用"))
            page.click(text("button", "返回聊天"))
            assert page.until("$('question').value.startsWith('@python ')")
            assert page.js("state.turns.length") == 0
            page.click("$('extensionsOpen')")
            page.click(control("应用已就绪"))
            page.click(text("[role=menuitem]", "测试应用"))
            page.until("document.querySelector('.ext-message')?.textContent.includes('退出码 0')")
            page.click(control("应用已就绪"))
            page.expected = (stored_root, "断网执行", "--help", "确认更新")
            page.click(text("[role=menuitem]", "更新应用"))
            page.until("document.querySelector('.ext-message')?.textContent.includes('已更新')")
            page.expected = (stored_root, "断网执行", "确认卸载")
            page.click(control("卸载应用"))
            page.until("document.querySelector('.ext-message')?.textContent.includes('已从当前工作区卸载')")
            page.until(f"Boolean({control('安装应用')})")
            assert len(page.confirms) == 3
            print("Chrome + Docker: install, enable, @composer draft, --help, update, uninstall passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="personalbot-cli-ui-", ignore_cleanup_errors=True) as tmp:
        os.environ["LOCALAPPDATA"] = str(Path(tmp) / "profile")
        try:
            check(Path(tmp))
        finally:
            cleanup_test_volumes(tmp)

import argparse
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
from unittest.mock import patch

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def check_restart():
    import terminal
    assert terminal.config()["state"] == "unchecked"
    assert terminal.config()["previously_verified"]
    with patch.object(terminal, "probe") as probe, patch.object(terminal, "execute") as execute:
        with terminal.context(None, None):
            terminal.run(Path.cwd(), "echo ready")
            terminal.run(Path.cwd(), "echo ready")
        probe.assert_called_once()
        assert execute.call_count == 2


class Greeting(BaseHTTPRequestHandler):
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert self.path == "/v1/chat/completions" and body["model"] == "fixture"
        reply = {"choices": [{"message": {"role": "assistant", "content": "你好"}}]}
        self.send_response(200)
        self.end_headers()
        self.wfile.write(json.dumps(reply).encode())

    def log_message(self, *args):
        pass


def check(root, package, require_ready=False):
    os.environ["LOCALAPPDATA"] = str(root / "profile")
    import server
    import terminal
    if not package:
        server.initialize()
    entered = threading.Event()
    release = threading.Event()
    calls = []

    def probe():
        calls.append(True)
        if len(calls) == 1:
            entered.set()
            if not release.wait(25):
                raise RuntimeError("Test timed out")
            with patch.object(Path, "is_file", return_value=False):
                terminal.launcher()
        if len(calls) == 2:
            with patch.object(Path, "is_file", lambda path: path.name == "WindowsSandbox.exe"):
                terminal.launcher()

    with ExitStack() as stack:
        endpoint = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Greeting))
        threading.Thread(target=endpoint.serve_forever, daemon=True).start()
        stack.callback(endpoint.shutdown)
        if not package:
            stack.enter_context(patch.object(terminal, "probe", probe))
        with open_ui(root, server, package) as (_, url), browser(url, root / "chrome") as tab:
            js = tab.js
            wait(lambda: js("!$('config').hidden"))
            js(f"""$('provider').value='自定义'; $('provider').onchange();
                $('base').value='http://127.0.0.1:{endpoint.server_port}/v1';
                $('model').value='fixture'; $('configForm').requestSubmit()""")
            wait(lambda: js("$('testResult').textContent.includes('已保存')"))
            js("$('settingsBack').click()")
            js("$('question').value='你好'; $('question').dispatchEvent(new Event('input'))")
            assert js("state.sandbox.state === 'unchecked' && !$('send').disabled")
            wait(lambda: js("!!$('terminalStatus').querySelector('button')"))
            assert "检查沙盒设置" in js("$('terminalStatus').textContent")
            js("[...$('terminalStatus').querySelectorAll('button')].find(b=>b.textContent==='先聊天').click()")
            assert js("$('terminalStatus').hidden")
            tab.send("你好")
            wait(lambda: js("state.turns.at(-1)?.status === 'done'"))
            assert js("state.turns.at(-1).answer === '你好'")
            assert js("state.sandbox.state === 'unchecked'") and not calls

            tab.send("!echo ready")
            if not package:
                assert entered.wait(10)
                wait(lambda: js("state.sandbox.state === 'checking'"))
                release.set()
            wait(lambda: js("state.turns.length===2 && state.turns[1].status !== 'running'"), 180)
            if js("state.sandbox.state === 'failed'"):
                assert not require_ready, js("state.sandbox.reason")
                js("$('question').value='还可以聊天吗'; $('question').dispatchEvent(new Event('input'))")
                assert js("state.turns[1].status === 'error' && !$('send').disabled")
                if not package:
                    assert js("state.sandbox.setup_action === 'features'")
                    js("$('terminalStatus').querySelector('button').click()")
                    assert "打开 Windows 功能" in js("$('sandboxChecks').textContent")
                    js("$('settingsBack').click()")
                tab.send("还可以聊天吗")
                wait(lambda: js("state.turns.length===3 && state.turns[2].status==='done'"))
                if not package:
                    assert len(calls) == 1
                js("$('terminalStatus').querySelector('button').click()")
                retry = "[...$('sandboxChecks').querySelectorAll('button')].find(b=>b.textContent==='复检').click()"
                js(retry)
                wait(lambda: js("$('terminalStatus').textContent.includes('第 1 次检查')"), 180)
                if not package:
                    assert "未通过" in js("$('terminalStatus').textContent")
                    assert js("state.sandbox.setup_action === 'client'")
                    with patch.object(terminal.subprocess, "Popen") as launch:
                        js("[...$('sandboxChecks').querySelectorAll('button')].find(b=>b.textContent==='打开 Windows 沙盒').click()")
                        wait(lambda: launch.called)
                        launch.assert_called_once_with([str(Path(os.environ["SystemRoot"]) / "System32/WindowsSandbox.exe")])
                    js(retry)
                    wait(lambda: js("$('terminalStatus').textContent.includes('第 2 次检查已通过')"))
                    assert len(calls) == 3
            else:
                assert package and js("state.sandbox.state==='passed' && state.turns[1].status==='done'")
                assert js("state.turns[1].events.some(e=>e.exit_code===0 && e.output.trim()==='ready')")
                print("PASS packaged Windows Sandbox command returned ready, exit 0")
        if package and require_ready:
            with open_ui(root, server, package) as (_, url), browser(url, root / "chrome-restart") as tab:
                assert tab.js("state.sandbox.state === 'unchecked' && state.sandbox.previously_verified")
                assert tab.js("$('terminalStatus').hidden && $('config').hidden")
                tab.send("!echo restart-ok")
                wait(lambda: tab.js("state.turns.length===3 && state.turns[2].status!=='running'"), 180)
                assert tab.js("state.sandbox.state==='passed' && state.turns[2].events.some(e=>e.exit_code===0 && e.output.trim()==='restart-ok')")
                print("PASS service restart recognized setup and ran a second sandbox command")
    if not package:
        subprocess.run([sys.executable, __file__, "--check-restart"], check=True)
    print("PASS optional sandbox setup, chat admission and on-demand local execution")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path)
    parser.add_argument("--require-ready", action="store_true", help="Require real sandbox execution and test service restart")
    parser.add_argument("--check-restart", action="store_true")
    args = parser.parse_args()
    if args.check_restart:
        check_restart()
    else:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            check(Path(tmp), args.package, args.require_ready)

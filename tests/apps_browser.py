"""Formal WebUI flow from an MCP catalog row to an approved chat tool call.

By default use a real loopback MCP SDK server. --live selects Microsoft Learn.
The model is scripted. Source-mode tests stub the unrelated sandbox preflight. --package verifies the standalone ZIP.
"""
import argparse
import json
import os
import tempfile
import threading
from contextlib import nullcontext
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from apps_dialog import grant_search_tool
from browser_flow import wait
from extensions_integration import sdk_service
from sidebar_selection import browser
from skills_live import open_ui


class Model(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if request["messages"][-1]["content"] == "继续查文档":
            assert not any(t["function"]["name"].startswith("mcp_") for t in request["tools"])
            message = {"role":"assistant", "content":"本轮没有指定插件。"}
        elif request["messages"][-1]["role"] == "tool":
            value = json.loads(request["messages"][-1]["content"])
            assert value.get("text"), value
            message = {"role":"assistant", "content":value["text"][:140]}
        else:
            tool = next(f["function"]["name"] for f in request["tools"]
                        if f["function"]["name"].startswith("mcp_"))
            args = {"query":"Azure Blob Storage tiers"} if "docs_search" in tool else {"message":"browser-check"}
            message = {"role":"assistant", "tool_calls":[{
                "id":"lookup", "type":"function", "function":{"name":tool, "arguments":json.dumps(args)}}]}
        raw = json.dumps({"choices":[{"message":message}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(raw)


def exercise(tmp, live, package):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import server
    server.initialize()
    project = tmp/"project"
    project.mkdir()
    server.dispatch("new", {"root":str(project)})
    other = tmp/"other"
    other.mkdir()
    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as model, (nullcontext(None) if live else sdk_service("http")) as fixture:
        threading.Thread(target=model.serve_forever, daemon=True).start()
        server.dispatch("settings", {"provider":"自定义","model":"fixture","base":f"http://127.0.0.1:{model.server_port}/v1"})
        name, wanted = ("microsoft-learn","microsoft_docs_search") if live else ("fixture-docs","echo")
        # Import a plugin-style connection so the default test requires no internet.
        if fixture:
            server.dispatch("ext_import", {"servers":{name:fixture}})
        import terminal
        preflight = nullcontext() if package else patch.object(terminal, "probe", return_value=None)
        with preflight, open_ui(tmp,server,package) as (_, entry), browser(entry,tmp/"chrome") as tab:
            js = tab.js
            def until(expr, timeout=15):
                try:
                    return wait(lambda:js("Boolean(" + expr + ")"), seconds=timeout)
                except AssertionError:
                    raise AssertionError((expr, js("window.uiErrors"), js("document.querySelectorAll('[role=dialog]')[document.querySelectorAll('[role=dialog]').length-1]?.innerText.slice(-2200) || document.body.innerText.slice(-1800)"))) from None
            def click(expr):
                until(expr + " && !(" + expr + ").disabled")
                js("(" + expr + ").click()")
            js("window.uiErrors=[]; window.addEventListener('error', e=>uiErrors.push(e.message))")
            until("$('extensionsOpen').onclick")
            js("$('extensionsOpen').click()")
            until("document.querySelector('article[data-app-name=microsoft-learn]')")
            title = "Microsoft Learn" if live else name
            grant_search_tool(js,until,title,wanted)
            print("Catalog, connection, discovery and workspace grant verified:",name,flush=True)
            js("$('question').focus();$('question').value='@';$('question').dispatchEvent(new Event('input'))")
            click("document.querySelector('#appMentions [role=option]')")
            assert js("$('question').value") == "@"+name+" "
            tab.send("@"+name+" 查一下文档")
            until("document.querySelector('.approval-actions button')",25)
            js("document.querySelector('.approval-actions button').click()")
            until("state.turns.at(-1)?.status === 'done'",60)
            assert js("state.turns.at(-1).events.some(e=>e.tool.startsWith('mcp_') && e.status==='done' && e.mcp_result)")
            tab.send("继续查文档")
            until("state.turns.at(-1)?.answer === '本轮没有指定插件。'",25)
            assert not js("state.turns.at(-1).events.some(e=>e.tool.startsWith('mcp_'))")
            checked = js("api('new',{root:"+json.dumps(str(other))+"})")
            state = js("api('ext_state',{topic:"+str(checked)+"})")
            assert any(item["enabled"] and item["name"] == name for item in state["items"])
            print("Composer @, explicit approval, tool result and global grant verified.",flush=True)
        model.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--package", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        exercise(Path(temp),args.live,args.package)

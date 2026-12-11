import argparse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import tempfile
import threading
import time

from browser_flow import wait
from sidebar_selection import browser
from skills_live import open_ui
from stream_reply import packet


def exercise(tmp, package):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import server
    server.initialize()
    pending = {name: threading.Event() for name in ("挂起", "流式", "普通", "并行")}
    closed = {name: threading.Event() for name in pending}
    calls = []
    adopted = threading.Event()

    class Model(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            prompt = body["messages"][-1]["content"]
            calls.append(prompt)
            if prompt not in pending:
                assert prompt.startswith("本轮补充要求：")
                adopted.set()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"choices":[{"message":{"content":prompt}}]}).encode())
                return
            if prompt != "挂起":
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream" if body.get("stream") else "application/json")
                self.end_headers()
                self.wfile.write(packet({"content":"已收到的部分"}) if body.get("stream") else b'{"choices":[')
                self.wfile.flush()
            pending[prompt].set()
            self.connection.settimeout(12)
            try:
                if self.connection.recv(1) == b"":
                    closed[prompt].set()
            except ConnectionResetError:
                closed[prompt].set()

    with ThreadingHTTPServer(("127.0.0.1", 0), Model) as model:
        threading.Thread(target=model.serve_forever, daemon=True).start()
        cfg = dict(provider="自定义", base=f"http://127.0.0.1:{model.server_port}/v1", model="fixture")
        server.dispatch("settings", cfg)
        with open_ui(tmp, server, package) as (_, entry), browser(entry, tmp/"chrome") as tab:
            def api(name, **args):
                return tab.js(f"api('{name}',{json.dumps(args)})")

            def start(prompt):
                topic = api("new")
                api("chat", topic=topic, text=prompt)
                assert pending[prompt].wait(5), prompt
                current = api("state", topic=topic)["turns"][0]
                return dict(topic=topic, turn=current["id"], token=current["model_wait"])

            other = start("并行")
            elapsed = []
            for prompt in ("挂起", "普通", "流式"):
                api("settings", **cfg, stream=prompt=="流式")
                args = start(prompt)
                if prompt=="流式":
                    wait(lambda: api("state", topic=args["topic"])["turns"][0].get("preview_text")=="已收到的部分")
                adopted.clear()
                before = time.monotonic()
                api("steer_wait", **args, epoch=0, text=prompt+"新要求")
                assert adopted.wait(4), prompt
                elapsed.append(round((time.monotonic()-before)*1000))
                assert closed[prompt].wait(2), prompt
                assert not closed["并行"].is_set()
                def completed():
                    turn = api("state", topic=args["topic"])["turns"][0]
                    return turn if turn["status"]=="done" else None
                result = wait(completed, 4)
                assert result["answer"]=="本轮补充要求："+prompt+"新要求"
                assert result["inputs"][0]["status"]=="included" and not result["events"]
            api("stop_wait", **other)
            assert closed["并行"].wait(3)
            assert api("state", topic=other["topic"])["turns"][0]["status"]=="stopped"
            assert len(calls)==7, calls
        model.shutdown()
    if not package:
        import provider
        wait(lambda: not provider._requests)
    print("PASS stalled headers, JSON body, SSE, isolated stop. Steering to next HTTP request (ms):", elapsed)


if __name__=="__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--package", type=Path)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        exercise(Path(folder), parser.parse_args().package)

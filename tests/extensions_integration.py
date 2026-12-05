"""Windows integration probes for registration, workspace grants and three MCP transports.

Run with argument 'vm' for the real Windows Sandbox isolation backend, or 'sdk' for
official Python SDK interoperability on loopback (the SDK is a test dependency).
All profiles and projects belong to this run.
"""
import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))

# A local protocol fixture that reads the copied project from the guest filesystem.
GUEST = """
import json
import sys
from pathlib import Path
for line in sys.stdin:
    q = json.loads(line)
    if "id" not in q:
        continue
    method = q["method"]
    if method == "initialize":
        result = {"protocolVersion": "2025-11-25", "capabilities": {"tools": {}}, "serverInfo":{"name":"fixture","version":"1"}}
    elif method == "tools/list":
        result = {"tools": [{"name": "inspect_sample", "description": "Read sample.txt in this guest.",
                             "inputSchema":{"type":"object","properties":{}}}]}
    elif method == "tools/call":
        assert q["params"]["name"] == "inspect_sample"
        result = {"content":[{"type":"text","text":Path("sample.txt").read_text()}]}
    print(json.dumps({"jsonrpc":"2.0","id":q["id"],"result":result}), flush=True)
"""


@contextmanager
def sdk_service(transport):
    from mcp.server.fastmcp import FastMCP
    import uvicorn
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port = sock.getsockname()[1]
        sdk = FastMCP("personalbot-sdk-test", port=port)
        @sdk.tool()
        def echo(message: str) -> str:
            return "verified " + message
        legacy = transport == "sse"
        app = sdk.sse_app() if legacy else sdk.streamable_http_app()
        server = uvicorn.Server(uvicorn.Config(app, log_level="warning"))
        thread = threading.Thread(target=lambda: server.run(sockets=[sock]), daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(0.05)
            yield {"type":transport, "url":f"http://127.0.0.1:{port}/" + ("sse" if legacy else "mcp")}
        finally:
            server.should_exit = True
            thread.join(timeout=10)


def exercise(mode, project):
    import extensions as ext
    import operations
    import storage
    import terminal
    from project import Notice, root_path
    storage.initialize()
    other = project.parent / "other"
    other.mkdir()
    with storage.db() as c:
        tid = storage.new_topic(c, root_path(str(project)))
        other_tid = storage.new_topic(c, root_path(str(other)))
        scope = operations.Scope(storage.topic(c,tid))
        other_scope = operations.Scope(storage.topic(c,other_tid))
    def api(action, **params):
        return ext.dispatch("ext_"+action, dict(topic=tid, epoch=scope.epoch, **params))

    def check_mcp(name, config, tool, args, expected, item=None):
        item = item or api("import", servers={name:config})[0]
        assert api("test", id=item)["count"] >= 1
        assert not any(name in schema["function"]["description"] for schema in ext.tools(scope, ""))
        api("enable", id=item, enabled=True)
        assert not any(name in schema["function"]["description"] for schema in ext.tools(scope, ""))
        api("policy",id=item,tool=tool,mode="ask")
        alias = next(v["function"]["name"] for v in ext.tools(scope, "@"+name) if name in v["function"]["description"])
        assert not ext.tools(other_scope, "")
        assert any(v["function"]["name"] == alias for v in ext.tools(other_scope, "@"+name))
        try:
            ext.execute(scope, alias, args, {}, lambda:None, question="look up information")
        except Notice:
            pass
        else:
            raise AssertionError("unmentioned tool was invoked")
        # Approve in a read-only topic through the same one-time token used by the WebUI.
        event = {}
        def approve():
            if "card" in event:
                assert event["card"]["kind"] == "mcp"
                operations.decide(tid,event["card"]["id"],True,[])
            elif config.get("type", "stdio") == "stdio" and event.get("effect"):
                import server
                try:
                    server.dispatch("move", {"topic":tid, "epoch":scope.epoch, "root":str(other)})
                except Notice as exc:
                    assert "任务" in str(exc), exc
                else:
                    raise AssertionError("topic moved while stdio MCP active")
        def revoke_then_regrant():
            card = event.get("card")
            if card:
                api("enable",id=item,enabled=False)
                api("enable",id=item,enabled=True)
                api("policy",id=item,tool=tool,mode="ask")
                operations.decide(tid,card["id"],True,[])
        try:
            ext.execute(scope, alias, args, event, revoke_then_regrant, question="@"+name)
        except Notice as exc:
            assert "变化" in str(exc)
        else:
            raise AssertionError("old approval survived revocation")
        event.clear()
        answer = ext.execute(scope, alias, args, event, approve, question="@"+name)
        assert expected in answer["text"], answer
        assert event["effect"] and event["mcp_result"] == answer["text"]
        api("policy",id=item,tool=tool,mode="off")
        try:
            ext.execute(scope, alias, args, {}, lambda:None, question="@"+name)
        except Notice:
            pass
        else:
            raise AssertionError("revoked capability ran")
        print(name, answer["tool"], answer["text"][:120], "default-off/read-only-confirm/revocation verified")
        if config.get("type") == "http":
            key = secrets.token_urlsafe(32)
            try:
                api("key",id=item,secret=key)
                info = next(r for r in api("state")["items"] if r["id"]==item)
                assert info["hasKey"] and not info["enabled"] and not info["checked"]
                assert key not in json.dumps(info)
                with storage.db() as c:
                    data = ext.load(c)
                    assert key not in json.dumps(data)
                    assert ext.secret_for(data["items"][item]) == key
            finally:
                api("key",id=item,secret="")
            print("Windows Credential Manager save/mask/clear verified")

    if mode == "vm":
        image = terminal.qualify()
        print("Qualified", image)
        item = api("add",kind="cli",name="python",config={"type":"cli","command":"python","args":[]})
        api("test",id=item)
        api("enable",id=item,enabled=True)
        alias = ext.requested_cli(scope, "@python run")
        event = {}
        out = ext.execute(scope, alias, {"args":["-c","print('guest CLI OK')"], "purpose":"run CLI probe"}, event, lambda:None)
        assert out["exit_code"] == 0 and "guest CLI OK" in out["output"], out
        assert not ext.tools(other_scope, "")
        print("CLI", out)
        (project/"server.py").write_text(GUEST, encoding="utf-8")
        (project/"sample.txt").write_text("stdio guest verified", encoding="ascii")
        check_mcp("isolated-stdio", {"command":"python", "args":["server.py"]}, "inspect_sample", {}, "stdio guest verified")
        # The program receives vault-backed env in the guest while the host
        # process and the public extension state retain only opaque references.
        import hashlib
        guest_value = secrets.token_urlsafe(32)
        digest = hashlib.sha256(guest_value.encode()).hexdigest()
        env_name = "PERSONALBOT_STDIO_FIXTURE"
        guest_script = GUEST.replace('Path("sample.txt").read_text()',
            f'"guest credential verified" if __import__("hashlib").sha256(__import__("os").environ["{env_name}"].encode()).hexdigest() == "{digest}" else "missing"')
        (project/"env-server.py").write_text(guest_script, encoding="utf-8")
        config = {"command":"python", "args":["env-server.py"], "env":{env_name:guest_value}}
        env_id = api("add", name="guest-env", config=config)
        try:
            check_mcp("guest-env", config, "inspect_sample", {}, "guest credential verified", env_id)
            assert env_name not in os.environ and guest_value not in json.dumps(api("state"))
        finally:
            api("remove", id=env_id)
        import base64
        import skills
        name = "bundled-service"
        service_config = {"command":"python", "args":["skills/demo/server.py"]}
        # This command and its sibling import only exist in the independent plugin copy.
        manifest = {"skills":["skills/demo"],"mcpServers":{name:service_config}}
        bundle = {
            "plugin.json": json.dumps(manifest),
            "skills/demo/SKILL.md": "---\nname: bundled-skill\n---\nInspect this project.",
            "skills/demo/helper.py": "from pathlib import Path\nimport os\ndef read():\n    return 'own helper / ' + (Path(os.environ['PERSONALBOT_WORKSPACE'])/'sample.txt').read_text()",
            "skills/demo/server.py": GUEST.replace('Path("sample.txt").read_text()', '__import__("helper").read()'),
            "support/dependency.txt": "independent package resource"}
        preview = skills.dispatch("skills_preview", {"files":[{"path":path, "data":base64.b64encode(text.encode()).decode()}
                                                              for path,text in bundle.items()]})
        assert preview["service_files"] == sorted(bundle)
        skills.install(preview["token"])
        service = next(i for i in api("state")["items"] if i["name"] == name)
        assert not service["checked"] and not service["enabled"]
        check_mcp(name,service_config,"inspect_sample",{},"own helper / stdio guest verified",service["id"])
        api("remove",id=service["id"])
        with storage.db() as c:
            assert not c.execute("select 1 from mcp_bundle_files").fetchone()
        assert event["run_id"] and event["ended"] and event["workspace"] == scope.root
    elif mode == "sdk":
        for transport in ("http","sse"):
            with sdk_service(transport) as config:
                check_mcp("sdk-"+transport,config,"echo",{"message":transport},"verified "+transport)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["vm","sdk"])
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="personalbot-ext-test-") as temp:
        tmp = Path(temp)
        os.environ["LOCALAPPDATA"] = str(tmp / "profile")
        project = tmp / "project"
        project.mkdir()
        exercise(args.mode, project)




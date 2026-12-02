"""Loopback authorization server and authenticated Personalbot HTTP API regression."""
import base64
import hashlib
import json
import os
from pathlib import Path
import secrets
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.request import Request, urlopen


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, value, **headers):
        data = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        for key, val in headers.items():
            self.send_header(key, val)
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        host = self.server.base
        p = urlsplit(self.path)
        if p.path == "/.well-known/oauth-protected-resource/mcp":
            self.reply(200, {"resource":host + "/mcp", "authorization_servers":[host]})
        elif p.path == "/.well-known/oauth-authorization-server":
            self.reply(200, {"issuer":host, "authorization_endpoint":host + "/authorize",
                             "token_endpoint":host + "/token", "registration_endpoint":host + "/register",
                             "code_challenge_methods_supported":["S256"]})
        elif p.path == "/authorize":
            query = parse_qs(p.query)
            assert query["redirect_uri"] == [self.server.redirect]
            assert query["code_challenge_method"] == ["S256"]
            assert query["resource"] == [host + "/mcp"] and query["scope"] == ["docs:read"]
            self.server.challenge = query["code_challenge"][0]
            self.reply(302, {}, Location=self.server.redirect + "?" + urlencode(
                {"code":"fixture-code", "state":query["state"][0]}))
        else:
            self.reply(404, {})

    def do_POST(self):
        s = self.server
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        if self.path == "/register":
            msg = json.loads(raw)
            assert msg["token_endpoint_auth_method"] == "none"
            s.redirect = msg["redirect_uris"][0]
            self.reply(201, {"client_id":"fixture-client"})
        elif self.path == "/token":
            form = parse_qs(raw.decode())
            assert form["resource"] == [s.base + "/mcp"] and form["client_id"] == ["fixture-client"]
            if form["grant_type"] == ["authorization_code"]:
                assert form["code"] == ["fixture-code"] and form["redirect_uri"] == [s.redirect]
                digest = hashlib.sha256(form["code_verifier"][0].encode()).digest()
                assert base64.urlsafe_b64encode(digest).decode().rstrip("=") == s.challenge
                self.reply(200, {"access_token":s.initial, "refresh_token":s.refresh,
                                 "expires_in":1, "token_type":"Bearer"})
            else:
                assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == [s.refresh]
                s.refresh_count += 1
                self.reply(200, {"access_token":s.fresh, "expires_in":600})
        elif self.path == "/mcp":
            if self.headers.get("Authorization") != "Bearer " + s.fresh:
                return self.reply(401, {}, **{"WWW-Authenticate":
                       'Bearer resource_metadata="' + s.base + '/.well-known/oauth-protected-resource/mcp", scope="docs:read"'})
            req = json.loads(raw)
            if req["method"] == "initialize":
                result = {"capabilities":{"tools":{}}, "protocolVersion":req["params"]["protocolVersion"]}
            elif req["method"] == "tools/list":
                result = {"tools":[{"name":"docs", "description":"Search docs", "inputSchema":{"type":"object"}}]}
            else:
                return self.reply(202, {})
            self.reply(200, {"jsonrpc":"2.0", "id":req["id"], "result":result})
        else:
            self.reply(404, {})


def exercise(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp)
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    import mcp_auth
    import provider
    import server
    import storage
    storage.initialize()
    with ThreadingHTTPServer(("127.0.0.1", 0), Provider) as identity, server.ThreadingHTTPServer(
            ("127.0.0.1", 0), server.Handler) as app:
        identity.base = "http://127.0.0.1:" + str(identity.server_port)
        identity.initial, identity.fresh, identity.refresh = (secrets.token_urlsafe(2500) for _ in range(3))
        identity.refresh_count = 0
        for service in (identity, app):
            threading.Thread(target=service.serve_forever, daemon=True).start()
        base = "http://" + app.address
        headers = {"X-Personalbot":"1", "Origin":base, "Content-Type":"application/json"}
        def api(action, **params):
            req = Request(base + "/api/" + action, json.dumps(params).encode(), headers)
            with urlopen(req, timeout=10) as reply:
                return json.load(reply)["result"]
        headers["X-Personalbot-Session"] = api("session", ticket=urlsplit(app.browser_url()).fragment.removeprefix("open="))
        root = tmp / "project"
        root.mkdir()
        tid = api("new", root=str(root))
        ident = api("ext_add", name="oauth-fixture", config={"type":"http", "url":identity.base + "/mcp", "auth":"oauth"})
        args = {"topic":tid, "epoch":api("ext_state", topic=tid)["epoch"], "id":ident}
        try:
            begun = api("ext_mcp_oauth_start", id=ident)
            assert begun["status"] == "authorization_required"
            flow = {"flow_id":begun["flow_id"]}
            try:
                urlopen(identity.redirect + "?code=fixture-code&state=invalid", timeout=5)
            except HTTPError as exc:
                assert exc.code == 400
                exc.close()
            else:
                raise AssertionError("callback accepted wrong state")
            assert api("ext_mcp_oauth_status", **flow)["status"] == "authorization_required"
            with urlopen(begun["authorization_url"], timeout=5) as callback:
                assert callback.status == 200
            assert api("ext_mcp_oauth_status", **flow)["status"] == "connected"
            assert api("ext_test", **args)["count"] == 1 and identity.refresh_count == 1
            api("ext_enable", **args, enabled=True)
            api("ext_policies", **args, policies={"docs":"ask"})
            item = api("ext_state", topic=tid)["items"][0]
            assert item["enabled"] and item["policies"] == {"docs":"ask"}
            assert api("ext_test", **args)["count"] == 1 and identity.refresh_count == 1
            assert not any(token in json.dumps(item) for token in (identity.initial, identity.refresh, identity.fresh))
            target = mcp_auth._vault_name(item)
            assert len(mcp_auth._parts(target)) >= 2
            again = api("ext_mcp_oauth_start", id=ident)
            assert api("ext_mcp_oauth_cancel", flow_id=again["flow_id"])["status"] == "cancelled"
            assert api("ext_mcp_oauth_status", flow_id=again["flow_id"])["status"] == "cancelled"
            item = api("ext_state", topic=tid)["items"][0]
            assert not item["checked"] and not item["enabled"] and not item["policies"]
            assert not provider.key(target)
            print("OAuth discovery/DCR, PKCE S256, bad-state rejection, loopback redirect, real vault rotation and refresh, MCP discovery, cancel and grant reset passed")
        finally:
            api("ext_remove", id=ident)
            identity.shutdown()
            app.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory))

"""Shared proxy state, credential separation, pinned CONNECT and direct mode.
Pass live to list Microsoft Learn tools through a test proxy restricted to that single TLS service.
"""
import base64
import ipaddress
import json
import os
from pathlib import Path
import select
import socket
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
RESOURCE = "https://learn.microsoft.com/api/mcp"


class TestProxy(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_CONNECT(self):
        self.server.calls.append((self.path, self.headers.get("Proxy-Authorization"), self.headers.get("Authorization")))
        ip, sep, port = self.path.rpartition(":")
        ip = ip.strip("[]")
        if (not self.server.allow_live or not sep or port != "443" or ip not in self.server.allowed
                or self.headers.get("Proxy-Authorization") != self.server.expected):
            self.send_error(403)
            return
        with socket.create_connection((ip, 443), timeout=8) as remote:
            self.send_response_only(200, "Connection Established")
            self.end_headers()
            for _ in range(2500):
                ready, _, _ = select.select([self.connection, remote], [], [], 12)
                if not ready:
                    return
                for source in ready:
                    data = source.recv(65536)
                    if not data:
                        return
                    (self.connection if source is remote else remote).sendall(data)


def check(live):
    import extensions
    import mcp_catalog
    import mcp_client
    import mcp_proxy
    import public_http
    import storage
    from project import Notice
    storage.initialize()

    def reject(action):
        try:
            action()
        except Notice:
            return
        raise AssertionError("expected rejection")

    def fields(address):
        return extensions.dispatch("ext_mcp_proxy_save", {"address": address})

    with ThreadingHTTPServer(("127.0.0.1", 0), TestProxy) as proxy:
        proxy.calls = []
        proxy.allow_live = live
        proxy.expected = "Basic " + base64.b64encode(b"probe:disposable").decode()
        proxy.allowed = {rec[4][0] for rec in public_http.public_addresses("learn.microsoft.com", 443)} if live else set()
        thread = threading.Thread(target=proxy.serve_forever, daemon=True)
        thread.start()
        try:
            address = f"127.0.0.1:{proxy.server_port}"
            status = fields(f"http://probe:disposable@{address}")
            assert status == dict(proxy_configured=True, proxy_address="http://"+address)
            assert "disposable" not in json.dumps(mcp_catalog.catalog())
            with storage.db() as c:
                assert proxy.expected[6:] not in c.execute("select value from settings where name=?", (mcp_proxy.KEY,)).fetchone()[0]
            cfg = dict(url=RESOURCE, useProxy=True)
            item_id = extensions.dispatch("ext_add", dict(name="proxy-test", config=cfg))
            with storage.db() as c:
                item = extensions.load(c)["items"][item_id]
            assert item["use_proxy"] is True
            reject(lambda: mcp_catalog.custom("no", dict(command="python", useProxy=True)))
            reject(lambda: mcp_catalog.custom("no", dict(url="http://127.0.0.1:8000", useProxy=True)))
            reject(lambda: fields("socks5://proxy.example:80"))
            reject(lambda: mcp_proxy.connection("https://127.0.0.1/api"))
            assert not proxy.calls
            if live:
                with mcp_client.session(mcp_catalog.runtime(item), "") as client:
                    tools = client.list_tools()
                assert tools and all(ipaddress.ip_address(call[0].rpartition(":")[0].strip("[]")).is_global
                                     for call in proxy.calls)
                print("Microsoft Learn:", len(tools), "tools through", len(proxy.calls), "CONNECT tunnels")
            else:
                fixed = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", 443))]
                with patch.object(public_http, "public_addresses", return_value=fixed):
                    reject(lambda: mcp_proxy.connection(RESOURCE))
                assert proxy.calls[0][0] == "93.184.216.34:443"
            assert proxy.calls and all(auth == proxy.expected and target_auth is None for _, auth, target_auth in proxy.calls)
            extensions.dispatch("ext_mcp_update", dict(id=item_id, config=dict(url=RESOURCE, useProxy=False)))
            with storage.db() as c:
                assert extensions.load(c)["items"][item_id]["use_proxy"] is False
            assert fields("") == dict(proxy_configured=False, proxy_address="")
            reject(lambda: mcp_catalog.custom("no", cfg))
        finally:
            fields("")
            proxy.shutdown()
            thread.join(timeout=3)
    print("Proxy settings, explicit selection, vault separation, pinned IP and tunnel authorization passed.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="personalbot-mcp-proxy-") as tmp:
        os.environ["LOCALAPPDATA"] = tmp
        check(sys.argv[1:] == ["live"])

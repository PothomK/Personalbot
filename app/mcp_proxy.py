"""Shared HTTP CONNECT proxy for remote MCP and its OAuth client.

The destination IP is resolved and checked locally before CONNECT. TLS still
authenticates the original service name. Proxy credentials only go in CONNECT.
"""
import base64
import http.client
import ipaddress
import json
import re
import secrets
import ssl
import time
from urllib.parse import unquote, urlsplit

import provider
import public_http
from project import Notice
from storage import db

KEY = "mcp-shared-proxy"


def record(c):
    row = c.execute("select value from settings where name=?", (KEY,)).fetchone()
    return json.loads(row[0]) if row else {}


def state():
    with db() as c:
        address = record(c).get("address", "")
    return dict(proxy_configured=bool(address), proxy_address=address)


def parse(address):
    if not isinstance(address, str) or len(address) > 2200 or re.search(r"[\x00-\x20\\\x7f]", address):
        raise Notice("代理地址格式无效。")
    if not address:
        return "", ""
    try:
        parsed = urlsplit(address if "://" in address else "http://" + address)
        host = (parsed.hostname or "").encode("idna").decode("ascii")
        port = parsed.port or 80
        if (parsed.scheme != "http" or parsed.query or parsed.fragment or parsed.path not in ("", "/")
                or not host or parsed.port == 0 or "%" in host):
            raise ValueError
        if ":" in host:
            host = "[" + ipaddress.IPv6Address(host).compressed + "]"
        elif not re.fullmatch(r"[A-Za-z0-9.-]+", host):
            raise ValueError
        auth = ""
        if parsed.username is not None:
            username, password = unquote(parsed.username), unquote(parsed.password or "")
            if not username or ":" in username or re.search(r"[\x00-\x1f\x7f]", username + password):
                raise ValueError
            auth = base64.b64encode((username + ":" + password).encode()).decode("ascii")
            if len(auth) > 2400:
                raise ValueError
        return f"http://{host}:{port}", auth
    except (ValueError, UnicodeError):
        raise Notice("请输入 HTTP CONNECT 代理地址，例如 http://127.0.0.1:7890。") from None


def save(a):
    from extensions import forget_key, load, persist
    address, auth = parse(a.get("address"))
    created = None
    try:
        with db() as c:
            c.execute("begin immediate")
            old = record(c)
            old_key = old.get("ref")
            prior = provider.key(old_key) if old_key else ""
            if address == old.get("address", "") and auth == prior:
                return dict(proxy_configured=bool(address), proxy_address=address)
            if auth:
                new_key = "Personalbot/mcp/shared-proxy/" + secrets.token_hex(12)
                provider.put_key(new_key, auth)
                created = new_key
            c.execute("insert or replace into settings values(?,?)", (KEY, json.dumps(dict(address=address, ref=created))))
            data = load(c)
            for item in data["items"].values():
                if item.get("use_proxy"):
                    item.update(checked=False, tools={}, revision=item["revision"]+1, auth_generation=secrets.token_hex(10))
                    item.pop("error", None)
                    for grants in data["workspaces"].values():
                        grants.pop(item["id"], None)
            persist(c, data)
    except Exception:
        if created:
            forget_key(created)
        raise
    if old_key:
        forget_key(old_key)
    return dict(proxy_configured=bool(address), proxy_address=address)


def selection(value, kind, url):
    if type(value) is not bool:
        raise Notice("是否使用共享代理必须为布尔值。")
    if value:
        if kind == "stdio" or not url or urlsplit(url).scheme != "https":
            raise Notice("共享代理仅支持远程 HTTPS MCP 服务。")
        public_http.split_public_url(url)
        if not state()["proxy_configured"]:
            raise Notice("请先填写共享代理地址。")
    return value


def connection(url, timeout=12):
    parsed, host, port = public_http.split_public_url(url)
    if parsed.scheme != "https":
        raise Notice("代理连接需要远程 HTTPS 服务。")
    with db() as c:
        config = record(c)
    if not config.get("address"):
        raise Notice("请先填写共享代理地址。")
    proxy = urlsplit(config["address"])
    auth = provider.key(config["ref"]) if config.get("ref") else ""
    if config.get("ref") and not auth:
        raise Notice("Windows 凭据管理器缺少代理凭据，请重新保存共享代理地址。")
    headers = {"Proxy-Authorization": "Basic " + auth} if auth else {}
    deadline = time.monotonic() + timeout
    addresses = public_http.public_addresses(host, port)
    for _, _, _, _, addr in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        peer = addr[0]
        tunnel = http.client.HTTPConnection(proxy.hostname, proxy.port, timeout=remaining)
        try:
            tunnel.set_tunnel("[" + peer + "]" if ":" in peer else peer, port, headers=headers)
            tunnel.connect()
            origin = http.client.HTTPConnection(host, port, timeout=timeout)
            origin.sock = ssl.create_default_context().wrap_socket(tunnel.sock, server_hostname=host)
            tunnel.sock = None
            origin.sock.settimeout(timeout)
            return origin
        except ssl.SSLError:
            raise Notice("无法验证 MCP 或授权服务器的 TLS 身份。") from None
        except (OSError, http.client.HTTPException):
            continue
        finally:
            tunnel.close()
    raise Notice("共享代理未能建立 CONNECT 隧道，请核对地址、认证和网络。")

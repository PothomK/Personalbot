"""Browser authorization for remote MCP connections.

Port of nanobot's per-server flow, callback, fingerprint and refresh lifecycle
(MIT, vendor/nanobot-LICENSE.txt). Uses the packaged stdlib and Windows vault.
"""
import base64
import hashlib
import http.client
import json
import re
import secrets
import socket
import ssl
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlencode, urlsplit, urlunsplit

import provider
import public_http
from project import Notice

CALLBACK = "/auth/mcp/callback"
TTL = 300
flows = {}
lock = threading.RLock()


def _identity(item):
    return item["id"], item["url"], item.get("auth_generation")


def _current(item):
    from extensions import load
    from storage import db
    with db() as conn:
        saved = load(conn)["items"].get(item["id"])
    if not saved or saved.get("auth") != "oauth" or _identity(saved) != _identity(item):
        raise Notice("连接配置已改变，请重新授权。")


def _vault_name(item):
    fingerprint = hashlib.sha256(item["url"].strip().encode()).hexdigest()[:32]
    return "Personalbot/mcp/oauth/" + item["id"] + "/" + fingerprint


def _parts(target):
    manifest = provider.key(target)
    if not manifest:
        return []
    generation, count = json.loads(manifest)
    return [target + "/" + generation + "/" + str(i) for i in range(count)]


def _read(item):
    target = _vault_name(item)
    data = "".join(provider.key(k) for k in _parts(target))
    return json.loads(data) if data else {}


def _delete(keys):
    from extensions import forget_key
    for key in keys:
        forget_key(key)


def _save(item, value):
    # A JWT can exceed one Windows generic credential blob. Replace the manifest
    # only after all parts of the new generation have been written successfully.
    _current(item)
    target = _vault_name(item)
    old = _parts(target)
    data = json.dumps(value, ensure_ascii=True)
    if len(data) > 100_000:
        raise Notice("服务返回的授权凭据过大。")
    generation = secrets.token_hex(8)
    fresh = []
    try:
        for pos in range(0, len(data), 2300):
            key = target + "/" + generation + "/" + str(len(fresh))
            provider.put_key(key, data[pos:pos + 2300])
            fresh.append(key)
        provider.put_key(target, json.dumps([generation, len(fresh)]))
    except Exception:
        _delete(fresh)
        raise
    _delete(old)


def forget(item):
    with lock:
        for flow in flows.values():
            if flow["item"]["id"] == item["id"]:
                flow["status"] = "cancelled"
        target = _vault_name(item)
        keys = _parts(target)
        if keys:
            _delete([target, *keys])


def _endpoint(url, resource):
    if not isinstance(url, str) or len(url) > 8192 or re.search(r"[\s\\\x00-\x1f]", url):
        raise Notice("授权服务返回了无效的网址。")
    p = urlsplit(url)
    local = p.hostname in ("127.0.0.1", "localhost", "::1")
    if local and p.netloc == urlsplit(resource).netloc and p.scheme == urlsplit(resource).scheme:
        if p.scheme in ("http", "https") and p.username is None and not p.fragment:
            return p
    if p.scheme != "https" or p.fragment:
        raise Notice("远程授权服务必须使用 HTTPS。")
    public_http.split_public_url(url)
    return p


def _request(url, resource, *, form=None, payload=None, challenge=False, use_proxy=False):
    p = _endpoint(url, resource)
    host = p.hostname
    port = p.port or (443 if p.scheme == "https" else 80)
    sock = None
    if use_proxy:
        import mcp_proxy
        conn = mcp_proxy.connection(url, timeout=12)
    else:
        if host in ("127.0.0.1", "localhost", "::1") and p.netloc == urlsplit(resource).netloc:
            addresses = socket.getaddrinfo("::1" if host == "::1" else "127.0.0.1", port, type=socket.SOCK_STREAM)
        else:
            addresses = public_http.public_addresses(host, port)
        sock = public_http._connect(addresses, time.monotonic() + 12)
        conn = http.client.HTTPConnection(host, port)
    try:
        if sock is not None:
            sock.settimeout(12)
            if p.scheme == "https":
                sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
            conn.sock = sock
        headers = {"Accept": "application/json, text/event-stream" if challenge else "application/json"}
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload).encode()
        elif form is not None:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            body = urlencode(form).encode()
        conn.request("POST" if body is not None else "GET", urlunsplit(("", "", p.path or "/", p.query, "")), body, headers)
        with conn.getresponse() as response:
            if challenge:
                return response.getheader("WWW-Authenticate", "")
            if response.status == 404 and body is None:
                return {}
            if not 200 <= response.status < 300:
                raise Notice(f"授权服务返回 HTTP {response.status}，请检查服务的连接说明。")
            data = response.read(128_001)
            if len(data) > 128_000:
                raise Notice("授权服务返回内容过大。")
            result = json.loads(data)
            if not isinstance(result, dict):
                raise Notice("授权服务返回格式无效。")
            return result
    finally:
        conn.close()
        if sock is not None:
            sock.close()


def _discover(resource, use_proxy=False):
    p = urlsplit(resource)
    origin = p.scheme + "://" + p.netloc
    challenge = _request(resource, resource, challenge=True, use_proxy=use_proxy, payload={
        "jsonrpc":"2.0", "id":1, "method":"initialize", "params":{
            "protocolVersion":"2025-06-18", "capabilities":{}, "clientInfo":{"name":"Personalbot","version":"3"}}})
    advertised = re.search(r'\bresource_metadata\s*=\s*"([^"]+)"', challenge, re.I)
    candidates = ([advertised[1]] if advertised else []) + [
        origin + "/.well-known/oauth-protected-resource" + p.path.rstrip("/"),
        origin + "/.well-known/oauth-protected-resource"]
    protection = {}
    for url in dict.fromkeys(candidates):
        protection = _request(url, resource, use_proxy=use_proxy)
        if protection:
            break
    boundary = protection.get("resource", resource).rstrip("/")
    if not (resource.rstrip("/") == boundary or resource.startswith(boundary + "/")):
        raise Notice("授权元数据与当前服务地址不一致。")
    issuers = protection.get("authorization_servers") or [origin]
    issuer = issuers[0]
    i = _endpoint(issuer, resource)
    issuer_origin = i.scheme + "://" + i.netloc
    for url in dict.fromkeys([issuer_origin + "/.well-known/oauth-authorization-server" + i.path.rstrip("/"),
                              issuer_origin + "/.well-known/openid-configuration" + i.path.rstrip("/"),
                              issuer.rstrip("/") + "/.well-known/openid-configuration"]):
        meta = _request(url, resource, use_proxy=use_proxy)
        if meta:
            break
    if not meta or str(meta.get("issuer", "")).rstrip("/") != issuer.rstrip("/"):
        raise Notice("无法核对授权服务器身份，请查看此服务的连接说明。")
    for field in ("authorization_endpoint", "token_endpoint", "registration_endpoint"):
        if not meta.get(field):
            raise Notice("此服务没有提供浏览器授权所需的客户端动态注册或授权端点。")
        _endpoint(meta[field], resource)
    if "code_challenge_methods_supported" in meta and "S256" not in meta["code_challenge_methods_supported"]:
        raise Notice("授权服务不支持 S256 验证。")
    scope = re.search(r'\bscope\s*=\s*"([^"]+)"', challenge, re.I)
    return meta, scope[1] if scope else " ".join(protection.get("scopes_supported") or [])


def _merge_token(details, response):
    access = response.get("access_token")
    if not isinstance(access, str) or not access or not access.isascii() or re.search(r"[\x00-\x20\x7f]", access):
        raise Notice("服务未返回有效的访问令牌。")
    if str(response.get("token_type", "bearer")).lower() != "bearer":
        raise Notice("此服务返回的令牌类型不受支持。")
    ttl = response.get("expires_in")
    try:
        expires = time.time() + int(ttl) if ttl is not None else None
    except (ValueError, TypeError, OverflowError):
        raise Notice("授权服务返回的令牌有效期无效。") from None
    return dict(details, access=access, refresh=response.get("refresh_token") or details.get("refresh"),
                expires=expires)


def token(item):
    with lock:
        _current(item)
        details = _read(item)
        if not details:
            raise Notice("请先从应用的连接页完成浏览器授权。")
        margin = 30 if details.get("refresh") else 0
        if details["expires"] is None or details["expires"] > time.time() + margin:
            return details["access"]
        if not details.get("refresh"):
            raise Notice("登录已过期，请重新连接。")
        form = dict(grant_type="refresh_token", refresh_token=details["refresh"], client_id=details["client_id"], resource=item["url"])
        response = _request(details["token_url"], item["url"], form=form, use_proxy=item.get("use_proxy", False))
        fresh = _merge_token(details, response)
        _save(item, fresh)
        return fresh["access"]


class Callback(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        f = self.server.flow
        p = urlsplit(self.path)
        qs = parse_qs(p.query)
        state = qs.get("state", [""])[0]
        valid = (self.headers.get("Host") == urlsplit(f["redirect"]).netloc and p.path == CALLBACK
                 and state.isascii() and secrets.compare_digest(state, f["state"]))
        with lock:
            if not valid or f["status"] != "authorization_required" or time.monotonic() >= f["until"]:
                return self.send_error(400)
            f["status"] = "connecting"
        try:
            if not qs.get("code") or qs.get("error"):
                raise Notice("服务未批准授权。")
            response = _request(f["token_url"], f["item"]["url"], use_proxy=f["item"].get("use_proxy", False), form=dict(
                grant_type="authorization_code", code=qs["code"][0], client_id=f["client_id"],
                redirect_uri=f["redirect"], code_verifier=f["verifier"], resource=f["item"]["url"]))
            with lock:
                if f["status"] != "connecting" or time.monotonic() >= f["until"]:
                    raise Notice("授权请求已取消或过期。")
                _save(f["item"], _merge_token({k:f[k] for k in ("token_url", "client_id")}, response))
                f["status"] = "connected"
            message = "授权完成，可以关闭此页并返回 Personalbot。"
        except Exception as exc:
            message = str(exc) if isinstance(exc, Notice) else "授权失败，请返回 Personalbot 重试。"
            with lock:
                if f["status"] == "connecting":
                    f.update(status="failed", error=message)
        raw = message.encode("utf8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


def start(item):
    _current(item)
    resource = item["url"]
    server = ThreadingHTTPServer(("127.0.0.1", 0), Callback)
    try:
        redirect = f"http://127.0.0.1:{server.server_port}{CALLBACK}"
        meta, scope = _discover(resource, use_proxy=item.get("use_proxy", False))
        registered = _request(meta["registration_endpoint"], resource, use_proxy=item.get("use_proxy", False), payload={
            "client_name":"Personalbot", "redirect_uris":[redirect], "token_endpoint_auth_method":"none",
            "grant_types":["authorization_code", "refresh_token"], "response_types":["code"]})
        client_id = registered.get("client_id")
        if not isinstance(client_id, str) or not client_id:
            raise Notice("授权服务未返回客户端标识。")
        verifier = secrets.token_urlsafe(48)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
        f = dict(item=item, until=time.monotonic()+TTL, status="authorization_required", state=secrets.token_urlsafe(32),
                 redirect=redirect, verifier=verifier, client_id=client_id, token_url=meta["token_endpoint"])
        params = dict(response_type="code", client_id=client_id, state=f["state"], redirect_uri=redirect,
                      code_challenge=challenge, code_challenge_method="S256", resource=resource)
        if scope:
            params["scope"] = scope
        target = meta["authorization_endpoint"]
        url = target + ("&" if "?" in target else "?") + urlencode(params)
        flow_id = secrets.token_urlsafe(24)
        with lock:
            _current(item)
            for key, prior in list(flows.items()):
                if time.monotonic() >= prior["until"]:
                    del flows[key]
                elif prior["item"]["id"] == item["id"]:
                    prior["status"] = "cancelled"
            flows[flow_id] = server.flow = f
        server.timeout = 0.45
        def listen():
            with server:
                while time.monotonic() < f["until"] and f["status"] in ("authorization_required", "connecting"):
                    server.handle_request()
        threading.Thread(target=listen, daemon=True).start()
        return dict(flow_id=flow_id, authorization_url=url, status="authorization_required")
    except Exception:
        server.server_close()
        raise


def status(flow_id):
    with lock:
        f = flows.get(flow_id)
        if not f or time.monotonic() >= f["until"]:
            return {"status":"failed", "error":"授权请求已过期，请重新连接。"}
        return {k:f[k] for k in ("status", "error") if k in f}


def cancel(flow_id):
    with lock:
        flow = flows.get(flow_id)
        if flow and flow["status"] in ("authorization_required", "connecting"):
            flow["status"] = "cancelled"
        return status(flow_id)

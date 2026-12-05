"""Bounded MCP request/response client. Only connects to the configured endpoint."""
from contextlib import contextmanager
import json
import http.client
import time
import urllib.error
import urllib.request
from urllib.parse import quote, quote_plus, urljoin, urlsplit

from project import Notice
from provider import NoRedirect
import mcp_proxy

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
LIMIT = 2 * 1024 * 1024


def events(stream, timeout=60):
    size, fields, kind = 0, [], "message"
    deadline = time.monotonic() + timeout
    while size < LIMIT and time.monotonic() < deadline:
        line = stream.readline(LIMIT - size + 1)
        if not line:
            break
        size += len(line)
        if size > LIMIT:
            break
        line = line.decode("utf-8").rstrip("\r\n")
        if not line:
            if fields:
                yield kind, "\n".join(fields)
            fields, kind = [], "message"
        elif line.startswith("data:"):
            fields.append(line[5:].removeprefix(" "))
        elif line.startswith("event:"):
            kind = line[6:].strip()
    raise Notice("MCP 事件流已结束或超过读取限制。")


def redact(value, secret):
    if isinstance(value, str):
        return value.replace(secret, "[redacted]")
    if isinstance(value, dict):
        return {key.replace(secret, "[redacted]"): redact(item, secret) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item, secret) for item in value]
    return value


class TunnelResponse:
    """Keep a streaming response and its connection alive through the same scope."""
    def __init__(self, conn, response):
        self.conn, self.response = conn, response
        self.headers = response.headers
        self.read, self.readline = response.read, response.readline

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self):
        try:
            self.response.close()
        finally:
            self.conn.close()


class Remote:
    def __init__(self, config, secret):
        self.url = self.endpoint = config["url"]
        self.legacy = config["type"] == "sse"
        self.headers = {"Accept": "application/json, text/event-stream", "User-Agent": "Personalbot/3"}
        self.headers.update(config.get("headers", {}))
        if secret:
            self.headers["Authorization"] = "Bearer " + secret
        self.secrets = [v for v in [secret, *config.get("_redactions", [])] if v]
        self.timeout = config.get("tool_timeout", 30)
        self.tool_filter = config.get("tool_filter")
        self.use_proxy = config.get("use_proxy")
        # Old profiles inherited urllib's system proxy; explicit False means direct.
        handlers = [urllib.request.ProxyHandler({})] if self.use_proxy is False else []
        self.opener = urllib.request.build_opener(*handlers, NoRedirect())
        self.sequence = 0
        self.stream = None

    def open(self, url, method, payload=None):
        headers = self.headers.copy()
        body = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            body = json.dumps(payload, ensure_ascii=False, allow_nan=False).encode()
        req = urllib.request.Request(url, body, headers, method=method)
        try:
            if self.use_proxy is True:
                conn = mcp_proxy.connection(url, self.timeout)
                try:
                    target = urlsplit(url)
                    path = target.path or "/"
                    if target.query:
                        path += "?" + target.query
                    conn.request(method, path, body, headers)
                    response = conn.getresponse()
                    if not 200 <= response.status < 300:
                        response.close()
                        raise Notice(f"MCP 服务返回 HTTP {response.status}，请检查地址、传输方式和凭据。")
                    return TunnelResponse(conn, response)
                except BaseException:
                    conn.close()
                    raise
            return self.opener.open(req, timeout=self.timeout)
        except urllib.error.HTTPError as err:
            err.close()
            raise Notice(f"MCP 服务返回 HTTP {err.code}，请检查地址、传输方式和凭据。") from None
        except Notice:
            raise
        except (OSError, ValueError, http.client.HTTPException):
            raise Notice("无法连接 MCP 服务，请检查网络及 TLS 配置。") from None

    def connect(self):
        if self.legacy:
            self.stream = self.open(self.url, "GET")
            self.messages = events(self.stream, self.timeout)
            kind, data = next(self.messages)
            target = urlsplit(urljoin(self.url, data))
            if (kind != "endpoint" or (target.scheme, target.netloc) !=
                    (urlsplit(self.url).scheme, urlsplit(self.url).netloc) or target.fragment):
                raise Notice("SSE 服务未提供同源消息地址。")
            self.endpoint = target.geturl()
        result = self.request("initialize", {
            "protocolVersion": VERSIONS[-1] if self.legacy else VERSIONS[0], "capabilities": {},
            "clientInfo": {"name": "Personalbot", "version": "3"}})
        proto = result.get("protocolVersion")
        if proto not in VERSIONS:
            raise Notice("服务要求的 MCP 协议版本不受支持。")
        if "tools" not in result.get("capabilities", {}):
            raise Notice("MCP 服务未声明工具能力。")
        if not self.legacy:
            self.headers["MCP-Protocol-Version"] = proto
        self.request("notifications/initialized", None, notify=True)

    def read_event(self, messages, expected):
        for kind, data in messages:
            if kind == "message":
                obj = json.loads(data)
                if isinstance(obj, dict) and obj.get("id") == expected and "method" not in obj:
                    return obj
        raise Notice("MCP 事件流缺少调用结果。")

    def request(self, method, params=None, notify=False):
        packet = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            packet["params"] = params
        if not notify:
            self.sequence += 1
            packet["id"] = self.sequence
        with self.open(self.endpoint, "POST", packet) as response:
            if method == "initialize" and not self.legacy:
                session = response.headers.get("Mcp-Session-Id")
                if session:
                    if not session.isascii() or not session.isprintable() or len(session) > 1024:
                        raise Notice("无效的 MCP 会话 ID。")
                    self.headers["Mcp-Session-Id"] = session
            if notify:
                return
            if self.legacy:
                obj = self.read_event(self.messages, self.sequence)
            elif response.headers.get_content_type() == "text/event-stream":
                obj = self.read_event(events(response, self.timeout), self.sequence)
            else:
                raw = response.read(LIMIT + 1)
                if len(raw) > LIMIT:
                    raise Notice("MCP 响应过大。")
                obj = json.loads(raw)
        if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or obj.get("id") != self.sequence:
            raise Notice("MCP 响应与请求不匹配。")
        if "error" in obj or not isinstance(obj.get("result"), dict):
            raise Notice(f"MCP 服务未能完成 {method}。")
        result = obj["result"]
        return self.sanitized(result)

    def sanitized(self, result):
        for secret in self.secrets:
            for value in {secret, quote(secret, safe=""), quote_plus(secret, safe="")}:
                result = redact(result, value)
        return result

    def close(self):
        if self.stream:
            self.stream.close()
        if "Mcp-Session-Id" in self.headers:
            try:
                self.open(self.url, "DELETE").close()
            except Notice:
                pass

    def list_tools(self):
        found = {}
        cursor = None
        seen = set()
        for _ in range(12):
            result = self.request("tools/list", {"cursor": cursor} if cursor else {})
            tools = result.get("tools")
            if not isinstance(tools, list):
                raise Notice("服务未返回有效的工具清单。")
            for item in tools:
                if not isinstance(item, dict):
                    raise Notice("无效的工具定义。")
                name, schema = item.get("name"), item.get("inputSchema")
                desc = item.get("description") or ""
                if (not isinstance(name, str) or not 1 <= len(name) <= 128 or name in found
                        or not isinstance(schema, dict) or schema.get("type") != "object"
                        or not isinstance(desc, str)):
                    raise Notice("服务返回了无效或重复的工具定义。")
                found[name] = {"name": name, "description": desc[:3000], "inputSchema": schema}
                annotations = item.get("annotations")
                if isinstance(annotations,dict) and annotations.get("destructiveHint") is True:
                    found[name]["destructiveHint"] = True
            if len(found) > 256 or len(json.dumps(found)) > 350000:
                raise Notice("MCP 工具清单过大。")
            cursor = result.get("nextCursor")
            if not cursor:
                return {n: t for n, t in found.items() if n in self.tool_filter} if self.tool_filter else found
            if not isinstance(cursor, str) or cursor in seen:
                break
            seen.add(cursor)
        raise Notice("MCP 工具分页无效或页数过多。")


class Stdio:
    list_tools = Remote.list_tools
    sanitized = Remote.sanitized

    def __init__(self, process, config):
        self.process = process
        self.sequence = 0
        self.secrets = config.get("_redactions", [])
        self.timeout = config.get("tool_timeout", 30)
        self.tool_filter = config.get("tool_filter")

    def connect(self):
        result = self.request("initialize", {"protocolVersion": VERSIONS[0], "capabilities": {},
                              "clientInfo": {"name": "Personalbot", "version": "3"}})
        if result.get("protocolVersion") not in VERSIONS or "tools" not in result.get("capabilities", {}):
            raise Notice("stdio MCP 未报告兼容的协议和工具能力。")
        self.request("notifications/initialized", notify=True)

    def request(self, method, params=None, notify=False):
        from queue import Queue, Empty
        from threading import Thread
        self.sequence += 1
        packet = {"jsonrpc": "2.0", "method": method}
        if params is not None:
            packet["params"] = params
        if not notify:
            packet["id"] = self.sequence
        # A hung child may block writing as well as reading.
        done = Queue(maxsize=1)
        def exchange():
            try:
                self.process.stdin.write(json.dumps(packet).encode() + b"\n")
                self.process.stdin.flush()
                if notify:
                    done.put({})
                    return
                total = 0
                while total < LIMIT:
                    line = self.process.stdout.readline(LIMIT-total+1)
                    if not line:
                        break
                    total += len(line)
                    if total > LIMIT:
                        break
                    obj = json.loads(line)
                    if obj.get("jsonrpc") == "2.0" and "method" not in obj and obj.get("id") == packet["id"]:
                        done.put(obj.get("result"))
                        return
            except (OSError, ValueError, AttributeError):
                pass
            done.put(None)
        Thread(target=exchange, daemon=True).start()
        try:
            value = done.get(timeout=self.timeout)
        except Empty:
            raise Notice("隔离 MCP 服务响应超时。") from None
        if not isinstance(value, dict):
            raise Notice("隔离 MCP 服务未返回有效工具响应。")
        return self.sanitized(value)


@contextmanager
def session(config, secret, *, scope=None, assets=None):
    if config["type"] == "stdio":
        import terminal
        if not scope or not scope.root:
            raise Notice("本地 MCP 需要先选择工作区。")
        with scope.guard():
            pass
        if not hasattr(terminal, "stdio"):
            raise Notice("隔离环境尚未提供标准输入输出通道，已停止本地 MCP。")
        with terminal.stdio(scope.root, [config["command"], *config["args"]], scope=scope, assets=assets,
                            guest_env=config.get("env"), protected_args=config.get("_redactions")) as process:
            client = Stdio(process, config)
            client.connect()
            yield client
        return
    client = Remote(config, secret)
    try:
        client.connect()
        yield client
    except Notice:
        raise
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        raise Notice("MCP 连接中断或协议响应无效。") from None
    finally:
        client.close()




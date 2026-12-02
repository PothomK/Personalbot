"""Bounded HTTP GETs for public web tools. Validate and pin every redirect hop."""
import errno
import http.client
import ipaddress
import re
import socket
import ssl
import time
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

from project import Notice


def split_public_url(url):
    if not isinstance(url, str) or len(url) > 8192 or re.search(r"[\x00-\x20\x7f\\]", url):
        raise Notice("请输入有效的公开 HTTP 或 HTTPS 地址。")
    try:
        parsed = urlsplit(url)
        host = parsed.hostname or ""
        port = parsed.port
        if parsed.scheme not in ("http", "https") or not host or parsed.username is not None:
            raise ValueError
        if "%" in host or port == 0:
            raise ValueError
        host = host.encode("idna").decode().lower().rstrip(".")
        if ":" not in host and ("." not in host or not re.fullmatch(r"[a-z0-9.-]+", host)):
            raise ValueError
        if host.endswith((".localhost", ".local", ".internal", ".home.arpa")):
            raise ValueError
    except (ValueError, UnicodeError):
        raise Notice("地址无效或指向非公开主机。") from None
    return parsed, host, port or (443 if parsed.scheme == "https" else 80)


def public_addresses(host, port):
    addresses = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not addresses:
        raise Notice("公开地址未解析到可用 IP。")
    for _, _, _, _, addr in addresses:
        ip = ipaddress.ip_address(addr[0])
        # Embedded IPv4 and transition addresses may route to a private IPv4 peer.
        if (not ip.is_global or ip.is_multicast or
                (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo
                                      or ip in ipaddress.ip_network("64:ff9b::/96")
                                      or ip in ipaddress.ip_network("64:ff9b:1::/48")))):
            raise Notice("已阻止访问本机、内网或保留网络地址。")
        # A workstation can itself have a globally routable address. A local
        # bind detects it even when that adapter is absent from hostname DNS.
        family = socket.AF_INET6 if ip.version == 6 else socket.AF_INET
        with socket.socket(family, socket.SOCK_STREAM) as local:
            try:
                local.bind((str(ip), 0))
            except OSError as exc:
                # WSAEADDRNOTAVAIL / EADDRNOTAVAIL mean the IP is not assigned.
                if exc.errno not in (errno.EADDRNOTAVAIL, 10049):
                    raise Notice("无法验证目标与本机网络接口的边界。") from None
            else:
                raise Notice("已阻止访问本机网络接口。")
    return addresses


def _connect(addresses, deadline):
    for family, typ, proto, _, addr in addresses:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            break
        sock = socket.socket(family, typ, proto)
        try:
            sock.settimeout(min(5, remaining))
            sock.connect(addr)
            return sock
        except OSError:
            sock.close()
    raise Notice("公开主机连接失败或超时。")


def get(url, *, headers=None, limit=2_000_000, allow_redirects=True, truncate=False):
    chain = []
    deadline = time.monotonic() + 22
    try:
        for _ in range(7):
            p, host, port = split_public_url(url)
            url = p._replace(fragment="").geturl()
            if url in chain:
                raise Notice("网页发生重定向循环。")
            chain.append(url)
            addresses = public_addresses(host, port)
            conn = http.client.HTTPConnection(host, port)
            sock = _connect(addresses, deadline)
            try:
                sock.settimeout(max(0.1, deadline - time.monotonic()))
                if p.scheme == "https":
                    sock = ssl.create_default_context().wrap_socket(sock, server_hostname=host)
                conn.sock = sock
                target = urlunsplit(("", "", quote(p.path or "/", safe="/!$&'()*+,;=:@%-._~"),
                                     quote(p.query, safe="/?!$&'()*+,;=:@%-._~"), ""))
                outgoing = {"User-Agent": "Mozilla/5.0 (compatible; Personalbot/3.0)", "Accept-Encoding": "identity"}
                if headers:
                    outgoing.update(headers)
                # Explicit Host works for HTTP and HTTPS, including non-default ports.
                authority = "[" + host + "]" if ":" in host else host
                if port != (443 if p.scheme == "https" else 80):
                    authority += ":" + str(port)
                outgoing["Host"] = authority
                conn.request("GET", target, headers=outgoing)
                with conn.getresponse() as response:
                    if response.status in (301, 302, 303, 307, 308):
                        location = response.getheader("Location")
                        if not allow_redirects or headers or not location:
                            raise Notice("服务返回了未获准的重定向。")
                        if re.search(r"[\x00-\x1f\x7f\\]", location):
                            raise Notice("服务返回了无效的重定向。")
                        url = urljoin(url, location)
                        continue
                    if not 200 <= response.status < 300:
                        raise Notice(f"公开服务返回 HTTP {response.status}。")
                    data = bytearray()
                    while len(data) <= limit:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0:
                            raise Notice("公开网页读取超时。")
                        sock.settimeout(remaining)
                        block = response.read1(min(65536, limit + 1 - len(data)))
                        if not block:
                            break
                        data.extend(block)
                    if len(data) > limit and not truncate:
                        raise Notice("公开服务返回的内容过大。")
                    return bytes(data[:limit]), response.headers, chain, len(data) > limit
            finally:
                conn.close()
                sock.close()
        raise Notice("公开网页重定向次数过多。")
    except (OSError, http.client.HTTPException, UnicodeError, ValueError) as exc:
        if isinstance(exc, Notice):
            raise
        raise Notice("公开网页连接失败，请检查网络、TLS 和服务可用性。") from None

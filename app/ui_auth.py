"""Local browser sessions. The instance signing key is never served over HTTP."""
import ctypes
from ctypes import wintypes
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time

from project import Notice
import provider


def vault_name(profile):
    identity = os.path.normcase(os.path.abspath(profile)).encode("utf-8")
    return "Personalbot/ui-instance/" + hashlib.sha256(identity).hexdigest()


def save_instance(profile, url, key):
    provider.put_key(vault_name(profile), json.dumps([url, key]))


def clear_instance(profile):
    if not provider.vault.CredDeleteW(wintypes.LPCWSTR(vault_name(profile)), 1, 0) and ctypes.get_last_error() != 1168:
        raise Notice("Windows 未能移除已结束实例的会话记录。")


def local_browser_url(profile, expected_url):
    raw = provider.key(vault_name(profile))
    if not raw:
        raise Notice("本机实例尚未准备好，请重新双击 Personalbot。")
    base, key = json.loads(raw)
    if base != expected_url.rstrip("/") or not re.fullmatch(r"http://127\.0\.0\.1:[0-9]{1,5}", base):
        raise Notice("本机实例地址已变化，请重新双击 Personalbot。")
    return launch_url(base, key)


def launch_url(base, key):
    base = base.rstrip("/")
    nonce = str(int(time.time())) + "." + secrets.token_urlsafe(24)
    signature = hmac.digest(key.encode("ascii"), (base + "|" + nonce).encode("ascii"), "sha256").hex()
    return base + "/#open=" + nonce + "." + signature


class Sessions:
    def __init__(self):
        self.key = secrets.token_hex(32)
        self.lock = threading.Lock()
        self.used = {}
        self.tokens = {}

    def issue(self, base, ticket):
        if not isinstance(ticket, str) or not re.fullmatch(r"[0-9]{1,12}\.[A-Za-z0-9_-]{32}\.[a-f0-9]{64}", ticket):
            raise Notice("请从 Personalbot 启动器重新打开网页。")
        stamp, nonce, signature = ticket.split(".")
        now = time.time()
        signed = (base.rstrip("/") + "|" + stamp + "." + nonce).encode("ascii")
        expected = hmac.digest(self.key.encode("ascii"), signed, "sha256").hex()
        with self.lock:
            self.used = {k:v for k,v in self.used.items() if v >= now}
            if not (0 <= now - int(stamp) <= 120 and hmac.compare_digest(expected, signature)
                    and nonce not in self.used and len(self.used) < 512):
                raise Notice("启动链接已失效，请重新双击 Personalbot。")
            self.used[nonce] = int(stamp) + 120
            token = secrets.token_urlsafe(32)
            self.tokens[hashlib.sha256(token.encode()).digest()] = now
            if len(self.tokens) > 128:
                del self.tokens[next(iter(self.tokens))]
            return token

    def allows(self, token):
        if not token or not re.fullmatch("[A-Za-z0-9_-]{43}", token):
            return False
        with self.lock:
            return hashlib.sha256(token.encode()).digest() in self.tokens

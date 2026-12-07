"""iLink file downloads adapted from nanobot 149d2b8 (vendor/nanobot-LICENSE.txt)."""
import base64
import ctypes
import re
import struct
from urllib.error import URLError
from urllib.parse import quote, urlsplit
from urllib.request import build_opener

import attachments
from project import Notice
from provider import NoRedirect

CDN = "https://novac2c.cdn.weixin.qq.com/c2c"


def decrypt(data, encoded_key):
    # iLink uses AES-128-ECB with PKCS#7 and sends either raw or hex key bytes in base64.
    try:
        key = base64.b64decode(encoded_key, validate=True)
        if re.fullmatch(b"[a-fA-F0-9]{32}", key):
            key = bytes.fromhex(key.decode("ascii"))
    except (TypeError, ValueError):
        key = b""
    if len(key) != 16 or not data or len(data) % 16:
        raise Notice("微信附件密钥或文件数据不完整，请重新发送文件。")
    api = ctypes.windll.advapi32
    provider, handle = ctypes.c_void_p(), ctypes.c_void_p()
    # PROV_RSA_AES, ephemeral context; import a PLAINTEXTKEYBLOB with CALG_AES_128.
    blob = struct.pack("<BBHII", 8, 2, 0, 0x660e, 16) + key
    if not api.CryptAcquireContextW(ctypes.byref(provider), None, None, 24, 0xf0000000):
        raise Notice("Windows 无法初始化微信附件解密。")
    try:
        mode = ctypes.c_uint32(2)  # CRYPT_MODE_ECB
        buf = ctypes.create_string_buffer(data, len(data))
        length = ctypes.c_uint32(len(data))
        if not (api.CryptImportKey(provider, blob, len(blob), None, 0, ctypes.byref(handle))
                and api.CryptSetKeyParam(handle, 4, ctypes.byref(mode), 0)
                and api.CryptDecrypt(handle, None, True, 0, buf, ctypes.byref(length))):
            raise Notice("微信附件解密失败，请重新发送原文件。")
        return buf.raw[:length.value]
    finally:
        if handle.value:
            api.CryptDestroyKey(handle)
        api.CryptReleaseContext(provider, 0)


def download(item, limit):
    if not isinstance(item, dict):
        raise Notice("微信文件消息不完整，请重新发送。")
    name = attachments.clean_name(item.get("file_name"))
    media = item.get("media")
    if not isinstance(media, dict):
        raise Notice("微信文件缺少下载信息，请重新发送。")
    urls = []
    full = media.get("full_url")
    if isinstance(full, str):
        parsed = urlsplit(full)
        if parsed.scheme == "https" and re.fullmatch(r"(?:[a-z0-9-]+\.)*cdn\.weixin\.qq\.com", parsed.netloc):
            urls.append(full)
    param = media.get("encrypt_query_param")
    if isinstance(param, str) and param:
        urls.append(CDN+"/download?encrypted_query_param="+quote(param, safe=""))
    for url in urls:
        try:
            with build_opener(NoRedirect()).open(url, timeout=25) as response:
                encrypted = response.read(limit + 17)
        except (URLError, OSError):
            continue
        if len(encrypted) > limit + 16:
            raise Notice("微信附件超过大小限制：单个最大 8 MiB，每条消息合计最大 16 MiB。")
        plain = decrypt(encrypted, media.get("aes_key"))
        if len(plain) > limit:
            raise Notice("微信附件超过大小限制：单个最大 8 MiB，每条消息合计最大 16 MiB。")
        return name, plain
    raise Notice("无法从微信下载文件，请重新发送原文件。")

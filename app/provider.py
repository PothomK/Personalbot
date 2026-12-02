import ctypes as c
import base64
import hashlib
import json
import re
import secrets
import urllib.error
import urllib.request
from ctypes import wintypes as w
from urllib.parse import urlsplit
from project import Notice

PRESETS = {
    "OpenAI": ["https://api.openai.com/v1", "gpt-4.1-mini"],
    "DeepSeek": ["https://api.deepseek.com", "deepseek-flash"],
    "Kimi": ["https://api.moonshot.cn/v1", ""],
    "通义千问": ["https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus"],
    "智谱": ["https://open.bigmodel.cn/api/paas/v4", ""],
    "硅基流动": ["https://api.siliconflow.cn/v1", ""],
    "自定义": ["", ""],
}
class Credential(c.Structure):
    _fields_ = [("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR),
                ("Comment", w.LPWSTR), ("LastWritten", w.FILETIME), ("BlobSize", w.DWORD),
                ("Blob", c.c_void_p), ("Persist", w.DWORD), ("Count", w.DWORD),
                ("Attributes", c.c_void_p), ("Alias", w.LPWSTR), ("User", w.LPWSTR)]

vault = c.WinDLL("Advapi32", use_last_error=True)

def vision_enabled(cfg):
    if isinstance(cfg.get("vision"), bool):
        return cfg["vision"]
    model = cfg.get("model", "").lower()
    return cfg.get("provider") == "OpenAI" and bool(re.fullmatch(
        r"gpt-4(?:\.1(?:-mini|-nano)?|o(?:-mini)?)(?:-\d{4}-\d{2}-\d{2})?", model))


def config(provider, base, model, vision=None):
    base = base.strip().rstrip("/")
    u = urlsplit(base)
    if not u.hostname or u.username or u.password or u.query or u.fragment or not (
            u.scheme == "https" or u.scheme == "http" and u.hostname in {"localhost","127.0.0.1","::1"}):
        raise Notice("请使用 HTTPS API 地址，本机接口也可使用 HTTP。")
    if provider not in PRESETS or not model.strip():
        raise Notice("请填写服务商提供的模型名称。")
    cfg = dict(provider=provider, base=base, model=model.strip(),
               credential="Personalbot/" + hashlib.sha256(base.encode()).hexdigest())
    if vision is not None and not isinstance(vision, bool):
        raise Notice("图片输入能力设置无效。")
    cfg["vision"] = vision_enabled(cfg) if vision is None else vision
    return cfg

def put_key(target, value):
    data = value.encode("utf-8")
    blob = c.create_string_buffer(data)
    cred = Credential(Type=1, TargetName=target, BlobSize=len(data),
                      Blob=c.cast(blob,c.c_void_p), Persist=2, User="Personalbot")
    if not vault.CredWriteW(c.byref(cred), 0):
        raise Notice("Windows 凭据管理器未能保存密钥。")

def key(target):
    ptr = c.POINTER(Credential)()
    if not vault.CredReadW(w.LPCWSTR(target), 1, 0, c.byref(ptr)):
        if c.get_last_error() == 1168:
            return ""
        raise Notice("Windows 凭据管理器不可用。")
    try:
        return c.string_at(ptr.contents.Blob, ptr.contents.BlobSize).decode()
    finally:
        vault.CredFree(ptr)

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None

def completion(cfg, messages, tools):
    from attachments import ImageCopy, expand_requested_images

    def encode_image(value):
        if isinstance(value, ImageCopy):
            return "data:" + value.mime + ";base64," + base64.b64encode(value.data).decode("ascii")
        return value

    messages = expand_requested_images(cfg, messages)
    outgoing = []
    for message in messages:
        if message["role"] == "user" and isinstance(message.get("content"), list):
            parts = []
            for part in message["content"]:
                if part["type"] == "image_url":
                    parts.append({"type": "image_url", "image_url": {"url": encode_image(part["image_url"]["url"])}})
                else:
                    parts.append(part)
            message = dict(message, content=parts)
        outgoing.append(message)
    secret = key(cfg["credential"])
    body = dict(model=cfg["model"], messages=outgoing)
    if tools:
        body["tools"] = tools
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    req = urllib.request.Request(cfg["base"] + "/chat/completions", json.dumps(body).encode(), headers)
    try:
        with urllib.request.build_opener(NoRedirect()).open(req, timeout=90) as res:
            raw = res.read(2000001)
        if len(raw) > 2000000:
            raise Notice("模型响应过长。")
        if secret:
            raw = raw.replace(secret.encode(), b"[redacted]")
        return json.loads(raw)["choices"][0]["message"]
    except urllib.error.HTTPError as e:
        raise Notice(f"模型接口返回 HTTP {e.code}，请检查地址、模型名与凭据。") from None
    except (OSError, KeyError, IndexError, ValueError) as e:
        raise Notice("未取得有效模型回复，请检查网络和接口配置后重试。") from None

def tool(name, description, properties, required=()):
    return {"type":"function","function":{"name":name,"description":description,
            "parameters":{"type":"object","properties":{k:{"type":v} for k,v in properties.items()},
                          "required":list(required),"additionalProperties":False}}}

def probe(cfg):
    messages = [{"role":"user","content":"Call local_probe, then return exactly its returned value."}]
    schema = [tool("local_probe","Get a random local value",{})]
    msg = completion(cfg, messages, schema)
    calls = msg.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] != "local_probe":
        raise Notice("模型未请求连接测试工具。")
    nonce = secrets.token_hex(12)
    messages.extend([msg, {"role":"tool","tool_call_id":calls[0]["id"],"content":nonce}])
    if nonce not in (completion(cfg, messages, schema).get("content") or ""):
        raise Notice("模型未返回本机工具的测试值。")
    return "工具调用往返成功"


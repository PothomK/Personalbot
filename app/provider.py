import ctypes as c
import base64
import hashlib
import http.client
import json
import math
import re
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from ctypes import wintypes as w
from email.utils import parsedate_to_datetime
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


DEFAULT_CHAT_BUDGET=32_000
CHAT_BUDGETS=(DEFAULT_CHAT_BUDGET,64_000,128_000,256_000)
DEFAULT_CALL_LIMIT=16
CALL_LIMITS=(4,8,DEFAULT_CALL_LIMIT,32,64)
REASONING_EFFORTS=("none","minimal","low","medium","high","xhigh","max")

def config(provider,base,model,vision=None,stream=False,chat_budget=DEFAULT_CHAT_BUDGET,reasoning_effort=None,
           stream_usage=False,call_limit=DEFAULT_CALL_LIMIT):
    base = base.strip().rstrip("/")
    u = urlsplit(base)
    if not u.hostname or u.username or u.password or u.query or u.fragment or not (
            u.scheme == "https" or u.scheme == "http" and u.hostname in {"localhost","127.0.0.1","::1"}):
        raise Notice("请使用 HTTPS API 地址，本机接口也可使用 HTTP。")
    if provider not in PRESETS or not model.strip():
        raise Notice("请填写服务商提供的模型名称。")
    cfg = dict(provider=provider, base=base, model=model.strip(),
               credential="Personalbot/" + hashlib.sha256(base.encode()).hexdigest())
    if reasoning_effort not in (None,""):
        if reasoning_effort not in REASONING_EFFORTS:
            raise Notice("推理强度选项无效。")
        cfg["reasoning_effort"]=reasoning_effort
    if vision is not None and not isinstance(vision, bool):
        raise Notice("图片输入能力设置无效。")
    cfg["vision"] = vision_enabled(cfg) if vision is None else vision
    if type(stream) is not bool or type(stream_usage) is not bool:
        raise Notice("流式回复设置无效。")
    if stream:
        cfg["stream"] = True
        if stream_usage: cfg["stream_usage"]=True
    if type(chat_budget) is not int or chat_budget not in CHAT_BUDGETS:
        raise Notice("请选择有效的对话上下文预算。")
    if chat_budget!=DEFAULT_CHAT_BUDGET:
        cfg["chat_budget"]=chat_budget
    if type(call_limit) is not int or call_limit not in CALL_LIMITS:
        raise Notice("请选择有效的每轮模型调用上限。")
    if call_limit!=DEFAULT_CALL_LIMIT:
        cfg["call_limit"]=call_limit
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


class ModelConnection:
    def __init__(self):
        self.sock = None
        self.interrupted = False

    def attach(self, sock):
        with _request_lock:
            if self.interrupted:
                raise ConnectionAbortedError()
            self.sock = sock


_current_request = ContextVar("model_request", default=None)
_requests = {}
_request_lock = threading.Lock()


@contextmanager
def model_request(token):
    control = ModelConnection()
    reset = _current_request.set(control)
    with _request_lock:
        _requests[token] = control
    try:
        yield control
    finally:
        with _request_lock:
            _requests.pop(token, None)
        _current_request.reset(reset)


def interrupt_request(token):
    with _request_lock:
        control = _requests.get(token)
        if not control:
            return
        control.interrupted = True
        sock = control.sock
    if sock is not None:
        with suppress(OSError):
            socket.socket.shutdown(sock, socket.SHUT_RDWR)


class _TrackedConnection:
    def connect(self):
        super().connect()
        _current_request.get().attach(self.sock)


class _HTTPConnection(_TrackedConnection, http.client.HTTPConnection):
    pass


class _HTTPSConnection(_TrackedConnection, http.client.HTTPSConnection):
    pass


class _ModelHandler(urllib.request.HTTPHandler, urllib.request.HTTPSHandler):
    def http_open(self, req):
        return self.do_open(_HTTPConnection, req)

    def https_open(self, req):
        return self.do_open(_HTTPSConnection, req)

def _redact(value, secret):
    if not secret:
        return value
    if isinstance(value,str):
        return value.replace(secret,"[redacted]")
    if isinstance(value,list):
        return [_redact(item,secret) for item in value]
    if isinstance(value,dict):
        return {key:_redact(item,secret) for key,item in value.items()}
    return value

def _unicode_text(text, errors):
    if re.search(r"[\ud800-\udfff]",text):
        return text.encode("utf-16-le","surrogatepass").decode("utf-16-le",errors)
    return text

class CompletionMessage(dict):
    def __init__(self, message, usage, finish=None, *, secret=""):
        if not isinstance(message,dict) or message.get("role","assistant")!="assistant":
            raise Notice("模型接口返回了无效的助手消息。")
        if finish=="content_filter":
            raise Notice("模型服务停止生成了本次回复。")
        if isinstance(message.get("content"),str):
            message=dict(message,content=_unicode_text(message["content"],"replace"))
        message=_redact(message,secret)
        calls=message.get("tool_calls")
        if calls is not None and (not isinstance(calls,list) or len(calls)>12):
            raise Notice("模型工具请求列表无效，本批工具未执行。")
        if finish=="length" and calls:
            raise Notice("模型在工具请求返回完毕前达到输出长度上限，本批工具未执行。")
        if calls and finish not in (None,"tool_calls","stop"):
            raise Notice("模型工具请求未正常结束，本批工具未执行。")
        ids=set()
        for call in calls or ():
            if not isinstance(call,dict) or call.get("type","function")!="function":
                raise Notice("模型工具请求类型无效，本批工具未执行。")
            call_id=call.get("id")
            if not isinstance(call_id,str) or not call_id.strip() or call_id in ids:
                raise Notice("模型工具请求标识缺失或重复，本批工具未执行。")
            ids.add(call_id)
            fn=call.get("function")
            if not isinstance(fn,dict) or not isinstance(fn.get("name"),str) or not fn["name"].strip():
                raise Notice("模型工具请求缺少函数名称，本批工具未执行。")
            try:
                args=fn.get("arguments")
                parsed=json.loads(args) if isinstance(args,str) else None
                if not isinstance(parsed,dict):
                    raise ValueError
                call_id.encode("utf-8")
                fn["name"].encode("utf-8")
                json.dumps(parsed,ensure_ascii=False,allow_nan=False).encode("utf-8")
            except (ValueError,RecursionError):
                raise Notice("模型工具参数需要是完整的 JSON 对象，本批工具未执行。") from None
        super().__init__(message)
        self.setdefault("role","assistant")
        self.partial_detail = {"length":"回复达到模型输出长度上限。",
                               "interrupted":"模型连接中断，已保留收到的部分回复。"}.get(finish,"")
        self.incomplete = bool(self.partial_detail)
        self.tokens = None
        self.reasoning_tokens=None
        if isinstance(usage,dict):
            counts = usage.get("prompt_tokens"),usage.get("completion_tokens")
            if all(type(value) is int and 0<=value<=1_000_000_000 for value in counts):
                self.tokens = counts
                details=usage.get("completion_tokens_details")
                reasoning=details.get("reasoning_tokens") if isinstance(details,dict) else None
                if type(reasoning) is int and 0<=reasoning<=counts[1]:
                    self.reasoning_tokens=reasoning

def _partial_text(text, secret):
    joined="".join(text)
    if joined and 0xd800<=ord(joined[-1])<=0xdbff:
        joined=joined[:-1]
    partial = _redact(_unicode_text(joined,"replace"),secret)
    for length in range(min(len(secret)-1,len(partial)),0,-1):
        if partial.endswith(secret[:length]):
            return partial[:-length]
    return partial

def _stream_message(response, secret, publish):
    text = []
    calls = {}
    size = 0
    next_update = 0
    finish = None
    usage = None
    while size <= 2_000_000:
        try:
            line = response.readline(2_000_001-size)
        except (OSError,http.client.IncompleteRead):
            break
        if not line:
            break
        size += len(line)
        if not line.startswith(b"data:"):
            continue
        data = line[5:].strip()
        if data == b"[DONE]":
            break
        try:
            chunk = json.loads(data)
        except ValueError:
            if not line.endswith(b"\n"):
                break
            raise
        if "error" in chunk:
            raise Notice("模型中断了流式回复。")
        if chunk.get("usage") is not None:
            usage = chunk["usage"]
        for choice in chunk.get("choices",[]):
            if choice.get("index",0) != 0:
                continue
            delta = choice.get("delta",{})
            if delta.get("content"):
                text.append(delta["content"])
                if publish and not calls and time.monotonic() >= next_update:
                    publish(_partial_text(text,secret))
                    next_update = time.monotonic() + .25
            for part in delta.get("tool_calls",[]):
                if not isinstance(part,dict) or part.get("type","function")!="function":
                    raise Notice("模型流式工具请求类型无效，本批工具未执行。")
                idx = part["index"]
                if type(idx) is not int or not 0 <= idx < 12:
                    raise Notice("模型返回了无效的流式工具序号。")
                call = calls.setdefault(idx,{"id":"","type":"function","function":{"name":"","arguments":""}})
                call["id"] += part.get("id") or ""
                for field in ("name","arguments"):
                    call["function"][field] += (part.get("function") or {}).get(field) or ""
            if choice.get("finish_reason"):
                finish = choice["finish_reason"]
    if finish is None and not calls and size<=2_000_000:
        partial=_partial_text(text,secret)
        if partial.strip():
            return CompletionMessage({"role":"assistant","content":partial},usage,"interrupted")
    if size > 2_000_000 or finish not in ("stop","tool_calls","length","content_filter"):
        raise Notice("流式回复超限或未完整结束，请重试。")
    message = {"role":"assistant","content":"".join(text) or None}
    if calls:
        try:
            for call in calls.values():
                call["id"]=_unicode_text(call["id"],"strict")
                for field in ("name","arguments"):
                    call["function"][field]=_unicode_text(call["function"][field],"strict")
        except UnicodeError:
            raise Notice("模型工具请求包含无效字符，本批工具未执行。") from None
        message["tool_calls"] = [calls[i] for i in sorted(calls)]
    return CompletionMessage(message,usage,finish,secret=secret)

class RetryLater(Notice):
    def __init__(self,code,delay):
        reason="模型接口暂时限制请求" if code==429 else "模型服务暂时不可用"
        super().__init__(f"{reason}（HTTP {code}）。服务商建议间隔 {delay} 秒。")
        self.retry_at=time.time()+delay

def retry_delay(value):
    try:
        value=value.strip()
        seconds=int(value) if value.isascii() and value.isdigit() else math.ceil(parsedate_to_datetime(value).timestamp()-time.time())
    except (ValueError,TypeError,OverflowError,OSError):
        return None
    return seconds if 0<seconds<=86400 else None

def _http_detail(error,body):
    code=error.code
    if code in (400,413,422):
        try:
            detail=json.loads(error.read(8192))["error"]
        except (ValueError,TypeError,KeyError,OSError,http.client.IncompleteRead,RecursionError):
            detail=None
        if isinstance(detail,dict):
            param=detail.get("param")
            message=detail.get("message")
            message=message if isinstance(message,str) else ""
            if detail.get("code")=="context_length_exceeded":
                return f"请求超过此模型的上下文长度（HTTP {code}）。请缩短本次输入、减少附件，或在模型设置中调低对话上下文预算。"
            if "reasoning_effort" in body and (param=="reasoning_effort" or "reasoning_effort" in message):
                return f"模型接口未接受推理强度 {body['reasoning_effort']}（HTTP {code}）。请选择该模型支持的档位或「服务商默认」。"
            if "stream_options" in body and (param in ("stream_options","stream_options.include_usage") or
                    "stream_options" in message or "include_usage" in message):
                return f"模型接口未接受流式用量选项（HTTP {code}）。请在模型设置中关闭「请求流式 token 用量」后重试。"
    if code==429:
        return "模型接口暂时限制请求（HTTP 429）。请稍后重试，并检查服务商的用量限制。"
    hint={401:"请在模型设置中检查凭据。",403:"请检查服务商账号是否有权调用此模型。",
          404:"请核对 API 基础地址和模型名称。",413:"请求过大，请缩短问题或减少附件。"}
    return f"模型接口返回 HTTP {code}。"+hint.get(code,"服务暂时不可用，请稍后重试。" if 500<=code<600 else "请检查模型设置。")

def completion(cfg, messages, tools, *, publish=None):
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
    if cfg.get("reasoning_effort"):
        body["reasoning_effort"]=cfg["reasoning_effort"]
    if cfg.get("stream") and publish:
        body["stream"] = True
        if cfg.get("stream_usage"): body["stream_options"]={"include_usage":True}
    if tools:
        body["tools"] = tools
    headers = {"Content-Type": "application/json"}
    if secret:
        headers["Authorization"] = "Bearer " + secret
    req = urllib.request.Request(cfg["base"] + "/chat/completions", json.dumps(body).encode(), headers)
    try:
        control = _current_request.get()
        if control and control.interrupted:
            raise ConnectionAbortedError()
        handlers = [_ModelHandler()] if control else []
        with urllib.request.build_opener(NoRedirect(), *handlers).open(req, timeout=90) as res:
            if res.headers.get_content_type() == "text/event-stream":
                return _stream_message(res,secret,publish)
            raw = res.read(2000001)
        if len(raw) > 2000000:
            raise Notice("模型响应过长。")
        result = json.loads(raw)
        choice = result["choices"][0]
        return CompletionMessage(choice["message"],result.get("usage"),choice.get("finish_reason"),secret=secret)
    except urllib.error.HTTPError as e:
        with e:
            if e.code in (429,503):
                delay=retry_delay(e.headers.get("Retry-After",""))
                if delay:
                    raise RetryLater(e.code,delay) from None
            raise Notice(_http_detail(e,body)) from None
    except Notice:
        raise
    except (OSError, http.client.HTTPException, KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError):
        raise Notice("未取得有效模型回复，请检查网络和接口配置后重试。") from None

def tool(name, description, properties, required=()):
    return {"type":"function","function":{"name":name,"description":description,
            "parameters":{"type":"object","properties":{k:{"type":v} for k,v in properties.items()},
                          "required":list(required),"additionalProperties":False}}}

def probe(cfg):
    messages = [{"role":"user","content":"Call local_probe, then return exactly its returned value."}]
    schema = [tool("local_probe","Get a random local value",{})]
    options = {"publish":lambda text:None} if cfg.get("stream") else {}
    msg = completion(cfg, messages, schema, **options)
    calls = msg.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] != "local_probe":
        raise Notice("模型未请求连接测试工具。")
    nonce = secrets.token_hex(12)
    messages.extend([msg, {"role":"tool","tool_call_id":calls[0]["id"],"content":nonce}])
    if nonce not in (completion(cfg, messages, schema, **options).get("content") or ""):
        raise Notice("模型未返回本机工具的测试值。")
    return "工具调用往返成功"


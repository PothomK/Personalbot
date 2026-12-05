"""Personalbot public search and reading tools.

Credential URL rules and Brave mapping adapted from nanobot
(see vendor/nanobot-LICENSE.txt). Uses only the bundled Python runtime.
"""
import ctypes
import hashlib
import html
import json
import re
from xml.etree import ElementTree
from html.parser import HTMLParser
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

import operations
import provider
import public_http
from project import Notice
from file_policy import external_risk
from storage import db

ACTIONS = {"web_config", "web_save", "web_test_search", "web_test_read"}
NAMES = {"web_search", "web_read"}
DEFAULTS = dict(enabled=False, provider="bing", brave_saved=False)
PROVIDERS = {"bing": "Bing RSS", "brave": "Brave Search"}
BRAVE_CREDENTIAL = "Personalbot/Web/brave"
CREDENTIAL_FIELDS = set("""access_token api-key api-token apikey api_key api_token auth authorization
client_assertion client_secret code credential credentials id_token jwt key password passwd private_key pwd
refresh_token samlresponse secret session session_id session_token sessionid sig signature sso_token ticket token""".split())


def _config(c):
    row = c.execute("select value from settings where name='web_v3'").fetchone()
    return dict(DEFAULTS, **(json.loads(row[0]) if row else {}))


def _save(args):
    search = args.get("provider")
    if search not in PROVIDERS or type(args.get("enabled")) is not bool:
        raise Notice("网页工具配置无效。")
    value = args.get("brave_key", "")
    if not isinstance(value, str) or len(value) > 2048 or (value and not re.fullmatch(r"[!-~]+", value)):
        raise Notice("密钥无效，请重新填写。")
    with db() as c:
        c.execute("begin immediate")
        cfg = _config(c)
        cfg.update(enabled=args["enabled"], provider=search)
        if args.get("brave_forget") is True:
            if not provider.vault.CredDeleteW(ctypes.c_wchar_p(BRAVE_CREDENTIAL), 1, 0) and ctypes.get_last_error() != 1168:
                raise Notice("Windows 凭据管理器未能清除密钥。")
            cfg["brave_saved"] = False
        elif value:
            provider.put_key(BRAVE_CREDENTIAL, value)
            cfg["brave_saved"] = True
        c.execute("insert or replace into settings values('web_v3',?)", (json.dumps(cfg),))
    return cfg


def carries_credentials(url):
    try:
        p = urlsplit(url)
        if p.username is not None or p.password is not None:
            return True
        fragment = unquote(p.fragment)
        if fragment and (re.search(r"[=&?@]", fragment)
                         or re.fullmatch(r"(?:[a-fA-F\d]{32,}|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_.-]+)", fragment)):
            return True
        for name, _ in parse_qsl(p.query.replace(";", "&"), keep_blank_values=True):
            name = name.casefold().strip()
            if name in CREDENTIAL_FIELDS or name.startswith(("x-amz-", "x-goog-")):
                return True
        return bool(re.search(r"/(?:token|apikey|api_key|password|secret)/[^/]+", p.path, re.I))
    except ValueError:
        return True


def safe_link(url):
    if not carries_credentials(url):
        return url
    try:
        p = urlsplit(url)
        host = p.hostname
        if host is not None:
            return f"{p.scheme}://{host}/[已隐藏敏感链接]"
    except ValueError:
        pass
    return "[已隐藏敏感链接]"


def redact_links(text):
    if isinstance(text, dict):
        return {k: redact_links(v) for k, v in text.items()}
    if isinstance(text, list):
        return [redact_links(v) for v in text]
    if not isinstance(text, str):
        return text
    return re.sub(r"""https?://[^\s<>"'\\]+""", lambda m: safe_link(m[0]), text, flags=re.I)


def schemas():
    with db() as c:
        if not _config(c)["enabled"]:
            return []
    return [
        provider.tool("web_search", "Search public documentation using library names, versions and error codes. Results are snippets only.",
                      {"query": "string"}, ["query"]),
        provider.tool("web_read", "Read a public HTTP(S) URL. For a long document continue from next_start (character offset). Cite the returned source.",
                      {"url": "string", "start": "integer"}, ["url"])]


class Article(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.general, self.article, self.title = [], [], []
        self.skip, self.in_title = 0, False
        self.main_stack = []

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script", "nav", "footer", "noscript", "svg", "template"):
            self.skip += 1
        if (tag in ("article", "main") or dict(attrs).get("role") == "main"
                or self.main_stack and tag == self.main_stack[-1]):
            self.main_stack.append(tag)
        if tag == "title":
            self.in_title = True
        if tag in ("p", "br", "div", "li", "pre", "section", "h1", "h2", "h3", "h4"):
            self.handle_data("\n")

    def handle_endtag(self, tag):
        if tag in ("style", "script", "nav", "footer", "noscript", "svg", "template"):
            self.skip = max(0, self.skip - 1)
        if self.main_stack and self.main_stack[-1] == tag:
            self.main_stack.pop()
        if tag == "title":
            self.in_title = False
        if tag in ("p", "div", "li", "pre", "section", "h1", "h2", "h3", "h4"):
            self.handle_data("\n")

    def handle_data(self, text):
        if self.skip:
            return
        if self.in_title:
            self.title.append(text)
            return
        self.general.append(text)
        if self.main_stack:
            self.article.append(text)


def _clean(value, size):
    return " ".join(html.unescape(value).split())[:size]


def _search(cfg, query):
    args = urlencode({"q": query})
    name = cfg["provider"]
    if name == "bing":
        data, _, _, _ = public_http.get("https://www.bing.com/search?format=rss&" + args)
        try:
            rss = ElementTree.fromstring(data)
            rows = [dict(url=node.findtext("link") or "", title=node.findtext("title") or "",
                         excerpt=node.findtext("description") or "") for node in rss.findall("./channel/item")]
        except ElementTree.ParseError:
            raise Notice("Bing 未返回可读取的 RSS 搜索结果。") from None
    elif name == "brave":
        key = provider.key(BRAVE_CREDENTIAL) if cfg["brave_saved"] else ""
        if not key:
            raise Notice("请在网页工具设置中保存 Brave Search 密钥。")
        data, _, _, _ = public_http.get("https://api.search.brave.com/res/v1/web/search?count=5&" + args,
                                       headers={"X-Subscription-Token": key}, allow_redirects=False)
        try:
            payload = json.loads(data.replace(key.encode(), b"[redacted]"))
            rows = [dict(url=row["url"], title=row["title"], excerpt=row.get("description") or "")
                    for row in payload["web"]["results"]]
        except (ValueError, TypeError, IndexError, KeyError):
            raise Notice("Brave Search 返回了无法解析的结果。") from None
    else:
        raise Notice("网页搜索服务无效，请在网页工具设置中重新选择。")
    sources = []
    for row in rows:
        try:
            public_http.split_public_url(row["url"])
        except Notice:
            continue
        if carries_credentials(row["url"]) or len(row["url"].encode()) > 500:
            continue
        sources.append(dict(url=row["url"], title=_clean(row["title"], 120),
                            excerpt=_clean(re.sub(r"<[^>]+>", "", row["excerpt"]), 260), method=PROVIDERS[name]))
        if len(sources) == 5:
            break
    if not sources:
        raise Notice(PROVIDERS[name] + " 未返回可用的公开搜索结果。")
    return redact_links(dict(kind="snippet", query=query, sources=sources, untrusted=True))


def _read(url, start=0):
    if type(start) is not int or start < 0:
        raise Notice("正文起始位置须为非负整数。")
    raw, headers, chain, truncated = public_http.get(url, truncate=True)
    target = chain[-1]
    original = urlsplit(url)
    source = url if (original.fragment and original._replace(fragment="").geturl() == target
                     and not carries_credentials(url)) else target
    mime = headers.get_content_type()
    if mime.startswith("image/"):
        if truncated:
            raise Notice("图片超过 2 MB 读取上限。")
        return dict(kind="image", sources=[dict(url=safe_link(source), title="图片",
                    excerpt=f"{mime} · {len(raw)} 字节 · SHA-256 {hashlib.sha256(raw).hexdigest()}",
                    method="本机直接获取")], untrusted=True)
    if not (mime.startswith("text/") or mime in ("application/json", "application/xhtml+xml", "application/xml")):
        raise Notice("该内容类型暂不支持正文提取。")
    try:
        text = raw.decode(headers.get_content_charset() or "utf-8", errors="replace")
    except LookupError:
        text = raw.decode("utf-8", "replace")
    title = ""
    if mime in ("text/html", "application/xhtml+xml"):
        doc = Article()
        doc.feed(text)
        text = "".join(doc.article or doc.general)
        text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
        title = "".join(doc.title)
    if not text.strip():
        raise Notice("网页没有可读取的正文。")
    # Keep tool replies within Personalbot's active-turn byte budget for CJK text.
    text = redact_links(text)
    if any(carries_credentials(s) for s in [url, *chain]):
        for s in [url, *chain]:
            for _, value in parse_qsl(urlsplit(s).query.replace(";", "&")):
                if value:
                    text = text.replace(value, "[已隐藏]")
                    title = title.replace(value, "[已隐藏]")
    if start >= len(text):
        raise Notice("指定位置超出了可读取正文。")
    encoded = text[start:].encode("utf-8")
    excerpt = encoded[:4800].decode("utf-8", "ignore")
    end = start + len(excerpt)
    return dict(kind="body", sources=[dict(url=safe_link(source), title=_clean(redact_links(title), 160),
                excerpt=excerpt, method="本机", start=start)], truncated=truncated or len(encoded)>4800,
                next_start=end if end < len(text) else None, untrusted=True)


def _value(name, args):
    field = "query" if name == "web_search" else "url"
    value = args.get(field)
    if not isinstance(value, str) or not value.strip():
        raise Notice("请填写搜索词或公开 URL。")
    value = value.strip()
    if name == "web_search" and len(value.encode("utf-8")) > 2048:
        raise Notice("搜索词最多 2048 字节。")
    if name == "web_search" and redact_links(value) != value:
        raise Notice("搜索词含有敏感链接，请去掉凭据后再搜索。")
    if name == "web_read":
        public_http.split_public_url(value)
    return value


_LOCAL_MATERIAL = re.compile(
    r"[`{}\\]|(?:^|\s)(?:[A-Za-z]:[/\\]|/(?:home|Users|var|etc|tmp|mnt|opt)/)|"
    r"(?:^|\n)\s*(?:(?:async )?def |class |(?:const|let|fn|function)\s+\w+|"
    r"(?:from \S+ import|import \w|#include\s*[<\"]|print\s*\(|console\.log\s*\()|"
    r"[a-z_]\w*\s*=(?!=)|at \S+\(|Traceback |File [\"'])|"
    r"\b(?:Bearer\s+\S|(?:password|api[_-]?key|secret|token)\s*[:=])", re.I)


def _local_context(c, scope, question, events):
    # Earlier turns can survive a workspace transfer and rolling summarization.
    # Inspect their origins and attachment/tool metadata, not just the current root.
    if scope.root or _LOCAL_MATERIAL.search(question) or any(e.get("tool") not in NAMES for e in events):
        return True
    if c.execute("select 1 from prefs limit 1").fetchone():
        return True
    if c.execute("""select 1 from turns t where t.topic=? and
            (t.source_root is not null or exists(select 1 from attachments a where a.turn=t.id)
             or exists(select 1 from json_each(t.events) e where json_extract(e.value,'$.tool')
                       not in ('web_search','web_read'))) limit 1""", (scope.tid,)).fetchone():
        return True
    return any(_LOCAL_MATERIAL.search(row[0]) for row in c.execute("select question from turns where topic=?", (scope.tid,)))


def _needs_approval(name, value, question, events, local_context=True):
    if external_risk(unquote(value)) or (name == "web_read" and carries_credentials(value)):
        return True
    if name == "web_read":
        if any(value == match or value == match.rstrip("，。；）」”") for match in
               re.findall(r"""https?://[^\s<>"'`]+""", question)):
            return False
        for event in events:
            if event.get("tool") in NAMES and event.get("status") == "done":
                if any(s["url"] == value for s in event.get("web", {}).get("sources", [])):
                    return False
        return True
    if (_LOCAL_MATERIAL.search(value) or
            re.search(r"""[\\/\r\n\t{}`=;@]|\b(?:Bearer|Traceback|password|token|secret)\b""", value, re.I)):
        return True
    if not local_context and len(value) <= 240 and re.fullmatch(r"[\w .+#:,?()'’\-\u3000-\u303f]+", value):
        return False
    # A prompt may contain pasted private source beside a request to look up a
    # public phrase. Grant only the phrase explicitly designated for lookup.
    if len(value) <= 160 and (question.strip() == value or re.search(
            r"(?:搜索|查询|搜一下|检索|search(?: for)?|look up)\s*[：:「“\"']?\s*" +
            re.escape(value) + r"(?=$|[\s，。；;」”\"'])", question, re.I)):
        return False
    # Names the user identifies in a public-documentation request are usable
    # alongside standard search terms even when the topic also has local data.
    public_request = (not _LOCAL_MATERIAL.search(question)
                      and re.search(r"官方|公开|文档|documentation|\bofficial\b|\bdocs\b", question, re.I))
    def public_term(word):
        if public_request and len(word) <= 48 and re.fullmatch(r"[a-z][a-z\d_.+-]*", word, re.I):
            if re.search(r"(?<![a-z\d_])" + re.escape(word) + r"(?![a-z\d_])", question, re.I):
                return True
        return re.fullmatch(
        r"python|cpython|unittest|pytest|pip|node(?:\.js)?|npm|javascript|typescript|sqlite|"
        r"windows|powershell|docker|http|mcp|documentation|official|docs|"
        r"官方|文档|教程|安装|使用|v?\d{1,3}(?:\.\d{1,3}){0,3}|[EP]\d{3,5}", word, re.I)
    return not all(public_term(word) for word in value.split())


def _enabled_config():
    with db() as c:
        cfg = _config(c)
    if not cfg["enabled"]:
        raise Notice("请先在网页工具设置中启用公开网页访问。")
    return cfg


def execute(scope, name, args, event, save, question, events):
    cfg = _enabled_config()
    value = _value(name, args)
    with db() as c:
        local_context = name == "web_search" and _local_context(c, scope, question, events)
    if _needs_approval(name, value, question, events, local_context):
        dest = PROVIDERS[cfg["provider"]] if name == "web_search" else "目标网页"
        operations.approval(scope, event, save, "public_query", command=redact_links(value),
                            purpose="将以下内容发送至" + dest + "。本次批准仅适用于这条请求。")
    with db() as c:
        scope.check(c)
        if cfg != _config(c):
            raise Notice("网页工具配置已变更，请重新请求。")
    result = _search(cfg, value) if name == "web_search" else _read(value, args.get("start", 0))
    event["web"] = result
    return result


def dispatch(name, args):
    if name == "web_config":
        with db() as c:
            return _config(c)
    if name == "web_save":
        return _save(args)
    cfg = _enabled_config()
    if name == "web_test_search":
        return _search(cfg, _value("web_search", args))
    if name == "web_test_read":
        return _read(_value("web_read", args))
    raise Notice("未知网页工具。")

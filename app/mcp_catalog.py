"""nanobot MCP presets and field materialization adapted to Personalbot's vault.

Catalog, field projection and target mapping are from nanobot (MIT), commit
149d2b8514f52066b38706ba83f2be16f90c1830. See vendor/nanobot-LICENSE.txt.
"""
import json
import re
import secrets
import shlex
import urllib.parse
from pathlib import Path

import provider
import mcp_dependencies
import mcp_proxy
from project import Notice
from storage import db


VENDOR = Path(__file__).parent / "vendor"
PRESETS = {row["name"]: row for row in json.loads((VENDOR / "nanobot-mcp-presets.json").read_text("utf-8"))}
ZH = json.loads((VENDOR / "nanobot-mcp-zh.json").read_text("utf-8"))

# Keep upstream definitions intact: saved connections still resolve their
# credential fields, package, and tool filters from the preset they were given.
PRESETS["brave-search-http"] = {
    "name": "brave-search-http", "display_name": "Brave Search", "category": "web",
    "description": "连接自托管的 Brave 搜索服务", "transport": "streamableHttp",
    "docs_url": "https://github.com/brave/brave-search-mcp-server#available-scripts",
    "brand_domain": "brave.com", "brand_color": "#FB542B", "install_supported": True,
    "server": {"type": "streamableHttp", "url": "http://127.0.0.1:8080/mcp", "auth": "none", "tool_timeout": 45},
    "fields": [{"name": "service_url", "label": "服务地址（可选）", "target": ["url", "url"],
                "secret": False, "required": False, "placeholder": "http://127.0.0.1:8080/mcp"}],
    "requires": "已启动 Brave Search MCP 的 HTTP 模式，并在服务端配置 Brave API 密钥",
}

# Reviewed for the transport, authentication and dependencies Personalbot can
# provide. The original visible summary must fit 48 characters; the explicitly
# requested remote GitHub integration has a shorter Chinese summary here.
# The shipped client failed OAuth discovery for monday (TLS) and WordPress.com
# (HTTP 403) in release checks; both retain their original saved definitions.
CATALOG = {
    "github-remote": ("开发者工具", "管理 GitHub 仓库、议题和拉取请求"),
    "exa": ("开发者工具", "搜索网页并提取正文"),
    "brave-search-http": ("开发者工具", "搜索网页和新闻，需自托管 HTTP 服务并在服务端配置密钥"),
    "microsoft-learn": ("开发者工具", "搜索和读取微软技术文档"),
    "browserbase": ("开发者工具", "自动操作云端浏览器"),
    "playwright": ("开发者工具", "使用隔离环境内的浏览器操作离线页面"),
    "firecrawl": ("开发者工具", "搜索、抓取网站并提取网页内容"),
    "parallel-search": ("开发者工具", "搜索网页并读取相关页面"),
    "tavily": ("开发者工具", "搜索并提取网页内容"),
    "linear": ("项目协作", "跟踪项目、任务和评论"),
    "todoist": ("项目协作", "管理待办事项、项目和提醒"),
    "ticktick": ("项目协作", "管理任务、项目和日历"),
    "airtable": ("项目协作", "查找和更新数据表中的记录"),
    "figma": ("设计与创作", "从启用 MCP 的 Figma 桌面端读取设计"),
    "xmind": ("设计与创作", "创建和编辑云端思维导图"),
    "higgsfield": ("设计与创作", "生成图像、视频和音频"),
    "notion": ("知识管理", "读取和更新工作区"),
    "readwise": ("知识管理", "检索阅读文档和标注"),
    "wpvibe": ("网站与发布", "读取和管理已连接的 WordPress 站点"),
    "hostinger-mail": ("邮件与通讯", "管理邮件、邮箱和联系人"),
}


def catalog():
    from extensions import load
    with db() as c:
        saved = {item.get("preset") for item in load(c)["items"].values()}
    saved_only = [name for name in PRESETS if name in saved and name not in CATALOG]
    rows = []
    for name in [*CATALOG, *saved_only]:
        p = PRESETS[name]
        category, description = CATALOG.get(name, ("已保存的预设", ZH.get(name, p["description"])))
        server = p["server"]
        fields = [dict(name=f["name"], label=f["label"], required=f.get("required", True),
                       secret=f.get("secret", True), placeholder=f.get("placeholder", ""))
                  for f in p.get("fields", [])]
        rows.append(dict(name=name, display_name=p["display_name"], category=category,
                         description=description, docs_url=p["docs_url"],
                         transport=p["transport"], auth=server.get("auth", "credentials" if fields else "none"),
                         required_fields=fields, requires=p.get("requires", ""), note=p.get("note", ""),
                         dependency_package=mcp_dependencies.package(p),
                         install_supported=p["install_supported"], brand_domain=p["brand_domain"],
                         brand_color=p["brand_color"], source="preset",
                         connection_summary=server.get("url") or shlex.join([server.get("command", ""), *server.get("args", [])])))
    return {"presets": rows, **mcp_proxy.state()}


def _url_with_param(url: str, key: str, value: str) -> str:
    parsed = urllib.parse.urlsplit(url)
    query = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    query = [(k, v) for k, v in query if k != key]
    query.append((key, value))
    return urllib.parse.urlunsplit(
        (
            parsed.scheme,
            parsed.netloc,
            parsed.path,
            urllib.parse.urlencode(query),
            parsed.fragment,
        )
    )


def _with_arg_value(args: list[str], flag: str, value: str) -> list[str]:
    out: list[str] = []
    skip_next = False
    prefix = f"{flag}="
    for item in args:
        if skip_next:
            skip_next = False
            continue
        if item == flag:
            skip_next = True
            continue
        if item.startswith(prefix):
            continue
        out.append(item)
    out.extend([flag, value])
    return out


def map_field(cfg, target, value, prefix=""):
    kind, name = target
    if kind == "env":
        cfg.setdefault("env", {})[name] = value
    elif kind == "header":
        cfg.setdefault("headers", {})[name] = prefix + value
    elif kind == "url":
        cfg["url"] = value
    elif kind == "url_param":
        cfg["url"] = _url_with_param(cfg["url"], name, value)
    elif kind == "arg":
        cfg["args"] = _with_arg_value(cfg["args"], name, value)


def field_value(value, kind):
    if not isinstance(value, str) or not value or len(value.encode("utf-8")) > 2400 or re.search(r"[\x00-\x1f\x7f]", value):
        raise Notice("配置值为空、包含控制字符或过长。")
    if kind == "header" and not value.isascii():
        raise Notice("HTTP 请求头需要使用 ASCII 字符。")
    return value


def require_fields(fields, existing, values):
    if not isinstance(values, dict) or values.keys() - {f["name"] for f in fields}:
        raise Notice("服务字段不匹配，请重新打开配置。")
    fresh = {}
    for field in fields:
        name = field["name"]
        value = values.get(name)
        if value is not None and value != "":
            fresh[name] = field_value(value, field["target"][0])
        elif field.get("required", True) and name not in existing:
            raise Notice("请填写 " + field["label"] + "。")
    return fresh


def refs(item):
    return item.get("mcp_field_refs", {})


def field_refs(item_id, fields, created):
    result = {}
    for name, value in fields.items():
        ref = "Personalbot/mcp/" + item_id + "/" + secrets.token_hex(10)
        provider.put_key(ref, value)
        created.append(ref)
        result[name] = ref
    return result


def delete_refs(targets):
    from extensions import forget_key
    for ref in targets:
        forget_key(ref)


def safe_config(name, server, fields, values):
    from extensions import validate
    cfg = {k: server[k] for k in ("type", "command", "args", "url") if k in server}
    for field in fields:
        if field["target"][0] == "url" and field["name"] in values:
            cfg["url"] = values[field["name"]]
    return validate(name, cfg)


def connect(a):
    from extensions import load, item_by_id, register, persist
    p = PRESETS.get(a.get("preset"))
    if not p or not p["install_supported"] or (p["name"] not in CATALOG and not a.get("id")):
        raise Notice("未找到可连接的 MCP 预设。")
    fields, created, obsolete = p.get("fields", []), [], []
    try:
        with db() as c:
            c.execute("begin immediate")
            data = load(c)
            item = item_by_id(data, a["id"]) if a.get("id") else None
            if item and item.get("preset") != p["name"]:
                raise Notice("连接与服务不匹配。")
            previous = refs(item or {})
            values = a.get("values", {})
            changed_endpoint = item and isinstance(values, dict) and any(
                f["target"][0] == "url" and values.get(f["name"]) and values[f["name"]] != item.get("url")
                for f in fields)
            existing = {} if changed_endpoint else previous
            fresh = require_fields(fields, existing, a.get("values", {}))
            server = p["server"]
            # A user-specific endpoint is kept as the visible connection destination.
            if item and item.get("url"):
                server = dict(server, url=item["url"])
            cfg = safe_config(p["name"], server, fields, fresh)
            selected = a.get("use_proxy", item.get("use_proxy") if item else False)
            if selected is not None or "use_proxy" in a:
                cfg["use_proxy"] = mcp_proxy.selection(selected, cfg["type"], cfg.get("url"))
            if not item:
                item = data["items"][register(data, cfg)]
            if not item.get("preset") or fresh or item.get("use_proxy") != cfg.get("use_proxy"):
                changed = field_refs(item["id"], fresh, created)
                retained = existing | changed
                obsolete = [ref for k, ref in previous.items() if retained.get(k) != ref]
                if item.get("auth") == "oauth" and cfg.get("url") != item.get("url"):
                    import mcp_auth
                    mcp_auth.forget(item)
                item.update(cfg, preset=p["name"], auth=server.get("auth", "credentials" if fields else "none"),
                            auth_generation=secrets.token_hex(10), mcp_field_refs=retained,
                            checked=False, tools={}, revision=item["revision"] + 1)
                item.pop("error", None)
                data["global_mcp"].pop(item["id"], None)
                persist(c, data)
    except Exception:
        delete_refs(created)
        raise
    delete_refs(obsolete)
    return item["id"]


def runtime(item):
    cfg = dict(item)
    cfg["args"] = list(item.get("args", []))
    preset = PRESETS.get(item.get("preset"), {})
    server = preset.get("server", {})
    cfg.update(env=dict(server.get("env", {})), headers=dict(server.get("headers", {})),
               tool_timeout=item.get("tool_timeout", server.get("tool_timeout", 30)))
    if server.get("enabled_tools"):
        cfg["tool_filter"] = server["enabled_tools"]
    fields = {f["name"]: f for f in preset.get("fields", [])}
    hidden = []
    for key, ref in refs(item).items():
        value = provider.key(ref)
        if not value:
            raise Notice("Windows 凭据管理器缺少该服务的配置值，请重新配置连接。")
        if key in fields:
            field = fields[key]
            target, prefix = field["target"], field.get("value_prefix", "")
        else:
            kind, _, name = key.partition(":")
            target, prefix = (kind, name), ""
        if target[0] != "url":
            map_field(cfg, target, value, prefix)
        if fields.get(key, {}).get("secret", True):
            hidden.append(value)
    cfg["_redactions"] = hidden
    mcp_dependencies.apply_runtime(preset, cfg)
    return cfg


def custom(name, src):
    from extensions import validate
    if not isinstance(src, dict):
        raise Notice("服务配置应为对象。")
    config = dict(src)
    if "useProxy" in config and "use_proxy" in config and config["useProxy"] != config["use_proxy"]:
        raise Notice("共享代理开关重复且不一致。")
    selected = config.pop("useProxy", config.pop("use_proxy", False))
    auth = config.pop("auth", "none")
    timeout = config.pop("toolTimeout", config.pop("tool_timeout", 30))
    headers, env = config.pop("headers", {}), config.pop("env", {})
    cfg = validate(name, config)
    cfg["use_proxy"] = mcp_proxy.selection(selected, cfg["type"], cfg.get("url"))
    if auth not in ("none", "headers", "oauth") or (cfg["type"] == "stdio" and auth != "none"):
        raise Notice("此传输方式不支持所选认证方式。")
    if type(timeout) is not int or not 1 <= timeout <= 600:
        raise Notice("工具超时须为 1 至 600 秒。")
    if (cfg["type"] == "stdio" and headers) or (cfg["type"] != "stdio" and env) or (auth == "oauth" and headers):
        raise Notice("此连接不能同时使用所填环境变量、请求头或认证方式。")
    values = {}
    reserved = {"host", "connection", "content-type", "content-length", "accept", "expect", "upgrade",
                "transfer-encoding", "te", "trailer", "mcp-session-id", "mcp-protocol-version"}
    for kind, entries in (("header", headers), ("env", env)):
        if not isinstance(entries, dict) or len(entries) > 32:
            raise Notice("请求头或环境变量格式无效。")
        for key, value in entries.items():
            valid = re.fullmatch(r"[A-Za-z][A-Za-z0-9-]{0,100}" if kind == "header" else r"[A-Za-z_][A-Za-z0-9_]{0,100}", key)
            if not valid or kind == "header" and (key.lower() in reserved or key.lower().startswith("proxy-")):
                raise Notice("变量或请求头名称无效，或属于保留的协议字段。")
            values[kind + ":" + key] = field_value(value, kind)
    return dict(cfg, auth="headers" if headers else auth, tool_timeout=timeout), values


def custom_servers(servers, save):
    from extensions import register, load, persist
    if not isinstance(servers, dict) or not 1 <= len(servers) <= 32:
        raise Notice("请提供 1 至 32 个 MCP 服务。")
    parsed = [custom(name, src) for name, src in servers.items()]
    if not save:
        return [dict(cfg, field_names=list(values)) for cfg, values in parsed]
    created = []
    try:
        with db() as c:
            c.execute("begin immediate")
            data = load(c)
            ids = []
            for cfg, values in parsed:
                item_id = register(data, cfg)
                item = data["items"][item_id]
                item["mcp_field_refs"] = field_refs(item_id, values, created)
                item["auth_generation"] = secrets.token_hex(10)
                ids.append(item_id)
            persist(c, data)
            return ids
    except Exception:
        delete_refs(created)
        raise


def update_custom(a):
    from extensions import item_by_id, load, persist
    created, obsolete = [], []
    try:
        with db() as c:
            c.execute("begin immediate")
            data = load(c)
            item = item_by_id(data, a.get("id"))
            if item["type"] == "cli" or item.get("preset"):
                raise Notice("请选择自定义 MCP 服务。")
            if a.get("revision", item["revision"]) != item["revision"]:
                raise Notice("连接配置已变化，请重新打开。")
            cfg, values = custom(item["name"], a.get("config"))
            if not any(k in a["config"] for k in ("useProxy", "use_proxy")):
                if "use_proxy" in item:
                    cfg["use_proxy"] = item["use_proxy"]
                    mcp_proxy.selection(cfg["use_proxy"], cfg["type"], cfg.get("url"))
                else:
                    cfg.pop("use_proxy")
            same_proxy = cfg.get("use_proxy") == item.get("use_proxy")
            existing = refs(item)
            same_destination = all(item.get(k) == cfg.get(k) for k in ("type", "url", "command", "args"))
            same_auth = item.get("auth", "none") == cfg["auth"]
            allowed = existing if same_destination and same_auth else {}
            keep = a.get("keep_fields", list(allowed))
            if not isinstance(keep, list) or any(not isinstance(k, str) or k not in allowed for k in keep):
                raise Notice("连接目标或认证方式已更改，请重新填写新目标的凭据。")
            if (same_destination and same_auth and same_proxy and not values and set(keep) == set(existing)
                    and cfg["tool_timeout"] == item.get("tool_timeout", 30)):
                return item["id"]
            saved = {k: allowed[k] for k in keep if k not in values}
            saved.update(field_refs(item["id"], values, created))
            obsolete = [old for k, old in existing.items() if saved.get(k) != old]
            if not same_destination or not same_auth:
                if item.get("auth") == "oauth":
                    import mcp_auth
                    mcp_auth.forget(item)
                if item["credential"]:
                    obsolete.append(item["credential"])
                    item["credential"] = None
                item["auth_generation"] = secrets.token_hex(10)
            elif not same_proxy:
                item["auth_generation"] = secrets.token_hex(10)
            for key in ("url", "command", "args", "error"):
                item.pop(key, None)
            item.update(cfg, mcp_field_refs=saved, tools={}, checked=False, revision=item["revision"]+1)
            data["global_mcp"].pop(item["id"], None)
            persist(c, data)
    except Exception:
        delete_refs(created)
        raise
    delete_refs(obsolete)
    return item["id"]

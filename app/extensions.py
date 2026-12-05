"""Global MCP connections and grants, plus legacy workspace CLI capabilities."""
from hashlib import sha256
import json
import re
import secrets
import shlex
import tempfile
import urllib.parse
from pathlib import Path

import mcp_client
import mcp_catalog
import cli_apps
from plugin_mentions import named
import operations
import provider
import terminal
from file_policy import external_risk, command_risks
from project import Notice
from storage import db, topic

KEY = "extensions_v3"
CLI_INPUT = {"type": "object", "properties": {"args": {"type": "array", "items": {"type": "string"}},
             "purpose": {"type": "string"}, "network": {"type": "boolean"}}, "required": ["args", "purpose"],
             "additionalProperties": False}


def load(c):
    row = c.execute("select value from settings where name=?", (KEY,)).fetchone()
    data = json.loads(row[0]) if row else {"items": {}, "workspaces": {}}
    if "global_mcp" not in data:
        # Preserve configured connections. Where legacy policies disagree,
        # keep the least permissive mode among workspaces that enabled it.
        data["global_mcp"] = {}
        for item_id, item in data["items"].items():
            if item["type"] == "cli":
                continue
            earlier = [grants.pop(item_id) for grants in data["workspaces"].values() if item_id in grants]
            if earlier:
                policies = {}
                for name in item["tools"]:
                    modes = [grant.get("policies", {}).get(name, "off") for grant in earlier]
                    if all(mode in ("auto", "ask") for mode in modes):
                        policies[name] = "ask" if "ask" in modes else "auto"
                data["global_mcp"][item_id] = dict(grant_id=earlier[0].get("grant_id"), policies=policies)
    return data


def persist(c, data):
    c.execute("insert or replace into settings(name,value) values(?,?)", (KEY, json.dumps(data)))


def label(name):
    if not isinstance(name, str) or not re.fullmatch(r"[\w.-]{1,64}", name):
        raise Notice("名称限 1 至 64 个字母、汉字、数字、点、下划线或短横线。")
    return name


def argv(args):
    if (not isinstance(args, list) or len(args) > 128 or any(not isinstance(v, str) or
            len(v) > 2048 or "\x00" in v for v in args) or sum(map(len, args)) > 8192):
        raise Notice("命令参数无效或过长。")
    return args


def program(name):
    if not isinstance(name, str) or not re.fullmatch(r"(?:[A-Za-z]:[/\\])?(?:[\w.+-]+[/\\])*[\w.+-]+", name) or ".." in re.split(r"[/\\]", name):
        raise Notice("请填写隔离环境内的程序名或绝对路径。")
    return name


def validate(name, src, cli=False):
    label(name)
    if not isinstance(src, dict):
        raise Notice("服务配置应为对象。")
    kind = "cli" if cli else src.get("type", src.get("transport", "http" if src.get("url") else "stdio"))
    if kind in ("streamable-http", "streamable_http", "streamableHttp"):
        kind = "http"
    allowed = {"type", "transport"}
    cfg = {"name": name, "type": kind}
    if kind in ("sse", "http"):
        allowed.add("url")
        url = src.get("url")
        if not isinstance(url, str) or len(url) > 2000 or re.search(r"[\s\\\x00-\x1f]", url):
            raise Notice("MCP 地址无效。")
        u = urllib.parse.urlsplit(url)
        if (not u.hostname or u.username is not None or u.password is not None or u.query or u.fragment
                or not (u.scheme == "https" or u.scheme == "http" and u.hostname in ("127.0.0.1", "::1", "localhost"))):
            raise Notice("远程 MCP 需使用 HTTPS。本机也可用 HTTP；凭据请填在密钥栏。")
        from webtools import carries_credentials
        if carries_credentials(url):
            raise Notice("地址含凭据，请改用单独的 Bearer 凭据栏。")
        cfg["url"] = url
    elif kind == "stdio" or cli:
        allowed.update(("command", "args"))
        cfg.update(command=program(src.get("command")), args=argv(src.get("args", [])))
    else:
        raise Notice("不支持该 MCP 传输方式。")
    if src.keys() - allowed:
        raise Notice("配置含不支持的字段。请通过密钥栏设置认证。")
    return cfg


def preview_servers(servers):
    if not isinstance(servers, dict) or not 1 <= len(servers) <= 32:
        raise Notice("请提供 1 至 32 个 MCP 服务。")
    return [validate(name, src) for name, src in servers.items()]


def register(data, cfg):
    if any(v["name"].casefold() == cfg["name"].casefold() and
           (not cfg.get("catalogScope") or not v.get("catalogScope") or cfg["catalogScope"] == v["catalogScope"])
           for v in data["items"].values()):
        raise Notice("此名称已登记，请换一个名称。")
    if len(data["items"]) >= 128:
        raise Notice("扩展管理器最多可登记 128 项。")
    item_id = secrets.token_hex(8)
    data["items"][item_id] = dict(cfg, id=item_id, tools={}, checked=False, credential=None, revision=0)
    return item_id


def install_servers(c, servers, *, assets=None):
    configs = preview_servers(servers)
    data = load(c)
    ids = [register(data, cfg) for cfg in configs]
    local_ids = [item_id for item_id in ids if data["items"][item_id]["type"] == "stdio"]
    if assets and local_ids:
        from skills import validated_files
        copies = validated_files(assets.items())
        bundle = secrets.token_hex(16)
        c.execute("""create table if not exists mcp_bundle_files (
                  bundle text not null, path text not null, data blob not null, primary key(bundle,path))""")
        c.executemany("insert into mcp_bundle_files values(?,?,?)",
                      ((bundle, path, payload) for path, payload in copies.items()))
        for item_id in local_ids:
            data["items"][item_id]["bundle"] = bundle
    persist(c, data)
    return ids


def workspace(c, a):
    t = topic(c, a.get("topic"))
    if t["epoch"] != a.get("epoch") or t["archived"] or not t["root"]:
        raise Notice("当前工作区已变化或不可用，请重新打开扩展设置。")
    return t["root"]


def custom_cli(item):
    return item["type"] == "cli" and not item.get("catalogName")


def cli_receipt(item, key):
    check = item.get("cli_checks", {}).get(key, {})
    return check.get("verified")


def public(data, root):
    grants = {**data["workspaces"].get(root, {}), **data["global_mcp"]}
    managed_key = cli_apps.context_key(root) if any(v["type"] == "cli" for v in data["items"].values()) else None
    return [dict({k: v for k, v in item.items() if k not in ("credential", "mcp_field_refs", "auth_generation", "cli_checks")},
                 hasKey=bool(item["credential"] or mcp_catalog.refs(item)), hasBearer=bool(item["credential"]),
                 field_names=list(mcp_catalog.refs(item)),
                 checked=bool(cli_receipt(item, managed_key)) if custom_cli(item) else item["checked"],
                 enabled=item["id"] in grants and (not custom_cli(item) or bool(cli_receipt(item, managed_key))),
                 policies=grants.get(item["id"], {}).get("policies", {})) for item in data["items"].values()
            if not item.get("catalogName") or item["catalogScope"] == managed_key]


def item_by_id(data, item_id):
    item = data["items"].get(item_id)
    if not item:
        raise Notice("扩展不存在，请刷新列表。")
    return item


def secret_for(item):
    if item.get("auth") == "oauth":
        import mcp_auth
        return mcp_auth.token(item)
    return provider.key(item["credential"]) if item["credential"] else ""


def open_session(item, scope):
    assets = None
    if item.get("bundle"):
        with db() as c:
            scope.check(c)
            rows = c.execute("select path,data from mcp_bundle_files where bundle=?", (item["bundle"],))
            assets = {path: payload for path, payload in rows}
        if not assets:
            raise Notice("此服务的已安装插件文件不完整。")
    return mcp_client.session(mcp_catalog.runtime(item), secret_for(item), scope=scope, assets=assets)


def test_custom_cli(item, scope):
    with terminal.context(scope.root, scope.tid) as job, tempfile.TemporaryDirectory(prefix="personalbot-cli-test-") as tmp:
        job.scope = scope
        key = cli_apps.context_key(scope.root, job.image_id, scope.identity)
        pending = {"pending": secrets.token_hex(12)}
        with db() as c:
            c.execute("begin immediate")
            scope.check(c)
            data = load(c)
            current = item_by_id(data, item["id"])
            # Supersede earlier probes for this exact image, even when this one fails or is interrupted.
            current.setdefault("cli_checks", {})[key] = pending
            persist(c, data)
        terminal.require_available()
        result = terminal.run(Path(tmp), "Get-Command -CommandType Application -Name " + terminal.ps_arg(item["command"]), network=False)
        if result["exit_code"] != 0:
            raise Notice("当前工作区的隔离环境未找到已登记的程序。")
        with db() as c:
            c.execute("begin immediate")
            scope.check(c)
            data = load(c)
            current = item_by_id(data, item["id"])
            if cli_apps.context_key(scope.root) != key or current["cli_checks"].get(key) != pending:
                raise Notice("工作区工具链或检测状态已变化，请重新检测。")
            current["cli_checks"][key] = {"verified": pending["pending"]}
            persist(c, data)
    return {"count": 0}


def test_connection(a):
    with db() as c:
        item = item_by_id(load(c), a.get("id"))
        scope = operations.Scope(topic(c, a["topic"])) if item["type"] in ("stdio", "cli") else None
        if scope:
            workspace(c, a)
    if item.get("catalogName"):
        if not cli_apps.matches(item, scope.root):
            raise Notice("当前工作区工具链中未安装此应用。")
        checked = cli_apps.plan(dict(a, action="test", name=item["catalogName"]))
        cli_apps.apply(dict(a, token=checked["token"]))
        return {"count": 0}
    if item["type"] == "cli":
        return test_custom_cli(item, scope)
    else:
        try:
            with open_session(item, scope) as client:
                found = client.list_tools()
        except Notice as exc:
            with db() as c:
                c.execute("begin immediate")
                data = load(c)
                current = data["items"].get(item["id"])
                if current and current["revision"] == item["revision"]:
                    current.update(checked=False, error=str(exc), revision=current["revision"]+1)
                    persist(c, data)
            raise
    with db() as c:
        c.execute("begin immediate")
        if scope:
            scope.check(c)
        data = load(c)
        current = item_by_id(data, item["id"])
        if current["revision"] != item["revision"]:
            raise Notice("连接在测试期间已变化，请重新测试。")
        permissions = data["global_mcp"].get(item["id"], {}).get("policies", {})
        for name in list(permissions):
            if name not in found or found[name] != item["tools"].get(name):
                del permissions[name]
        current.pop("error", None)
        current.update(checked=True, tools=found, revision=item["revision"]+1)
        persist(c, data)
    return {"count": len(found)}


def dispatch(name, a):
    if name in ("ext_mcp_dependency_plan", "ext_mcp_dependency_apply"):
        import mcp_dependencies
        return mcp_dependencies.plan(a) if name.endswith("_plan") else mcp_dependencies.apply(a)
    if name == "ext_mcp_proxy_save":
        import mcp_proxy
        return mcp_proxy.save(a)
    if name == "ext_mcp_catalog":
        return mcp_catalog.catalog()
    if name == "ext_mcp_connect":
        return mcp_catalog.connect(a)
    if name == "ext_mcp_update":
        return mcp_catalog.update_custom(a)
    if name.startswith("ext_mcp_oauth_"):
        import mcp_auth
        if name == "ext_mcp_oauth_start":
            with db() as c:
                c.execute("begin immediate")
                data = load(c)
                item = item_by_id(data, a.get("id"))
                if item.get("auth") != "oauth":
                    raise Notice("此服务未配置浏览器登录。")
                # A fresh browser sign-in can select an entirely different
                # account. An earlier approval must not follow that account.
                mcp_auth.forget(item)
                item.update(auth_generation=secrets.token_hex(10), checked=False, tools={}, revision=item["revision"]+1)
                item.pop("error", None)
                data["global_mcp"].pop(item["id"], None)
                persist(c, data)
            return mcp_auth.start(item)
        if name == "ext_mcp_oauth_status":
            return mcp_auth.status(a.get("flow_id"))
        if name == "ext_mcp_oauth_cancel":
            return mcp_auth.cancel(a.get("flow_id"))
    if name.startswith("ext_cli_"):
        return cli_apps.dispatch(name, a)
    if name == "ext_test":
        return test_connection(a)
    if name in ("ext_preview", "ext_import"):
        return mcp_catalog.custom_servers(a.get("servers"), save=name == "ext_import")
    if name == "ext_add" and a.get("kind") != "cli":
        return mcp_catalog.custom_servers({label(a.get("name")): a.get("config")}, save=True)[0]
    with db() as c:
        c.execute("begin immediate")
        data = load(c)
        if name == "ext_state":
            t = topic(c, a["topic"])
            return {"items": public(data, t["root"]), "root": t["root"], "epoch": t["epoch"]}
        if name == "ext_add":
            cfg = validate(a.get("name"), a.get("config"), a.get("kind") == "cli")
            result = register(data, cfg)
        else:
            item = item_by_id(data, a.get("id"))
            item_id = item["id"]
            result = True
            if item.get("catalogName"):
                if name == "ext_remove":
                    raise Notice("请从 CLI 应用目录卸载此应用。")
                if not cli_apps.matches(item, workspace(c, a)):
                    raise Notice("当前工作区工具链中未安装此应用。")
            if name == "ext_key":
                if item.get("preset") or item.get("auth") in ("oauth", "headers"):
                    raise Notice("请在此服务的连接设置中更新认证信息。")
                secret = a.get("secret")
                if (item["type"] not in ("http", "sse") or not isinstance(secret, str)
                        or len(secret) > 1500 or (bool(secret) and not secret.isascii()) or re.search(r"[\s\x00-\x1f\x7f]", secret)):
                    raise Notice("请输入有效的 Bearer 凭据。")
                target = "Personalbot/mcp/" + item_id
                if secret:
                    provider.put_key(target, secret)
                else:
                    forget_key(target)
                item.update(credential=target if secret else None, tools={}, checked=False,
                            revision=item["revision"]+1)
                for grants in (data["global_mcp"], *data["workspaces"].values()):
                    grants.pop(item_id, None)
            elif name == "ext_remove":
                if item.get("auth") == "oauth":
                    import mcp_auth
                    mcp_auth.forget(item)
                mcp_catalog.delete_refs(mcp_catalog.refs(item).values())
                if item["credential"]:
                    forget_key(item["credential"])
                del data["items"][item_id]
                bundle = item.get("bundle")
                if bundle and all(v.get("bundle") != bundle for v in data["items"].values()):
                    c.execute("delete from mcp_bundle_files where bundle=?", (bundle,))
                for grants in (data["global_mcp"], *data["workspaces"].values()):
                    grants.pop(item_id, None)
            elif name in ("ext_enable", "ext_policy", "ext_policies"):
                if item["type"] == "cli":
                    root = workspace(c, a)
                    grants = data["workspaces"].setdefault(root, {})
                else:
                    current = topic(c, a["topic"])
                    if current["archived"] or current["epoch"] != a.get("epoch"):
                        raise Notice("话题已变化，请重新打开插件设置。")
                    grants = data["global_mcp"]
                if name == "ext_enable":
                    if type(a.get("enabled")) is not bool:
                        raise Notice("启用设置无效。")
                    if a["enabled"]:
                        checked = cli_receipt(item, cli_apps.context_key(root)) if custom_cli(item) else item["checked"]
                        if not checked:
                            raise Notice("请先测试连接或检测 CLI。")
                        grants.setdefault(item_id, {"policies": {}, "grant_id": secrets.token_hex(10)})
                    else:
                        grants.pop(item_id, None)
                elif name == "ext_policies":
                    modes = a.get("policies")
                    if (not item["checked"] or item_id not in grants or not isinstance(modes, dict)
                            or a.get("revision", item["revision"]) != item["revision"]
                            or any(n not in item["tools"] or m not in ("off", "ask", "auto") for n, m in modes.items())):
                        raise Notice("工具或授权已变化，请重新打开此服务的工具设置。")
                    grants[item_id].update(policies={n:m for n,m in modes.items() if m != "off"},
                                           grant_id=secrets.token_hex(10))
                else:
                    tool, mode = a.get("tool"), a.get("mode")
                    if item_id not in grants or tool not in item["tools"] or mode not in ("off", "ask", "auto"):
                        raise Notice("请先启用已测试的连接，并选择有效的工具及权限。")
                    if mode == "off":
                        grants[item_id]["policies"].pop(tool, None)
                    else:
                        grants[item_id]["policies"][tool] = mode
                    grants[item_id]["grant_id"] = secrets.token_hex(10)
            else:
                raise Notice("未知扩展操作。")
        persist(c, data)
        return result


def forget_key(target):
    import ctypes
    from ctypes import wintypes
    if not provider.vault.CredDeleteW(wintypes.LPCWSTR(target), 1, 0) and ctypes.get_last_error() != 1168:
        raise Notice("Windows 凭据管理器未能移除密钥。")


def capability(item, tool):
    # Include the discovered definition so a changed tool cannot inherit a pending call.
    digest = sha256(json.dumps(tool, sort_keys=True).encode()).hexdigest()[:12]
    return "mcp_" + item["id"] + "_" + re.sub(r"[^a-zA-Z0-9_-]", "_", tool["name"])[:28] + "_" + digest


def bindings(c, scope):
    scope.check(c)
    data = load(c)
    result = {}
    grants = {**data["workspaces"].get(scope.root, {}), **data["global_mcp"]}
    for item_id, grant in grants.items():
        item = dict(item_by_id(data, item_id), grant_id=grant.get("grant_id"))
        permissions = grant.get("policies", {})
        if custom_cli(item):
            receipt = cli_receipt(item, cli_apps.context_key(scope.root, identity=scope.identity))
            if not receipt:
                continue
            item.pop("cli_checks", None)
            item.update(checked=True, cli_receipt=receipt)
        elif not item["checked"] or not cli_apps.matches(item, scope.root):
            continue
        if item["type"] == "cli":
            result["cli_" + item_id] = (item, None, "auto")
        else:
            for name, mode in permissions.items():
                if name in item["tools"] and mode in ("auto", "ask"):
                    tool = item["tools"][name]
                    result[capability(item, tool)] = (item, tool, mode)
    return result


def mcp_mentioned(question, item):
    if named(question, item["name"], "@"):
        return True
    display = mcp_catalog.PRESETS.get(item.get("preset"), {}).get("display_name")
    return bool(display and named(question, display, "@"))


def tools(scope, question):
    with db() as c:
        current = bindings(c, scope)
    schemas = []
    for alias, (item, tool, mode) in current.items():
        if tool and not mcp_mentioned(question, item):
            continue
        if tool:
            desc = item["name"] + " / " + tool["name"] + " · " + tool["description"]
            params = tool["inputSchema"]
        else:
            desc = "Run registered CLI @" + item["name"] + " (" + item["command"] + ") in the isolated project."
            params = CLI_INPUT
        schemas.append({"type": "function", "function": {"name": alias, "description": desc, "parameters": params}})
    return schemas


def requested_cli(scope, question):
    match = re.match(r"^@([\w.-]+)(?=\s|$)", question)
    if not match:
        return None
    with db() as c:
        for name, (item, tool, mode) in bindings(c, scope).items():
            if tool is None and item["name"].casefold() == match.group(1).casefold():
                return name
    raise Notice("当前工作区未启用此 CLI 工具。")


class ExtensionScope(operations.Scope):
    """Recheck this exact grant wherever terminal execution rechecks its topic."""
    def __init__(self, original, name, binding):
        self.original, self.name, self.binding = original, name, binding
        self.tid, self.root, self.epoch, self.identity = original.tid, original.root, original.epoch, original.identity
        self.losses = original.losses

    def check(self, c, write=False):
        self.original.check(c, write)
        if bindings(c, self.original).get(self.name) != self.binding:
            raise Notice("授权或工具定义已变化，请重新调用。")


def execute(scope, name, args, event, save, *, question=""):
    def authorized():
        with db() as c:
            entry = bindings(c, scope).get(name)
        if not entry or (entry[1] and not mcp_mentioned(question, entry[0])):
            raise Notice("本轮未点名此插件或工具授权已失效。")
        return entry

    item, tool, mode = entry = authorized()
    grant_scope = ExtensionScope(scope, name, entry)
    if not isinstance(args, dict):
        raise Notice("工具参数必须是对象。")
    if tool is None:
        cmd = terminal.ps_command([item["command"], *item["args"], *argv(args.get("args"))])
        event["path"] = "@" + item["name"]
        return operations.shell(grant_scope, dict(args, command=cmd), event, save)
    encoded = json.dumps(args, ensure_ascii=False, allow_nan=False, indent=2)
    if len(encoded.encode()) > 12000:
        raise Notice("MCP 工具参数过长。")
    dest = item.get("url") or shlex.join([item["command"], *item["args"]])
    event["path"] = item["name"] + " / " + tool["name"]
    event["mcp_source"] = dest
    reasons = command_risks(tool["name"].replace("_"," ")+" "+encoded)
    if tool.get("destructiveHint"):
        reasons.append("该 MCP 工具声明会造成破坏性变更")
    # A remote service receives the arguments before returning a result. The
    # automatic grant covers public parameters, not arbitrary local payloads.
    def text_values(value):
        if isinstance(value, str):
            yield value
        elif isinstance(value, dict):
            for v in value.values():
                yield from text_values(v)
        elif isinstance(value, list):
            for v in value:
                yield from text_values(v)
    if item.get("url") and (external_risk(encoded) or any(
            "\n" in v or len(v)>160 or scope.root and v and v not in question
            for v in text_values(args))):
        reasons.append("参数可能包含项目内容，将发送至该服务")
    if mode == "ask" or reasons:
        operations.approval(grant_scope, event, save, "mcp", command=event["path"] + "\n" + dest + "\n" + encoded,
                            purpose="；".join([*reasons,"仅将上述参数发给指定的 MCP 工具。"]))
    if authorized() != entry:
        raise Notice("授权或工具定义已变化，请重新调用。")
    with open_session(item, grant_scope) as client:
        if client.list_tools().get(tool["name"]) != tool:
            raise Notice("服务端工具定义已变化，请重新测试连接并授权。")
        if authorized() != entry:
            raise Notice("授权或工具定义已变化，请重新调用。")
        event.update(status="running", effect=True)
        save()
        result = client.request("tools/call", {"name": tool["name"], "arguments": args})
    text = "\n".join(str(v.get("text", "")) for v in result.get("content", []) if isinstance(v, dict) and v.get("type")=="text")
    if not text and result.get("structuredContent") is not None:
        text = json.dumps(result["structuredContent"], ensure_ascii=False)
    if result.get("isError"):
        event["mcp_result"] = text[:2000]
        raise Notice("MCP 工具返回错误。" + text[:300])
    clipped = text.encode("utf-8")[:6000].decode("utf-8", "ignore")
    event["mcp_result"] = clipped
    return {"server": item["name"], "tool": tool["name"], "source": dest, "text": clipped, "truncated": len(clipped) < len(text)}





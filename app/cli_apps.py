"""Install catalog apps in the selected workspace's Windows Sandbox dependency directory."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shlex
import tempfile
import threading
import time

import cli_catalog
import operations
import terminal
from project import Notice
from storage import db, topic
from workspace import root_identity

_plans = {}
_plan_lock = threading.Lock()
_action_lock = threading.Lock()
PURPOSE = {"install": "在此工作区的隔离环境安装并验证应用", "update": "在独立目录更新应用并验证新版本",
           "test": "在断网隔离环境中运行应用帮助", "uninstall": "卸载此工作区的应用并撤销启用状态"}


def context_key(root, image=None, identity=None):
    if not root:
        return None
    image = terminal.BACKEND if image is None else image
    if not image:
        return None
    identity = root_identity(root) if identity is None else identity
    value = json.dumps([os.path.normcase(root), list(identity), image])
    return hashlib.sha256(value.encode()).hexdigest()


def matches(item, root):
    return not item.get("catalogName") or item.get("catalogScope") == context_key(root)


def managed_items(data, key):
    return {item["catalogName"]: item for item in data["items"].values()
            if item.get("catalogName") and item["catalogScope"] == key}


def catalog(a):
    import extensions
    warnings = cli_catalog.refresh() if a.get("refresh") is True else []
    with db() as c:
        t = topic(c, a.get("topic"))
        data = extensions.load(c)
        managed = managed_items(data, context_key(t["root"]))
        apps = cli_catalog.entries(c)
        for name, item in managed.items():
            apps.setdefault(name, item["catalogEntry"])
        return dict(apps=[dict(entry, installed=name in managed, itemId=managed[name]["id"] if name in managed else None)
                          for name, entry in apps.items()], warnings=warnings)


def command_for(app, action, slot, prefix):
    """Use alternating fixed slots. A failed upgrade never replaces the active program."""
    entry = app["command"]
    bundled = app["strategy"] == "bundled"
    base = rf"C:\deps\personalbot-cli-{prefix}"
    target = f"{base}-{slot}"
    pip = app["strategy"] == "pip"
    executable = entry if bundled else target + (rf"\Scripts\{entry}.exe" if pip else rf"\{entry}.cmd")
    verify = terminal.ps_command([executable, "--help"])
    remove = "if (Test-Path -LiteralPath {0}) {{ Remove-Item -LiteralPath {0} -Recurse -Force }}"
    if action == "uninstall":
        command = "exit 0" if bundled else "\n".join(remove.format(terminal.ps_arg(base+"-"+n)) for n in ("0","1"))
    elif action == "test" or bundled:
        command = verify
    else:
        setup = remove.format(terminal.ps_arg(target))
        if pip:
            install = terminal.pip_install(target, app["package"])
        elif app["strategy"] == "npm":
            install = terminal.ps_command(["npm.cmd", "install", "--global", "--prefix", target, "--", app["package"]])
        else:
            raise Notice("此应用的安装方式暂不支持。")
        command = "\n".join([setup, install, "if ($LASTEXITCODE) { exit $LASTEXITCODE }", verify])
    return command, executable, action in ("install", "update") and not bundled


def check_state(data, key, name, action):
    item = managed_items(data, key).get(name)
    if action == "install":
        if item:
            raise Notice("此应用已安装在当前工作区。")
        if any(v["name"].casefold() == name and not v.get("catalogName") for v in data["items"].values()):
            raise Notice("已登记同名自定义工具。请先处理名称冲突。")
        if len(data["items"]) >= 128:
            raise Notice("扩展管理器最多可登记 128 项。")
    elif not item:
        raise Notice("此工作区的当前工具链中还未安装此应用。")
    return item


def plan(a):
    import extensions
    action, name = a.get("action"), a.get("name")
    if not isinstance(action, str) or action not in PURPOSE or not isinstance(name, str):
        raise Notice("无效的 CLI 应用操作。")
    with db() as c:
        root = extensions.workspace(c, a)
        scope = operations.Scope(topic(c, a["topic"]))
        image = terminal.BACKEND
        key = context_key(root, image, scope.identity)
        item = check_state(extensions.load(c), key, name, action)
        entry = item["catalogEntry"] if item and action in ("test", "uninstall") else cli_catalog.entries(c).get(name)
        if not entry or not entry["supported"]:
            raise Notice("当前目录未提供可在隔离环境安装的版本。")
        if item and action == "update" and item["catalogEntry"]["strategy"] != entry["strategy"]:
            raise Notice("目录中的安装方式已改变，请卸载旧版后重新安装。")
        slot = item["catalogSlot"] if item else 0
        if action == "update":
            slot = 1 - slot
        prefix = hashlib.sha256(name.encode()).hexdigest()[:32]
        command, executable, network = command_for(entry, action, slot, prefix)
        purpose = PURPOSE[action] + " · " + entry["title"]
        if entry["strategy"] == "bundled":
            purpose = {"install": "检测并登记沙盒中已有的程序", "update": "重新检测沙盒中已有的程序",
                       "uninstall": "移除此应用在本工作区的登记", "test": PURPOSE["test"]}[action] + " · " + entry["title"]
        pending = dict(scope=scope, key=key, image=image, entry=entry, action=action, command=command,
                       executable=executable, slot=slot, network=network, itemId=item and item["id"],
                       revision=item and item["revision"])
    token = secrets.token_urlsafe(24)
    with _plan_lock:
        now = time.monotonic()
        for old in list(_plans):
            if _plans[old][0] <= now or len(_plans) >= 64:
                del _plans[old]
        _plans[token] = now + 300, pending
    return dict(token=token, root=root, command=command, network=network, purpose=purpose)


def recheck(c, p, data):
    p["scope"].check(c)
    if terminal.BACKEND != p["image"]:
        raise Notice("工作区工具链已改变，请重新预览。")
    item = check_state(data, p["key"], p["entry"]["name"], p["action"])
    if (item and item["id"]) != p["itemId"] or (item and item["revision"]) != p["revision"]:
        raise Notice("应用已变化，请刷新后重试。")
    return item


def apply(a):
    import extensions
    token = a.get("token")
    with _plan_lock:
        record = _plans.get(token) if isinstance(token, str) else None
        if not record or record[0] <= time.monotonic():
            raise Notice("操作预览已失效，请重新选择。")
        p = record[1]
        scope = p["scope"]
        if (scope.tid, scope.epoch) != (a.get("topic"), a.get("epoch")):
            raise Notice("操作预览属于另一个话题或工作区。")
        del _plans[token]
    if not _action_lock.acquire(blocking=False):
        raise Notice("另一个 CLI 管理操作正在运行，请稍后重试。")
    try:
        with db() as c:
            recheck(c, p, extensions.load(c))
        with terminal.context(scope.root, scope.tid) as job, tempfile.TemporaryDirectory(prefix="personalbot-cli-") as tmp:
            job.scope = scope
            if job.image_id != p["image"]:
                raise Notice("工作区工具链已改变，请重新预览。")
            result = terminal.run(Path(tmp), p["command"], network=p["network"])
        if result["exit_code"] != 0:
            from webtools import redact_links
            detail = redact_links(result["output"][-1200:].strip())
            raise Notice(f"应用操作失败（退出码 {result['exit_code']}）。请检查沙盒中的程序和所需依赖。\n{detail}")
        entry, action = p["entry"], p["action"]
        with db() as c:
            c.execute("begin immediate")
            data = extensions.load(c)
            item = recheck(c, p, data)
            if action == "install":
                item_id = extensions.register(data, dict(type="cli", name=entry["name"], args=[], command=p["executable"],
                    catalogName=entry["name"], catalogScope=p["key"]))
                item = data["items"][item_id]
            else:
                item_id = item["id"]
            if action == "uninstall":
                del data["items"][item_id]
                for grants in data["workspaces"].values():
                    grants.pop(item_id, None)
            else:
                item.update(checked=True, command=p["executable"], catalogEntry=entry, catalogSlot=p["slot"],
                            revision=item["revision"] + 1)
            extensions.persist(c, data)
        message = {"install": "已安装并通过帮助命令测试，可在当前工作区启用。",
                   "test": "帮助命令运行成功（退出码 0）。", "update": "已更新并通过帮助命令测试。",
                   "uninstall": "已从当前工作区卸载。"}[action]
        return dict(id=item_id, message=message)
    finally:
        _action_lock.release()


def dispatch(name, a):
    if name == "ext_cli_catalog":
        return catalog(a)
    if name == "ext_cli_plan":
        return plan(a)
    if name == "ext_cli_apply":
        return apply(a)
    raise Notice("无效的 CLI 应用操作。")

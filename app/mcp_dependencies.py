"""Prepare local preset packages in a workspace's isolated Windows Sandbox cache."""
from pathlib import Path
import secrets
import shlex
import tempfile
import threading
import time

import operations
import terminal
from project import Notice
from storage import db, topic


plans = {}
plan_lock = threading.Lock()
install_lock = threading.Lock()


def package(preset):
    server = preset.get("server", {})
    command, args = server.get("command"), server.get("args", [])
    if command == "npx" and args[:1] == ["-y"]:
        return args[1]
    if command == "uvx":
        return args[1] if args[0] == "--from" else args[0]
    return None


def directory(preset):
    return "C:/deps/personalbot-mcp-" + preset["name"]


def preparation(preset):
    name = package(preset)
    path = directory(preset)
    if preset["server"]["command"] == "npx":
        return terminal.ps_command(["npm.cmd", "exec", "--yes", "--cache", path, "--package=" + name, "--", "node", "--version"])
    return terminal.pip_install(path, name.removesuffix("@latest"))


def apply_runtime(preset, config):
    if not package(preset):
        return
    path = directory(preset)
    if preset["server"]["command"] == "npx":
        config["env"].update(npm_config_cache=path, npm_config_offline="true")
    else:
        args = preset["server"]["args"]
        offset = 3 if args[0] == "--from" else 1
        config["command"] = path + "/Scripts/" + args[offset-1].removesuffix("@latest") + ".exe"
        config["args"] = config["args"][offset:]


def plan(a):
    import extensions
    from mcp_catalog import PRESETS
    p = PRESETS.get(a.get("preset"))
    if not p or not package(p):
        raise Notice("此服务不需要通过此入口安装运行依赖。")
    with db() as c:
        root = extensions.workspace(c, a)
        scope = operations.Scope(topic(c, a["topic"]))
        image = terminal.BACKEND
    cmd = preparation(p)
    token = secrets.token_urlsafe(24)
    now = time.monotonic()
    with plan_lock:
        for key in list(plans):
            if plans[key][0] < now or len(plans) >= 64:
                del plans[key]
        plans[token] = (now+300, scope, image, cmd)
    return dict(token=token, root=root, command=cmd, network=True, purpose="准备 " + p["display_name"] + " 的隔离运行依赖")


def apply(a):
    with plan_lock:
        record = plans.get(a.get("token"))
        if not record or record[0] < time.monotonic():
            raise Notice("操作预览已失效，请重新选择。")
        _, scope, image, command = record
        if (scope.tid, scope.epoch) != (a.get("topic"), a.get("epoch")):
            raise Notice("工作区已变化，请重新预览。")
        del plans[a["token"]]
    if not install_lock.acquire(blocking=False):
        raise Notice("另一个 MCP 依赖准备操作正在运行，请稍后重试。")
    try:
        with scope.guard():
            pass
        with terminal.context(scope.root, scope.tid) as job, tempfile.TemporaryDirectory(prefix="personalbot-mcp-setup-") as tmp:
            job.scope = scope
            if image != job.image_id:
                raise Notice("Windows 沙盒已变化，请重新预览。")
            result = terminal.run(Path(tmp), command, network=True)
        if result["exit_code"]:
            from webtools import redact_links
            raise Notice("安装运行依赖失败，请检查沙盒中的 npm 或 Python 以及公共网络。\n" +
                         redact_links(result["output"][-1000:]))
        return {"message":"运行依赖已在此工作区隔离环境中准备好，可以测试连接。"}
    finally:
        install_lock.release()

"""Catalog, one-time preview, workspace binding and failure recovery.
Pass vm to also exercise the Windows Sandbox backend. vm-online adds a PyPI install.
"""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))


def verify(folder, mode):
    import cli_catalog
    import extensions
    import operations
    import storage
    import terminal
    from project import Notice, root_path

    storage.initialize()
    roots = []
    tids = []
    for n in ("first", "second"):
        path = folder / n
        path.mkdir()
        roots.append(root_path(str(path)))
        with storage.db() as c:
            tids.append(storage.new_topic(c, roots[-1]))
    if mode == "local":
        terminal.state.update(state="passed", id=terminal.BACKEND)
    else:
        terminal.qualify()
        terminal.require_ready()

    def api(endpoint, tid=tids[0], **kw):
        return extensions.dispatch("ext_"+endpoint, dict(topic=tid, epoch=0, **kw))

    def run(name, action, tid=tids[0]):
        plan = api("cli_plan", tid, name=name, action=action)
        return api("cli_apply", tid, token=plan["token"])

    def fails(fn):
        try:
            fn()
        except Notice:
            return
        raise AssertionError("Expected rejection")

    assert len(api("cli_catalog")["apps"]) >= 3
    assert cli_catalog.install_recipe(dict(install_cmd="pip install demo && date")) == ("", "")
    assert cli_catalog.install_recipe(dict(install_cmd="pip install -U git+https://github.com/a/b.git#subdirectory=tool"))[0] == "pip"
    assert cli_catalog.install_recipe(dict(npm_package="@larksuite/cli")) == ("npm", "@larksuite/cli")
    def lifecycle(name):
        preview = api("cli_plan", name=name, action="install")
        assert preview["network"] == (name != "python")
        assert preview["root"] == roots[0] and "--help" in preview["command"]
        fails(lambda: api("cli_apply", tids[1], token=preview["token"]))
        item_id = api("cli_apply", token=preview["token"])["id"]
        fails(lambda: api("cli_apply", token=preview["token"]))
        assert not api("state")["items"][0]["enabled"]
        api("enable", id=item_id, enabled=True)
        fails(lambda: api("enable", tids[1], id=item_id, enabled=True))
        fails(lambda: api("remove", id=item_id))
        assert not api("state", tids[1])["items"]
        with storage.db() as c:
            scope = operations.Scope(storage.topic(c, tids[0]))
        alias = extensions.requested_cli(scope, "@"+name+" verify")
        assert alias
        if mode != "local":
            out = extensions.execute(scope, alias, dict(args=["--help"], purpose="验证应用可在项目副本中运行"), {}, lambda: None)
            assert out["exit_code"] == 0, out
        run(name, "test")
        before = api("state")["items"][0]["command"]
        if mode == "local":
            with patch.object(terminal, "run", return_value=dict(exit_code=1, output="dependency missing")):
                fails(lambda: run(name, "update"))
            assert api("state")["items"][0]["command"] == before
        run(name, "update")
        assert api("state")["items"][0]["enabled"]
        if name != "python":
            assert before != api("state")["items"][0]["command"]
        run(name, "uninstall")
        assert not api("state")["items"]
    if mode == "local":
        with patch.object(terminal, "run", return_value=dict(exit_code=0, output="help")):
            lifecycle("python")
            lifecycle("ruff")
            run("python", "install")
            run("python", "install", tids[1])
            run("python", "uninstall")
            assert len(api("state", tids[1])["items"]) == 1
            run("python", "uninstall", tids[1])
            custom = api("add", name="python", kind="cli", config={"command": "python"})
            fails(lambda: run("python", "install"))
            with storage.db() as c:
                data = extensions.load(c)
                data["items"][custom]["checked"] = True
                data["workspaces"].setdefault(roots[0], {})[custom] = dict(grant_id="old-grant", policies={})
                extensions.persist(c, data)
                scope = operations.Scope(storage.topic(c, tids[0]))
            assert not api("state")["items"][0]["checked"] and not extensions.tools(scope, "")
            fails(lambda: api("enable", id=custom, enabled=True))
            api("test", id=custom)
            assert api("state")["items"][0]["enabled"] and extensions.tools(scope, "")
            assert not api("state", tids[1])["items"][0]["checked"]
            fails(lambda: api("enable", tids[1], id=custom, enabled=True))
            api("test", tids[1], id=custom)
            with patch.object(terminal, "run", return_value=dict(exit_code=1, output="")):
                fails(lambda: api("test", id=custom))
            assert not api("state")["items"][0]["enabled"] and not extensions.tools(scope, "")
            assert api("state", tids[1])["items"][0]["checked"]
            api("test", id=custom)
            alias = extensions.requested_cli(scope, "@python verify")
            def invoke_custom():
                return extensions.execute(scope, alias, dict(args=["--help"], purpose="检测 CLI"), {}, lambda: None)

            # Restart keeps the CLI registration. First use must qualify the current sandbox.
            with patch.dict(terminal.state, state="unchecked", id=""), \
                    patch.object(terminal, "probe", side_effect=Notice("测试复检失败")) as probe, \
                    patch.object(terminal, "run") as guest:
                assert api("state")["items"][0]["enabled"]
                try:
                    invoke_custom()
                except Notice as exc:
                    assert "测试复检失败" in str(exc), exc
                else:
                    raise AssertionError("CLI ran after sandbox qualification failed")
                probe.assert_called_once()
                guest.assert_not_called()

            # A different backend cannot reuse this workspace's verification receipt.
            with patch.object(terminal, "BACKEND", "fixture-next-backend"), \
                    patch.dict(terminal.state, state="passed", id="fixture-next-backend"):
                item = api("state")["items"][0]
                assert not item["checked"] and not item["enabled"]
                assert not extensions.tools(scope, "")
                fails(lambda: api("enable", id=custom, enabled=True))
                with patch.object(terminal, "run") as guest:
                    fails(invoke_custom)
                    guest.assert_not_called()
                api("test", id=custom)
                assert api("state")["items"][0]["enabled"]
                assert invoke_custom()["exit_code"] == 0
    else:
        lifecycle("python")
        if mode == "vm-online":
            apps = api("cli_catalog", refresh=True)["apps"]
            assert any(v["name"] == "obsidian-agent-cli" and v["supported"] for v in apps)
            lifecycle("obsidian-agent-cli")
    print(mode, "catalog lifecycle passed")


if __name__ == "__main__":
    mode = sys.argv[1] if len(sys.argv) > 1 else "local"
    if mode not in ("local", "vm", "vm-online"):
        raise SystemExit("expected local, vm or vm-online")
    with tempfile.TemporaryDirectory(prefix="personalbot-cli-test-") as temp:
        os.environ["LOCALAPPDATA"] = str(Path(temp) / "profile")
        verify(Path(temp), mode)

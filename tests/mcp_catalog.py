"""Exercise the shipped catalog, real credential vault and public/runtime split."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch


def exercise(tmp):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
    os.environ["LOCALAPPDATA"] = str(tmp)
    import extensions as ext
    import mcp_catalog
    import mcp_client
    import provider
    import storage
    import terminal
    from project import Notice

    storage.initialize()
    get = lambda action, **args: ext.dispatch("ext_" + action, args)
    rows = get("mcp_catalog")["presets"]
    listed = {r["name"]: r for r in rows}
    assert len(listed) == len(rows) < len(mcp_catalog.PRESETS)
    assert set(listed) == set(mcp_catalog.CATALOG)
    assert {"github-remote", "exa", "brave-search-http"} <= {
        r["name"] for r in rows if r["category"] == "开发者工具"}
    assert not {"github", "context7", "brave-search", "snowflake", "lusha", "openai-docs",
                "monday", "wordpress-com"} & listed.keys()
    assert listed["playwright"]["dependency_package"] and listed["figma"]["transport"] == "streamableHttp"
    for row in rows:
        definition = mcp_catalog.PRESETS[row["name"]]
        original = mcp_catalog.ZH.get(row["name"], definition["description"])
        assert len(original) <= 48 or row["name"] == "github-remote"
        assert 0 < len(row["description"]) <= 48 and row["install_supported"]
        assert row["description"] != row["name"] and any("\u4e00" <= c <= "\u9fff" for c in row["description"])
        assert row["transport"] != "stdio" or row["name"] == "playwright"
        mcp_catalog.safe_config(row["name"], definition["server"], definition.get("fields", []), {})
    assert next(r for r in rows if r["name"] == "notion")["description"] == "读取和更新工作区"
    secret = secrets.token_urlsafe(24)
    rotated = secrets.token_urlsafe(24)
    ids = []
    def stored(ident):
        with storage.db() as c:
            data = ext.load(c)
            assert secret not in json.dumps(data) and rotated not in json.dumps(data)
            public = next(i for i in ext.public(data, None) if i["id"] == ident)
            assert "mcp_field_refs" not in public
            return data["items"][ident]

    def existing_connection(preset, values):
        if preset in listed:
            return get("mcp_connect", preset=preset, values=values)
        try:
            get("mcp_connect", preset=preset, values=values)
        except Notice:
            pass
        else:
            raise AssertionError("retired preset allowed a new connection")
        # Seed the same persisted record that the pre-curation catalog created.
        with patch.dict(mcp_catalog.CATALOG, {preset: ("原预设", "原简介")}):
            ident = get("mcp_connect", preset=preset, values=values)
        saved_row = next(r for r in get("mcp_catalog")["presets"] if r["name"] == preset)
        assert saved_row["category"] == "已保存的预设"
        assert set(values) <= {f["name"] for f in saved_row["required_fields"]}
        return ident

    try:
        for retired_oauth in ("monday", "wordpress-com"):
            ident = existing_connection(retired_oauth, {})
            ids.append(ident)
            assert stored(ident)["auth"] == "oauth"
            assert get("mcp_connect", preset=retired_oauth, id=ident, values={}) == ident
        brave = get("mcp_connect", preset="brave-search-http", values={})
        ids.append(brave)
        cfg = mcp_catalog.runtime(stored(brave))
        assert (cfg["type"], cfg["url"], cfg["auth"]) == ("http", "http://127.0.0.1:8080/mcp", "none")
        assert not cfg["headers"] and not cfg["env"]
        get("mcp_connect", id=brave, preset="brave-search-http", values={"service_url": "http://localhost:9999/mcp"})
        assert mcp_catalog.runtime(stored(brave))["url"] == "http://localhost:9999/mcp"
        for preset, field, check in [
            ("browserbase", "browserbase_api_key", lambda cfg: secret in cfg["url"]),
            ("lusha", "lusha_api_key", lambda cfg: cfg["headers"]["x-api-key"] == secret),
            ("brave-search", "brave_api_key", lambda cfg: cfg["env"]["BRAVE_API_KEY"] == secret),
            ("context7", "context7_api_key", lambda cfg: cfg["args"][-1] == secret),
            ("github-remote", "github_token", lambda cfg: cfg["headers"]["Authorization"] == "Bearer " + secret),
        ]:
            ident = existing_connection(preset, {field:secret})
            ids.append(ident)
            item = stored(ident)
            cfg = mcp_catalog.runtime(item)
            assert check(cfg) and secret in cfg["_redactions"]
            if cfg["type"] == "stdio":
                # wsb.exe only receives the fixed guest bridge invocation.
                with patch.object(terminal, "launcher", return_value="wsb.exe"):
                    job = terminal.Job(None, None)
                    assert secret not in str(terminal.guest_exec(job, terminal.GUEST_BRIDGE))
            else:
                client = mcp_client.Remote(cfg, "")
                assert secret not in str(client.sanitized({"text": cfg["url"] + secret}))
            assert get("mcp_connect", preset=preset, values={}, id=ident) == ident
            old = mcp_catalog.refs(item)[field]
            assert get("mcp_connect", preset=preset, values={field:rotated}, id=ident) == ident
            assert not provider.key(old) and mcp_catalog.runtime(stored(ident))["_redactions"] == [rotated]
        ident = existing_connection("snowflake", {"snowflake_mcp_url":"https://example.com/mcp","snowflake_token":secret})
        ids.append(ident)
        cfg = mcp_catalog.runtime(stored(ident))
        assert cfg["url"] == "https://example.com/mcp" and cfg["headers"]["Authorization"] == "Bearer " + secret
        assert cfg["headers"]["X-Snowflake-Authorization-Token-Type"] == "PROGRAMMATIC_ACCESS_TOKEN"
        try:
            get("mcp_connect", id=ident, preset="snowflake", values={"snowflake_mcp_url":"https://example.org/mcp"})
        except Notice:
            pass
        else:
            raise AssertionError("preset credential retained across different endpoints")
        servers = {"custom-header":{"type":"streamableHttp", "url":"https://example.com/mcp", "headers":{"X-Key":secret}, "toolTimeout":55}}
        assert secret not in json.dumps(get("preview", servers=servers))
        ids.extend(get("import", servers=servers))
        cfg = mcp_catalog.runtime(stored(ids[-1]))
        assert cfg["tool_timeout"] == 55 and cfg["headers"]["X-Key"] == secret
        ident = ids[-1]
        update = {"type":"http", "url":cfg["url"], "auth":"headers", "toolTimeout":55}
        revision = stored(ident)["revision"]
        get("mcp_update", id=ident, revision=revision, config=update)
        assert stored(ident)["revision"] == revision
        get("mcp_update", id=ident, revision=revision, config=dict(update, toolTimeout=75))
        assert mcp_catalog.runtime(stored(ident))["headers"]["X-Key"] == secret
        changed = dict(update, url="https://example.org/alternative")
        try:
            get("mcp_update", id=ident, config=changed, keep_fields=["header:X-Key"])
        except Notice:
            pass
        else:
            raise AssertionError("credential retained across destinations")
        get("mcp_update", id=ident, config=changed)
        assert not mcp_catalog.runtime(stored(ident))["headers"]
        try:
            get("mcp_connect", preset="github-remote", values={})
        except Notice:
            pass
        else:
            raise AssertionError("required fields accepted empty")
    finally:
        for ident in ids:
            refs = list(mcp_catalog.refs(stored(ident)).values())
            get("remove", id=ident)
            assert not any(provider.key(ref) for ref in refs)
    assert get("mcp_catalog")["presets"] == rows
    print(f"{len(rows)} curated presets, legacy reconnect, custom import, vault rotation and Windows Sandbox argument scoping passed")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as profile:
        exercise(Path(profile))

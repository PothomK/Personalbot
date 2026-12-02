"""Exercise the shipped catalog, real credential vault and public/runtime split."""
import json
import os
import secrets
import sys
import tempfile
from pathlib import Path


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
    assert len({r["name"] for r in rows}) == len(rows) == len(mcp_catalog.PRESETS)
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
    try:
        for preset, field, check in [
            ("browserbase", "browserbase_api_key", lambda cfg: secret in cfg["url"]),
            ("lusha", "lusha_api_key", lambda cfg: cfg["headers"]["x-api-key"] == secret),
            ("brave-search", "brave_api_key", lambda cfg: cfg["env"]["BRAVE_API_KEY"] == secret),
            ("context7", "context7_api_key", lambda cfg: cfg["args"][-1] == secret),
        ]:
            ident = get("mcp_connect", preset=preset, values={field:secret})
            ids.append(ident)
            item = stored(ident)
            cfg = mcp_catalog.runtime(item)
            assert check(cfg) and secret in cfg["_redactions"]
            if cfg["type"] == "stdio":
                cmd, forwarded, flags = terminal.stdio_command([cfg["command"], *cfg["args"]], cfg["env"], cfg["_redactions"])
                assert secret not in str([cmd, flags])
                assert secret in forwarded.values() and all(k.startswith("PB_MCP_") for k in forwarded)
            else:
                client = mcp_client.Remote(cfg, "")
                assert secret not in str(client.sanitized({"text": cfg["url"] + secret}))
            assert get("mcp_connect", preset=preset, values={}, id=ident) == ident
            old = mcp_catalog.refs(item)[field]
            assert get("mcp_connect", preset=preset, values={field:rotated}, id=ident) == ident
            assert not provider.key(old) and mcp_catalog.runtime(stored(ident))["_redactions"] == [rotated]
        ident = get("mcp_connect", preset="snowflake", values={"snowflake_mcp_url":"https://example.com/mcp","snowflake_token":secret})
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
            get("mcp_connect", preset="snowflake", values={})
        except Notice:
            pass
        else:
            raise AssertionError("required fields accepted empty")
        print(f"{len(rows)} presets; URL, query, header, env, arg targets; masked preview, vault rotation, Docker argument scoping passed")
    finally:
        for ident in ids:
            refs = list(mcp_catalog.refs(stored(ident)).values())
            get("remove", id=ident)
            assert not any(provider.key(ref) for ref in refs)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as profile:
        exercise(Path(profile))

"""Local skill snapshots, package import atomicity, and scope changes."""
import io
import json
import os
from pathlib import Path
import sqlite3
import stat
import sys
import tempfile
from zipfile import ZipFile, ZipInfo

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def run(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp/"data")
    import extensions
    import operations
    import skills
    import storage
    from project import Notice

    def denied(fn):
        try:
            fn()
        except Notice:
            return
        raise AssertionError("Expected the operation to be rejected")

    # Upgrade a pre-global database and ensure the old workspace rows cannot
    # resurrect a later global disable on restart.
    with sqlite3.connect(":memory:") as legacy:
        legacy.execute("create table skills(name text primary key,source text)")
        legacy.execute("insert into skills values('guide','local')")
        legacy.execute("create table skill_enabled(root text,skill text)")
        legacy.execute("insert into skill_enabled values('old-root','guide')")
        skills.initialize(legacy)
        assert legacy.execute("select enabled from skills").fetchone()[0] == 1
        legacy.execute("update skills set enabled=0")
        skills.initialize(legacy)
        assert legacy.execute("select enabled from skills").fetchone()[0] == 0

        legacy.execute("create table settings(name text primary key,value text)")
        original = {"items":{"docs":{"type":"http","tools":{"read":{}, "write":{}}}},
                    "workspaces":{"a":{"docs":{"policies":{"read":"auto","write":"auto"}}},
                                  "b":{"docs":{"policies":{"read":"ask"}}}}}
        extensions.persist(legacy, original)
        upgraded = extensions.load(legacy)
        assert upgraded["global_mcp"]["docs"]["policies"] == {"read":"ask"}
        assert upgraded["workspaces"] == {"a":{}, "b":{}}
        upgraded["global_mcp"].clear()
        extensions.persist(legacy, upgraded)
        assert not extensions.load(legacy)["global_mcp"]

    storage.initialize()
    project, other = tmp/"project",tmp/"other"
    project.mkdir()
    other.mkdir()
    with storage.db() as c:
        first, second = [storage.new_topic(c,str(p)) for p in (project, other)]
        scope = operations.Scope(storage.topic(c,first))
        other_scope = operations.Scope(storage.topic(c,second))
    body = b"---\nname: tutorial\n---\nRead the introduction."
    opened = skills.preview(skills.validated_files([("SKILL.md",body),("assets/template.bin",b"\xff\x00")]),"local")
    assert opened["skills"][0]["files"]==["SKILL.md","assets/template.bin"]
    assert skills.install(opened["token"])==["tutorial"]
    denied(lambda:skills.install(opened["token"]))
    denied(lambda:skills.invocations(scope,"$tutorial help"))
    context = {"topic":first,"epoch":scope.epoch,"name":"tutorial","enabled":True}
    skills.dispatch("skills_enable",context)
    assert skills.invocations(scope,"$tutorial help")[0][2]["assets/template.bin"]==b"\xff\x00"
    assert skills.invocations(other_scope,"请使用 $tutorial 帮忙")[0][0] == "tutorial"
    assert not skills.invocations(other_scope, "Read the introduction.")
    assert not skills.invocations(other_scope, "@tutorial help")
    with storage.db() as c:
        storage.move_topic(c,first,str(other))
    denied(lambda:skills.invocations(scope,"$tutorial help"))
    denied(lambda:skills.dispatch("skills_enable",context))
    # A colliding service must roll back all newly staged skills in the same package.
    servers = {"docs":{"url":"https://learn.microsoft.com/api/mcp"}}
    with storage.db() as c:
        extensions.install_servers(c,servers)
    blob = io.BytesIO()
    with ZipFile(blob,"w") as z:
        z.writestr("wrapper/plugin.json",json.dumps({"skills":["guides/demo"],"mcpServers":servers}))
        z.writestr("wrapper/guides/demo/SKILL.md",body.replace(b"tutorial",b"example"))
    p = skills.preview(skills.unpack(blob.getvalue()),"fixture ZIP")
    denied(lambda:skills.install(p["token"]))
    assert all(s["name"]!="example" for s in skills.dispatch("skills_list",{"topic":second}))
    for path in ("../outside","C:/escape","assets/trailing.","a\\b","con.txt"):
        denied(lambda:skills.validated_files([(path,b"")]))
    denied(lambda:skills.validated_files([("Foo/T",b""),("foo/u",b"")]))
    denied(lambda:skills.validated_files([("foo/data",b""),("foo",b"")]))
    blob = io.BytesIO()
    with ZipFile(blob,"w") as z:
        link = ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        z.writestr(link,"target")
    denied(lambda:skills.unpack(blob.getvalue()))
    print("PASS immutable previews, UTF-8 and binary files, scoped invocation, stale grants, atomic plugin rollback and unsafe archive members")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as folder:
        run(Path(folder))

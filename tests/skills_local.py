"""Local skill snapshots, package import atomicity, and scope changes."""
import io
import json
import os
from pathlib import Path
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
    denied(lambda:skills.invocation(scope,"$tutorial help"))
    context = {"topic":first,"epoch":scope.epoch,"name":"tutorial","enabled":True}
    skills.dispatch("skills_enable",context)
    assert skills.invocation(scope,"$tutorial help")[2]["assets/template.bin"]==b"\xff\x00"
    denied(lambda:skills.invocation(other_scope,"$tutorial help"))
    with storage.db() as c:
        storage.move_topic(c,first,str(other))
    denied(lambda:skills.invocation(scope,"$tutorial help"))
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

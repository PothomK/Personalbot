"""Actual file/SQLite effects with a simulated approval click and guest process."""
import os
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))


def exercise(tmp):
    os.environ["LOCALAPPDATA"] = str(tmp/"profile")
    import operations as ops
    import storage
    import webtools
    from file_policy import command_risks

    storage.initialize()
    project = tmp/"project"
    project.mkdir()
    with storage.db() as c:
        tid = storage.new_topic(c,str(project))
        scope = ops.Scope(storage.topic(c,tid))
        c.execute("insert into turns(topic,question,status) values(?,'fixture','running')",(tid,))
    target = project/"notes.txt"
    event, cards = {}, []
    allow = False
    def save():
        card = event.get("card")
        if card:
            cards.append(card)
            ops.decide(tid, card["id"], allow, [v["path"] for v in card["changes"]])

    def edit(*operations):
        event.clear()
        ops.edit(scope,{"operations":list(operations)},event,save)

    write = dict(op="write",path=target.name,text="notes")
    try:
        edit(write)
    except ops.ApprovalDenied:
        pass
    assert len(cards)==1 and not target.exists()
    allow=True
    edit(write)
    assert target.read_text()=="notes" and len(cards)==2
    with storage.db() as c:
        storage.set_access(c,tid,"write")
        scope = ops.Scope(storage.topic(c,tid))
    cards.clear()
    edit(dict(write,text="updated"),dict(write,path="second.txt"))
    edit(dict(op="move",path="second.txt",to="moved.txt"))
    edit(dict(op="delete",path="moved.txt"))
    assert not cards and target.read_text()=="updated"
    db_file = project/"customers.sqlite"
    db_file.write_bytes(b"fixture database")
    allow=False
    try:
        edit(dict(op="delete",path=db_file.name))
    except ops.ApprovalDenied:
        pass
    assert cards[-1]["purpose"] and db_file.exists()
    (project/".env").write_text("TEST_VALUE=fixture")
    for command in ("git reset --hard","Remove-Item -Recurse project",
                    "DROP TABLE sample","Set-NetFirewallProfile -Enabled False","read id_ed25519"):
        assert command_risks(command)
        with patch.object(ops.terminal,"require_available"), patch.object(ops.terminal,"run") as run:
            event.clear()
            try:
                ops._shell(scope,dict(command=command,purpose="fixture"),event,save,None)
            except ops.ApprovalDenied:
                pass
            assert cards[-1]["kind"]=="risk" and not run.called
    assert webtools._needs_approval("web_search","customer_email=sample@example.test","",[])
    def guest(dest,command,network):
        assert not (dest/".env").exists()
        (dest/"report.txt").write_text("result")
        return dict(output="ok",exit_code=0)
    with patch.object(ops.terminal,"require_available"),patch.object(ops.terminal,"run",guest):
        n=len(cards)
        event.clear()
        ops._shell(scope,dict(command="report",purpose="fixture"),event,save,None)
        assert len(cards)==n and (project/"report.txt").read_text()=="result" and "artifact_id" not in event
        (project/"report.txt").unlink()
        event.clear()
        ops._shell(scope,dict(command="report",purpose="fixture",outputs=["report.txt"]),event,save,None)
        assert event["deliverables"]==["report.txt"]
        import base64
        assert base64.b64decode(ops.terminal_api("terminal_download",dict(topic=tid,id=event["artifact_id"],path="report.txt")))==b"result"
    print("PASS asked/refused/automatic edits, risk prompts before execution, isolated credentials, selective downloads")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as d:
        exercise(Path(d))

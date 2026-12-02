"""Restart during file operations or approval. Uses only a disposable database."""
import json
import os
import sys
import tempfile
from pathlib import Path


def exercise(tmp):
    os.environ["LOCALAPPDATA"]=tmp
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
    from storage import db, initialize, state
    initialize()
    tid=state()["active"]
    cases=[
        (dict(tool="edit_files",status="running"),True),
        (dict(tool="run_terminal",status="running"),True),
        (dict(tool="read_file",status="running"),False),
        (dict(tool="edit_files",status="approval",card={"kind":"edit"}),False),
        (dict(tool="run_terminal",status="approval",card={"kind":"network"}),False),
        (dict(tool="run_terminal",status="approval",card={"kind":"writeback"}),True),
        (dict(tool="edit_files",status="done",effect=True),True),
    ]
    with db() as c:
        for ev,_ in cases:
            c.execute("insert into turns(topic,question,status,events) values(?,'interrupted','running',?)",
                      (tid,json.dumps([ev])))
    initialize()
    latest=state(tid)["turns"]
    for turn,(original,effect) in zip(latest,cases,strict=True):
        ev=turn["events"][0]
        assert turn["status"]=="error" and "card" not in ev
        assert ev.get("effect",False)==effect
        assert ev["status"]==("done" if original["status"]=="done" else "error")
    initialize()
    assert state(tid)["turns"]==latest
    print("PASS restart invalidates pending approvals, preserves read retries and guards uncertain edits/execution")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(tmp)

"""NTFS fixtures for write paths, held handles and multi-file compare-before-commit."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import workspace as ws
from project import Notice, lines
from file_policy import change_risk

def blocked(fn):
    try:
        fn()
    except (Notice,OSError):
        return
    raise AssertionError("Operation should have been refused")

def verify(tmp):
    root, outside = tmp/"project", tmp/"private"
    root.mkdir()
    outside.mkdir()
    private = outside/"private.txt"
    private.write_bytes(b"canary")
    src, dest = root/"a.txt", root/"b.txt"
    src.write_bytes(b"alpha\r\nbeta\r\n")
    dest.write_bytes(b"before")
    subprocess.run(["cmd","/c","mklink","/J",str(root/"linked"),str(outside)],
                   check=True,stdout=subprocess.DEVNULL)
    os.link(private,root/"hard.txt")
    for name in ("../private/private.txt","linked/private.txt","linked/new.txt",
                 "hard.txt",str(private),"x.txt:other","CON","dir./child"):
        blocked(lambda:ws.prepare(root,[dict(op="write",path=name,text="unsafe")]))
    blocked(lambda:lines(root,"hard.txt"))
    assert private.read_bytes()==b"canary" and not (outside/"new.txt").exists()
    changes = ws.prepare(root,[dict(op="move",path="a.txt",to="b.txt")])
    assert not change_risk(changes)
    dest.write_bytes(b"external")
    blocked(lambda:ws.commit(root,changes))
    assert src.read_bytes()==b"alpha\r\nbeta\r\n" and dest.read_bytes()==b"external"
    changes = ws.prepare(root,[dict(op="write",path="new/sub/c.txt",text="new"),
                                      dict(op="delete",path="b.txt")])
    original_dispose = ws._dispose
    def fail_old(f, enabled):
        if enabled and os.fstat(f.fileno()).st_ino == dest.stat().st_ino:
            raise OSError("injected delete failure")
        original_dispose(f,enabled)
    with patch.object(ws,"_dispose",fail_old):
        blocked(lambda:ws.commit(root,changes))
    assert not (root/"new").exists() and dest.read_bytes()==b"external"
    ops = [dict(op="replace",path="a.txt",old="alpha\nbeta",new="fixed\nresult")]
    changes = ws.prepare(root,ops)
    assert not change_risk(changes)
    ws.commit(root,changes)
    assert src.read_bytes()==b"fixed\r\nresult\r\n"
    changes = ws.prepare(root,[dict(op="replace",path="a.txt",old="fixed",new="local")])
    assert not change_risk(changes)
    ws.commit(root,changes)
    changes = ws.prepare(root,[dict(op="write",path="new/sub/c.txt",text="new")])
    assert not change_risk(changes)
    ws.commit(root,changes)
    assert (root/"new/sub/c.txt").read_bytes()==b"new"
    changes = ws.prepare(root,[dict(op="move",path="a.txt",to="b.txt")])
    ws.commit(root,changes)
    assert not src.exists() and dest.read_bytes()==b"local\r\nresult\r\n"
    print("PASS NTFS traversal, junction, hard link, ADS and reserved names denied; stale multi-file move, rollback, CRLF edit and nested creation")

if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        verify(Path(tmp))

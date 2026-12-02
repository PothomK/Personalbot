"""Kill only the synthetic terminal owner and verify that its online guest expires."""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def child(folder):
    os.environ["LOCALAPPDATA"]=str(folder)
    import storage
    import terminal
    storage.initialize()
    project=folder/"project"
    project.mkdir()
    terminal.qualify(str(project),terminal.DEFAULT_IMAGE)
    with terminal.context(str(project),7) as job, terminal.container(job,project,True,cache=False):
        assert terminal.invoke(terminal.exec_args(job,"id","-u")).strip()==b"65534"
        assert terminal.invoke(terminal.exec_args(job,"/bin/sh","-c","test ! -w /proc/1/fd/0; grep '^Uid:' /proc/1/status")).split()[1]==b"65533"
        (folder/"job").write_text(job.name)
        time.sleep(60)


def verify(folder):
    os.environ["LOCALAPPDATA"]=str(folder)
    import terminal
    proc=subprocess.Popen([sys.executable,str(Path(__file__)),"--child",str(folder)])
    try:
        end=time.monotonic()+40
        while not (folder/"job").exists():
            if proc.poll() is not None or time.monotonic()>end:
                raise AssertionError("Container could not start")
            time.sleep(.1)
        name=(folder/"job").read_text()
        assert terminal.invoke(["inspect","--format","{{.State.Running}}",name]).strip()==b"true"
        start=time.monotonic()
        proc.terminate()
        proc.wait(5)
        while time.monotonic()-start<18:
            if not terminal.invoke(["ps","-aq","--filter","name=^/"+name+"$"]).strip():
                print("PASS Windows owner terminated: online container removed after",round(time.monotonic()-start,2),"seconds")
                return
            time.sleep(.25)
        raise AssertionError("Container survived host lease")
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


if __name__=="__main__":
    if len(sys.argv)>1:
        child(Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as temp:
            verify(Path(temp))

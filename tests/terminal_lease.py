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
    terminal.qualify()
    terminal.require_ready()
    def progress(**fields):
        if fields.get("run_id"):
            (folder/"job").write_text(job.vm)
    with terminal.context(str(project),7,progress) as job:
        terminal.run(project, "Start-Sleep -Seconds 120", network=True)


def verify(folder):
    os.environ["LOCALAPPDATA"]=str(folder)
    import terminal
    proc=subprocess.Popen([sys.executable,str(Path(__file__)),"--child",str(folder)])
    try:
        end=time.monotonic()+300
        while not (folder/"job").exists():
            if proc.poll() is not None or time.monotonic()>end:
                raise AssertionError("Windows Sandbox could not start")
            time.sleep(.1)
        name=(folder/"job").read_text()
        def running():
            result = subprocess.run([terminal.launcher(),"list"],capture_output=True,timeout=20,check=True)
            return name.encode() in result.stdout.lower() or name.encode("utf-16-le") in result.stdout.lower()
        assert running()
        proc.terminate()
        proc.wait(5)
        deadline = time.monotonic()+100
        while time.monotonic() < deadline:
            if not running():
                print("PASS Windows Sandbox stopped after host termination")
                return
            time.sleep(.5)
        raise AssertionError("VM survived host lease")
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

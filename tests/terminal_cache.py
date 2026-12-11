import os
from pathlib import Path
import sys
import tempfile


sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def main(folder):
    os.environ["LOCALAPPDATA"]=str(folder/"data")
    import storage
    import terminal
    storage.initialize()
    first,second=folder/"first",folder/"second"
    for root in (first,second):
        root.mkdir()
    terminal.qualify()
    terminal.require_ready()
    def run(root,cmd):
        with terminal.context(str(root),1):
            result=terminal.run(root,cmd)
            assert result["exit_code"]==0,result["output"]
            return result["output"].strip()
    run(first, "Set-Content C:/deps/proof local-tool")
    assert run(first,"Get-Content C:/deps/proof") == "local-tool"
    assert run(second,"Test-Path C:/deps/proof") == "False"
    sent=[]
    def progress(**fields):
        if "ready" in fields.get("output","") and not sent:
            job.input("test input")
            sent.append(True)
    with terminal.context(str(second),1,progress) as job:
        failed=terminal.execute(job,second,{"shell":'Write-Output ready; $line=[Console]::ReadLine(); Write-Output $line; exit 7'},timeout=45)
        assert failed["exit_code"]==7 and sent and "test input" in failed["output"],failed
    assert not list(first.iterdir()) and not list(second.iterdir())
    print("PASS fresh offline Windows VMs: registered tool persisted only in its own workspace cache")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))

"""Real offline dependency-cache persistence and separation by workspace."""
import os
from pathlib import Path
import sys
import tempfile

from terminal_docker import cleanup_test_volumes
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def main(folder):
    os.environ["LOCALAPPDATA"]=str(folder/"data")
    import storage
    import terminal
    storage.initialize()
    first,second=folder/"first",folder/"second"
    for root in (first,second):
        root.mkdir()
        terminal.qualify(str(root),terminal.DEFAULT_IMAGE)
    def run(root,cmd):
        with terminal.context(str(root),1):
            result=terminal.run(root,cmd)
            assert result["exit_code"]==0,result["output"]
            return result["output"].strip()
    run(first,"mkdir -p /deps/bin; printf '#!/bin/sh\\necho local-tool\\n' > /deps/bin/cache-proof; chmod +x /deps/bin/cache-proof")
    assert run(first,"cache-proof")=="local-tool"
    assert run(second,"test ! -e /deps/bin/cache-proof; ! command -v cache-proof")==""
    assert not list(first.iterdir()) and not list(second.iterdir())
    print("PASS same image, fresh offline containers: registered tool persisted only in its own workspace cache")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        try:
            main(Path(tmp))
        finally:
            cleanup_test_volumes(tmp)

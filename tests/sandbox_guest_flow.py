"""Run only a fixed synthetic guest command with the shipping interpreter and
PowerShell to test the bridge on hosts where Windows Sandbox is unavailable."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
import sandbox_guest as guest
import terminal

with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    control, report, baseline = (base/name for name in ("input","output","baseline"))
    for folder in (control, report, baseline):
        folder.mkdir()
    (baseline/"sample").write_text("from snapshot")
    (control/"stdin").write_bytes(b"from stdin\n")
    script = ("python -m pip --version\nif ($LASTEXITCODE) { exit $LASTEXITCODE }\n"
              "python -c \"from pathlib import Path; print(Path('sample').read_text()); "
              "Path('result').write_text(input()); raise SystemExit(7)\"")
    (control/"request.json").write_text(json.dumps(dict(shell=script,network=False)), encoding="utf-8")
    previous = Path.cwd()
    try:
        with patch.dict(os.environ), patch.multiple(guest, CONTROL=control, REPORT=report, BASELINE=baseline,
                WORK=base/"work", PYTHON=base/"PBTools/python.exe", RUNTIME=terminal.runtime(base)):
            code = guest.run()
    finally:
        os.chdir(previous)
    output = (report/"stdout").read_text("utf-8")
    assert code == 7 and "pip " in output and "from snapshot" in output, (code, output)
    with (report/"results").open("rb") as stream:
        assert terminal.read_results(stream)["result"][0] == b"from stdin"
    assert not (baseline/"result").exists()
    print("PASS guest bridge fixture: packaged Python/pip, PowerShell, stdin, exit 7, private copy and result collection")

"""The shipping terminal must reject requests before chat qualification."""
from pathlib import Path
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
from project import Notice
import terminal


def verify_stop(directory):
    marker = directory / "unexpected.txt"
    command = f'cmd.exe /d /c echo unexpected > "{marker}"'
    starts = []

    def record_process(event, args):
        if event in {"subprocess.Popen", "os.system", "os.startfile", "os.spawn"}:
            starts.append(event)

    sys.addaudithook(record_process)
    for network in (False, True, False):
        try:
            terminal.run(directory, command, network=network)
        except Notice as error:
            assert "已停止" in str(error)
        else:
            raise AssertionError("Unqualified backend accepted a command")
    assert not marker.exists() and not starts, (marker, starts)
    print("PASS shipping gate: three commands stopped, no process launches or writes")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        verify_stop(Path(temp))

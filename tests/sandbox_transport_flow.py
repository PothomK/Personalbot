"""Exercise the host/guest result format and public-only network broker without a VM."""
import base64
import json
from pathlib import Path
import socket
import struct
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"app"))
import public_http
import sandbox_guest
import sandbox_transport
import terminal
from project import Notice


def frames(stream):
    deadline = time.monotonic() + 4
    while time.monotonic() < deadline:
        line = stream.readline()
        if line:
            return json.loads(line)
        time.sleep(.01)
    raise AssertionError("Proxy response timed out")


def test_broker(control, report):
    with sandbox_transport.host_proxy(control, report), (report/"connect").open("ab", buffering=0) as request, (control/"reply").open("rb", buffering=0) as response:
        def send(ident, kind, value=""):
            request.write(json.dumps([ident, kind, value]).encode() + b"\n")
        send(1, "open", "127.0.0.1:443")
        assert frames(response) == [1, "close", ""]
        upstream, peer = socket.socketpair()
        with upstream, peer, patch.object(public_http, "public_addresses", return_value=["pinned"]) as resolve, patch.object(public_http, "_connect", return_value=upstream) as connect:
            send(2, "open", "example.com:443")
            assert frames(response) == [2, "ready", ""]
            resolve.assert_called_once_with("example.com",443)
            assert connect.call_args.args[0] == ["pinned"]
            send(2, "data", base64.b64encode(b"guest request").decode())
            peer.settimeout(3)
            assert peer.recv(1024) == b"guest request"
            peer.sendall(b"public response")
            ident, kind, data = frames(response)
            assert (ident, kind, base64.b64decode(data)) == (2, "data", b"public response")
            send(2, "close")


def test_results(work, report):
    (work/"sample.bin").write_bytes(b"\x00\xff")
    with patch.object(sandbox_guest, "WORK", work), patch.object(sandbox_guest, "REPORT", report):
        sandbox_guest.collect()
    with (report/"results").open("r+b") as stream:
        assert terminal.read_results(stream) == {"sample.bin": (b"\x00\xff", None)}
        stream.seek(0)
        stream.write(b"PBW1" + struct.pack("<II", 5, 1) + b"../abX" + bytes(8))
        stream.truncate()
        try:
            terminal.read_results(stream)
        except Notice:
            pass
        else:
            raise AssertionError("Outside result path accepted")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        work, report, control = (Path(tmp)/n for n in ("work", "report", "control"))
        for folder in (work, report, control):
            folder.mkdir()
        test_results(work, report)
        test_broker(control, report)
        print("PASS binary results, outside-path rejection, private CONNECT denial and bidirectional proxy frames")

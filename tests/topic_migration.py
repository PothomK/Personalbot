"""Upgrade a database created by the v1 Windows release. Pass that zip as argv[1]."""
import ctypes
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from zipfile import ZipFile

from browser_flow import Model, wait


def exercise(tmp, archive):
    with ZipFile(archive) as z:
        z.extractall(tmp / "v1")
    project = (tmp / "sample").resolve()
    project.mkdir()
    (project / "README.md").write_text("sample project", encoding="utf8")
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    threading.Thread(target=model.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{model.server_port}" + Model.route
    data = tmp / "old-data"
    env = dict(os.environ, LOCALAPPDATA=str(data))
    proc = subprocess.Popen([str(tmp / "v1/Personalbot/Personalbot.exe"), "--no-browser"], env=env)
    address = data / "Personalbot/instance.txt"
    url = wait(lambda: address.read_text())

    def api(name, **args):
        req = urllib.request.Request(url + "/api/" + name, json.dumps(args).encode(), {"X-Personalbot": "1"})
        with urllib.request.urlopen(req, timeout=5) as response:
            return json.load(response)["result"]

    try:
        tid = api("state")["active"]
        api("settings", provider="自定义", base=base, model="fixture", key=Model.secret)
        api("attach", topic=tid, root=str(project))
        for question in ("请记住：简短", "项目说明"):
            api("chat", topic=tid, text=question)
            wait(lambda: api("state", topic=tid)["turns"][-1]["status"] == "done")
        old = api("state", topic=tid)
        api("quit")
        wait(lambda: not address.exists())
        upgraded = tmp / "upgraded"
        shutil.copytree(data, upgraded)
        os.environ["LOCALAPPDATA"] = str(upgraded)
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
        from storage import archive_topic, db, initialize, move_topic, reference_root, set_access, state
        from project import Notice
        from provider import probe
        initialize()
        s = state(tid)
        assert s["settings"] == old["settings"] and s["prefs"] == old["prefs"]
        assert probe(s["settings"]) == "工具调用往返成功"
        assert len(s["turns"]) == 2
        assert all(all(v[k] == oldturn[k] for k in oldturn) for v, oldturn in zip(s["turns"], old["turns"]))
        turn = s["turns"][-1]
        assert "README.md#L1" in turn["evidence"], turn["evidence"]
        assert turn["source_root"] == str(project), (turn["source_root"], str(project))
        other = tmp / "other"
        other.mkdir()
        with db() as c:
            assert reference_root(c, tid, turn["id"], "README.md", 1) == str(project)
            set_access(c, tid, "write")
            move_topic(c, tid, str(other))
            try:
                reference_root(c, tid, turn["id"], "README.md", 1)
            except Notice:
                pass
            else:
                raise AssertionError("source escaped its workspace")
            replacement = archive_topic(c, tid, True)
            assert replacement != tid
        initialize()
        assert state()["active"] == replacement
        with db() as c:
            archive_topic(c, tid, False)
        initialize()
        newest = state()
        t = next(t for t in newest["topics"] if t["id"] == tid)
        assert newest["active"] == tid and t["root"] == str(other) and t["access"] == "read"
        assert newest["turns"] == s["turns"] and t["epoch"] == 4
        print("PASS genuine v1 release -> v2 copied test DB: history, source provenance, settings, credential, preferences, archive/restore and reopen")
    finally:
        if address.exists():
            api("quit")
            wait(lambda: not address.exists())
        proc.wait(timeout=5)
        credential = "Personalbot/" + hashlib.sha256(base.encode()).hexdigest()
        ctypes.windll.advapi32.CredDeleteW(ctypes.c_wchar_p(credential), 1, 0)
        model.shutdown()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as directory:
        exercise(Path(directory), sys.argv[1])

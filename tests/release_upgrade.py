"""Exercise two distinct Windows releases against the same disposable user data.

Usage: python tests/release_upgrade.py <original-v1.zip> <new-v2.zip>
Uses Chrome and the existing loopback-only scripted model. No cloud keys needed.
"""
import argparse
from contextlib import contextmanager
import ctypes
import hashlib
from http.server import ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import tempfile
import threading
import urllib.request
from zipfile import ZipFile

from browser_flow import Model, wait


V1_HASH = "caa9efc9a690874e175573868605d7ca7209c2b65201d3315cabcb00cb85ce03"
V2_HASH = "d2fd6dc118a79eee664d141649fb8d800bad8c48748876b8031412350268c744"


def digest(path):
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


@contextmanager
def release(archive, install, data, browser=None):
    from local_session import api_headers
    with ZipFile(archive) as files:
        files.extractall(install)
    address = data / "Personalbot/instance.txt"
    assert not address.exists()
    executable = install / "Personalbot/Personalbot.exe"
    env = dict(os.environ, LOCALAPPDATA=str(data), PYTHONPATH="invalid", PYTHONHOME="invalid",
               PATH=str(Path(os.environ["SystemRoot"]) / "System32"))
    args=[str(executable)]
    if browser:
        env["BROWSER"]=browser
    else:
        args.append("--no-browser")
    subprocess.run(args, cwd=install, env=env, check=True, timeout=15)
    url = wait(lambda: address.read_text(encoding="utf-8").strip())
    assert url.startswith("http://127.0.0.1:")
    headers = api_headers(url,address.parent) if (install/"Personalbot/app/ui_auth.py").exists() else {"X-Personalbot":"1"}

    def api(name, **args):
        req = urllib.request.Request(url + "/api/" + name, data=json.dumps(args).encode(),
                                     headers=headers)
        with urllib.request.urlopen(req, timeout=20) as response:
            return json.load(response)["result"]

    try:
        yield api, url
    finally:
        api("quit")
        wait(lambda: not address.exists())


def completed(api, tid, count):
    def observe():
        turns = api("state", topic=tid)["turns"]
        return turns if len(turns) == count and turns[-1]["status"] != "running" else None

    turns = wait(observe)
    assert turns[-1]["status"] == "done", turns[-1]
    return turns


def inspect_browser(url, profile):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    run = subprocess.run([
        str(chrome), "--headless=new", "--disable-gpu", "--disable-extensions", "--no-first-run",
        "--disable-background-networking", "--user-data-dir=" + str(profile),
        "--virtual-time-budget=4000", "--dump-dom", url,
    ], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30, check=True)
    dom = run.stdout.decode("utf-8")
    assert "README.md:1" in dom and "已保存全局偏好" in dom, "history or citation absent from DOM"


def exercise(old, new, root):
    old_hash = digest(old)
    assert old_hash in (V1_HASH,V2_HASH), "supply a verified V1 or V2 baseline package"
    new_hash = digest(new)
    assert new_hash != old_hash, "two distinct packages are required"
    data = root / "private-app-data"
    project = root / "旧项目"
    project.mkdir()
    (project / "README.md").write_text("sample release upgrade fixture", encoding="utf-8")
    model = ThreadingHTTPServer(("127.0.0.1", 0), Model)
    worker = threading.Thread(target=model.serve_forever, daemon=True)
    worker.start()
    base = f"http://127.0.0.1:{model.server_port}" + Model.route
    try:
        with release(old, root / "old", data) as (api, url):
            api("settings", provider="自定义", model="fixture", base=base, key=Model.secret)
            independent = api("state")["active"]
            tid = api("new", root=str(project))
            api("chat", topic=tid, text="这个项目是做什么的")
            completed(api, tid, 1)
            api("chat", topic=tid, text="请记住：回答用中文")
            completed(api, tid, 2)
            before = api("state", topic=tid)
            assert before["turns"][0]["evidence"] == ["README.md#L1"]
            assert before["prefs"][0]["text"] == "回答用中文"
            inspect_browser(url, root / "old-chrome")
        print("PASS previous EXE created independent and project topics, cited history, preference and credential", flush=True)
        with release(new, root / "new", data) as (api, url):
            after = api("state", topic=tid)
            assert after["settings"] == before["settings"]
            assert after["prefs"] == before["prefs"]
            assert {row["id"] for row in after["topics"]} == {tid, independent}
            for previous, current in zip(before["topics"], after["topics"], strict=True):
                assert all(current[k] == v for k, v in previous.items()), (current, previous)
                assert current["access"] == "read" and not current["archived"]
            expected_root = next(t["root"] for t in before["topics"] if t["id"] == tid)
            assert project.samefile(expected_root)
            for previous, current in zip(before["turns"], after["turns"], strict=True):
                assert all(current[k] == v for k, v in previous.items()), (current, previous)
                assert current["source_root"] == expected_root
            preview = api("preview", topic=tid, turn=after["turns"][0]["id"], path="README.md", line=1)
            assert preview["lines"] == ["sample release upgrade fixture"]
            assert api("test") == "工具调用往返成功"
            if (root/"new/Personalbot/app/ui_auth.py").exists():
                from local_session import browser_url
                url=browser_url(url,data/"Personalbot")
            inspect_browser(url, root / "new-chrome")
        for path in (data / "Personalbot").glob("personalbot.db*"):
            assert Model.secret.encode() not in path.read_bytes()
        print("PASS upgraded EXE preserved topics, full turns, source identity and preview, preferences and configuration")
        print("PASS previous test credential still works; history visible in both Chrome sessions")
        print("Upgraded archive SHA256", new_hash)
    finally:
        name = "Personalbot/" + hashlib.sha256(base.encode()).hexdigest()
        ctypes.windll.advapi32.CredDeleteW(ctypes.c_wchar_p(name), 1, 0)
        model.shutdown()
        model.server_close()
        worker.join()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("v1", type=Path)
    parser.add_argument("v2", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="pb-release-upgrade-") as temp:
        exercise(args.v1.resolve(), args.v2.resolve(), Path(temp))

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.request import Request, urlopen
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = "Personalbot-v3-Windows-x64.zip"


def test_release(tmp, apps_release=False, v4_preview=False, chat_release=False, weixin_release=False, memory_release=False, workbench_release=False):
    if sys.version_info[:2] != (3,12) or importlib.util.find_spec("nanobot"):
        raise RuntimeError("Run with official CPython 3.12 without the nanobot package.")
    src = tmp/"source"
    src.mkdir()
    for folder in ("app","packaging"):
        shutil.copytree(ROOT/folder,src/folder,ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
    for name in ("README.md","LICENSE"):
        shutil.copy2(ROOT/name,src/name)
    assert not (src.parent/"nanobot").exists()
    env = dict(os.environ,LOCALAPPDATA=str(tmp/"user"),PYTHONPATH="unavailable",PYTHONHOME="unavailable")
    flags = ["--apps-release"] if apps_release else []
    archive_name = "Personalbot-v3-apps-Windows-x64.zip" if apps_release else ARCHIVE
    if v4_preview:
        flags = ["--v4-preview"]
        archive_name = "Personalbot-Windows-x64.zip"
    if chat_release:
        flags = ["--chat-release"]
        archive_name = "Personalbot-chat-Windows-x64.zip"
    if weixin_release:
        flags = ["--weixin-release"]
        archive_name = "Personalbot-weixin-Windows-x64.zip"
    if memory_release:
        flags = ['--memory-release']
        archive_name = 'Personalbot-memory-Windows-x64.zip'
    if workbench_release:
        flags = ['--workbench-release']
        archive_name = 'Personalbot-workbench-Windows-x64.zip'
    subprocess.run([sys.executable,"-I","-S",str(src/"packaging/build.py"),*flags],cwd=src,env=env,check=True)
    with ZipFile(src/"dist"/archive_name) as z:
        assert not z.testzip()
        names = z.namelist()
        assert all(n.startswith("Personalbot/") for n in names)
        assert any(n.endswith("nanobot-LICENSE.txt") for n in names)
        assert not any(n.endswith((".db",".db-wal",".env",".pyc")) or "/site-packages/" in n for n in names)
        z.extractall(tmp/"unpacked")
    install = tmp/"unpacked/Personalbot"
    runtime = install/"runtime/pythonw.exe"
    env["PATH"] = os.environ["SystemRoot"]+"/System32"
    marker = tmp/"runtime-check.json"
    probe = "import sys,json,importlib.util,pathlib;pathlib.Path(sys.argv[1]).write_text(json.dumps([sys.path,importlib.util.find_spec('nanobot') is None]))"
    subprocess.run([str(runtime),"-c",probe,str(marker)],cwd=tmp,env=env,check=True)
    if chat_release or weixin_release:
        subprocess.run([str(runtime),"-c","import channel_protocols as p; assert p.qr_matrix('release')"],
                       cwd=tmp,env=env,check=True)
    paths, absent = json.loads(marker.read_text())
    assert absent and all(Path(p).is_relative_to(install) for p in paths)
    print("Standalone runtime: nanobot absent; all import paths inside extracted archive.",flush=True)
    subprocess.run([str(install/"Personalbot.exe"),"--no-browser"],cwd=tmp,env=env,check=True)
    address = Path(env["LOCALAPPDATA"])/"Personalbot/instance.txt"
    for _ in range(120):
        if address.exists():
            break
        time.sleep(.1)
    url = address.read_text()
    sys.path.insert(0,str(ROOT/"tests"))
    from local_session import api_headers
    headers = api_headers(url,address.parent)
    def api(name, payload):
        req = Request(url+"/api/"+name,json.dumps(payload).encode(),headers)
        return json.load(urlopen(req,timeout=10))["result"]
    try:
        html = urlopen(url,timeout=8).read().decode()
        import re
        for asset in re.findall(r'(?:src|href)="(/[^"]+)"',html):
            assert urlopen(url+asset,timeout=5).read()
        if weixin_release:
            assert 'id="scanWeixin"' in html and 'id="scanFeishu"' not in html and 'schedulePanel' not in html
            assert api("channel_state",{}) == dict(accounts=[],peers=[],paired=[],failed=[])
        state = api("state",{})
        tid = state["active"]
        if memory_release:
            assert api("memory_list",{"topic":tid})["names"][:3]==["SOUL.md","USER.md","MEMORY.md"]
        assert api("skills_list",{"topic":tid}) == []
        assert api("ext_state",{"topic":tid})["items"] == []
        assert any(p["name"] == "microsoft-learn" for p in api("ext_mcp_catalog",{})["presets"])
        assert any(p["name"] == "python" for p in api("ext_cli_catalog",{"topic":tid})["apps"])
        assert api("web_config",{})["provider"]=="bing"
        print("EXE booted; all static assets, new database, skill/MCP library and web settings opened.",flush=True)
    finally:
        api("quit",{})
        for _ in range(80):
            if not address.exists():
                break
            time.sleep(.1)
    target = ROOT/"dist"/archive_name
    with tempfile.NamedTemporaryFile(dir=target.parent,delete=False) as output:
        with (src/"dist"/archive_name).open("rb") as input_file:
            shutil.copyfileobj(input_file,output)
        staged = Path(output.name)
    staged.replace(target)
    print(target.name, target.stat().st_size, hashlib.sha256(target.read_bytes()).hexdigest())


if __name__=="__main__":
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        test_release(Path(folder), "--apps-release" in sys.argv[1:], "--v4-preview" in sys.argv[1:], "--chat-release" in sys.argv[1:], "--weixin-release" in sys.argv[1:], "--memory-release" in sys.argv[1:], "--workbench-release" in sys.argv[1:])


"""Enforce the same browser login on dynamic requests in source and packaged servers."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from local_session import browser_url
import provider
import ui_auth


def request(url, route, payload, session="", origin=None):
    headers = {"Content-Type":"application/json","X-Personalbot":"1","X-Personalbot-Session":session}
    if origin is not None:
        headers["Origin"] = origin
    req = Request(url+"/api/"+route,json.dumps(payload).encode(),headers)
    try:
        with urlopen(req,timeout=4) as res:
            return res.status,json.load(res)["result"]
    except HTTPError as err:
        code = err.code
        err.close()
        return code,None


def exercise(path):
    cmd = [sys.executable, str(Path(__file__).resolve().parents[1]/"app/server.py"), "--no-browser"]
    env = dict(os.environ,LOCALAPPDATA=str(path))
    profile = path/"Personalbot"
    address = profile/"instance.txt"
    proc = subprocess.Popen(cmd,env=env)
    url, token = None,None
    try:
        for _ in range(100):
            if address.is_file():
                break
            time.sleep(.1)
        url = address.read_text()
        assert "#" not in url
        with urlopen(url,timeout=3) as response:
            assert b"Personalbot" in response.read()
            assert response.headers.get("Set-Cookie") is None
        for route in ("state", "approval", "chat", "quit"):
            assert request(url,route,{})[0] == 403
        assert request(url,"session",{"ticket":"invalid"})[0] == 400
        launch = browser_url(url,profile)
        ticket = urlsplit(launch).fragment.removeprefix("open=")
        assert request(url,"session",{"ticket":ticket},origin="http://127.0.0.1:1")[0] == 403
        ok, token = request(url,"session",{"ticket":ticket})
        assert ok == 200 and len(token) == 43
        assert request(url,"session",{"ticket":ticket})[0] == 400
        assert request(url,"state",{},token,origin="http://127.0.0.1:1")[0] == 403
        assert request(url,"state",{},token)[0] == 200
        subprocess.run(cmd,env=env,check=True,timeout=10)
        assert address.read_text() == url
        from local_session import api_headers
        second=api_headers(url,profile)["X-Personalbot-Session"]
        assert second != token and request(url,"state",{},second)[0] == 200
        print("Launch and second launch, single-use ticket, separate tab tokens, read/write/quit denial, foreign origin denial passed")
    finally:
        if token:
            request(url,"quit",{},token)
        else:
            proc.terminate()
        proc.wait(timeout=10)
    assert not address.exists() and not provider.key(ui_auth.vault_name(profile))
    print("Shutdown clears instance record from Windows Credential Manager")


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        exercise(Path(tmp))

"""Use the Windows-side launcher capability of the temporary profile under test."""
import json
from pathlib import Path
import sys
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
from ui_auth import local_browser_url


def browser_url(base, profile_folder):
    return local_browser_url(profile_folder, base)


def api_headers(base, profile_folder):
    ticket = urlsplit(browser_url(base, profile_folder)).fragment.removeprefix("open=")
    common = {"X-Personalbot":"1","Content-Type":"application/json"}
    req = Request(base.rstrip("/")+"/api/session",json.dumps({"ticket":ticket}).encode(),common)
    with urlopen(req,timeout=8) as response:
        token = json.load(response)["result"]
    return {**common,"X-Personalbot-Session":token}

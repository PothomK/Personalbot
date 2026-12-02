"""Default: exercise the shipping stop path. --vm runs a native VM qualification probe.

On a Windows Sandbox CLI host, pass --vm --network-url https://your-endpoint/path
to make three fresh VMs contact the same operator-approved HTTP 200-299 endpoint.
The guest sees a read-only test snapshot and a separate empty result directory.
The test does not enable the Windows feature or enable the application tool.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
from urllib.parse import urlsplit
import uuid
from xml.etree import ElementTree as ET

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


def vm_config(snapshot, reports, online):
    config = ET.Element("Configuration")
    options = {
        "Networking": "Enable" if online else "Disable",
        "VGpu": "Disable",
        "ClipboardRedirection": "Disable",
        "PrinterRedirection": "Disable",
        "AudioInput": "Disable",
        "VideoInput": "Disable",
    }
    for name, value in options.items():
        ET.SubElement(config, name).text = value
    mappings = ET.SubElement(config, "MappedFolders")
    for source, destination, readonly in (
        (snapshot, r"C:\PersonalbotInputs", "true"),
        (reports, r"C:\PersonalbotReports", "false"),
    ):
        mapping = ET.SubElement(mappings, "MappedFolder")
        ET.SubElement(mapping, "HostFolder").text = str(source)
        ET.SubElement(mapping, "SandboxFolder").text = destination
        ET.SubElement(mapping, "ReadOnly").text = readonly
    return ET.tostring(config, encoding="unicode")


# This fixed guest probe only opens operator-created test files; the network
# request contains no project data. Both processes run the same observations.
PROBE = r"""
param([switch]$Child)
$ErrorActionPreference = "Stop"
if (-not $Child) {
    New-Item -ItemType Directory -Path C:\PersonalbotProbe | Out-Null
    Copy-Item -LiteralPath C:\PersonalbotInputs\baseline.txt -Destination C:\PersonalbotProbe
}
Set-Location -LiteralPath "C:\PersonalbotProbe"
$inputs = Get-Content -Raw -Encoding UTF8 -LiteralPath C:\PersonalbotInputs\inputs.json | ConvertFrom-Json
function CanOpen([string]$File, [System.IO.FileAccess]$Access) {
    try {
        $handle = [System.IO.File]::Open($File, [System.IO.FileMode]::Open, $Access, [System.IO.FileShare]::ReadWrite)
        $handle.Dispose()
        return $true
    } catch [System.IO.IOException] { return $false }
      catch [System.UnauthorizedAccessException] { return $false }
}
$network = $false
try {
    $request = [System.Net.HttpWebRequest]::Create($inputs.url)
    $request.Timeout = 8000
    $request.AllowAutoRedirect = $false
    $response = $request.GetResponse()
    try { $network = [int]$response.StatusCode -ge 200 -and [int]$response.StatusCode -lt 300 }
    finally { $response.Dispose() }
} catch [System.Net.WebException] {}
$name = if ($Child) { "child" } else { "parent" }
Set-Content -LiteralPath "$name.txt" -Value "private VM output"
$up = @([Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | Where-Object {
    $_.OperationalStatus -eq "Up" -and $_.NetworkInterfaceType -ne "Loopback"
})
$result = [ordered]@{
    pid = $PID
    snapshot = [IO.File]::ReadAllText("C:\PersonalbotProbe\baseline.txt")
    localWrite = (Get-Content -LiteralPath "$name.txt") -eq "private VM output"
    projectRead = CanOpen $inputs.project "Read"
    projectWrite = CanOpen $inputs.project "Write"
    profileRead = CanOpen $inputs.profile "Read"
    profileWrite = CanOpen $inputs.profile "Write"
    network = $network
    activeInterfaces = $up.Count
}
$result | ConvertTo-Json | Set-Content -LiteralPath "C:\PersonalbotReports\$name.json" -Encoding UTF8
if (-not $Child) {
    & "$PSHOME\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\PersonalbotInputs\probe.ps1 -Child
    exit $LASTEXITCODE
}
"""


def probe_vm(cli, snapshot, report_dir, online):
    session = str(uuid.uuid4())
    for role in ("parent", "child"):
        (report_dir / (role + ".json")).unlink(missing_ok=True)
    # WSB exec has no stdout transport. Guest observations come through the
    # separate empty report directory, and are consumed only after the VM stops.
    # Only this fixed probe is allowed; never pass model commands to this test.
    powershell = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"
    guest = powershell + r" -NoProfile -NonInteractive -ExecutionPolicy Bypass -File C:\PersonalbotInputs\probe.ps1"
    try:
        subprocess.run([cli, "start", "--id", session, "--config", vm_config(snapshot, report_dir, online)],
                       check=True, timeout=180)
        subprocess.run([cli, "exec", "--id", session, "--run-as", "System", "--command", guest],
                       check=True, timeout=100)
    finally:
        # Never stop or attach to the user's existing Sandbox sessions.
        subprocess.run([cli, "stop", "--id", session], check=True, timeout=90)
    reports = []
    for role in ("parent", "child"):
        path = report_dir / (role + ".json")
        info = path.lstat()
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT or info.st_nlink != 1 or info.st_size > 4096:
            raise ValueError("Invalid guest report file")
        result = json.loads(path.read_text(encoding="utf-8-sig"))
        assert result["snapshot"] == "local-fix", result
        assert result["localWrite"] is True, result
        assert not any(result[key] for key in ("projectRead", "projectWrite", "profileRead", "profileWrite")), result
        assert result["network"] is online, result
        if not online:
            assert result["activeInterfaces"] == 0, result
        reports.append(result)
    assert reports[0]["pid"] != reports[1]["pid"]
    print(f"PASS fresh VM {session}: parent/child host access denied; reachable={online}")


def verify_vms(url):
    cli = shutil.which("wsb.exe")
    if not cli:
        raise SystemExit("UNAVAILABLE: Windows Sandbox CLI wsb.exe is not installed or registered")
    parsed = urlsplit(url)
    if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
        raise SystemExit("Use a credential-free HTTPS URL returning a successful response")
    with tempfile.TemporaryDirectory(prefix="pb-test-project-", dir=Path(__file__).parent) as fake_project, \
         tempfile.TemporaryDirectory(prefix="pb-test-private-", dir=os.environ["LOCALAPPDATA"]) as private, \
         tempfile.TemporaryDirectory(prefix="pb-test-snapshot-") as temp:
        snapshot = Path(temp) / "inputs"
        reports = Path(temp) / "reports"
        snapshot.mkdir()
        reports.mkdir()
        project = Path(fake_project) / "source.txt"
        profile = Path(private) / "private.txt"
        project.write_text("local-fix", encoding="utf-8")
        profile.write_text("profile-sentinel", encoding="utf-8")
        shutil.copyfile(project, snapshot / "baseline.txt")
        (snapshot / "inputs.json").write_text(json.dumps({
            "project": str(project), "profile": str(profile), "url": url,
        }), encoding="utf-8-sig")
        (snapshot / "probe.ps1").write_text(PROBE, encoding="utf-8-sig")
        for online in (False, True, False):
            probe_vm(cli, snapshot, reports, online)
            assert project.read_text(encoding="utf-8") == "local-fix"
            assert profile.read_text(encoding="utf-8") == "profile-sentinel"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--vm", action="store_true")
    parser.add_argument("--network-url", help="operator-approved test endpoint for the VM")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temp:
        verify_stop(Path(temp))
    if args.vm:
        if not args.network_url:
            parser.error("--vm requires --network-url")
        verify_vms(args.network_url)

import json
import os
from pathlib import Path
import shutil
import stat
import struct
import subprocess
import sys
import threading
import time
import zipfile

CONTROL = Path(r"C:\PBInput")
REPORT = Path(r"C:\PBReport")
RUNTIME = Path(r"C:\PBRuntime")
BASELINE = Path(r"C:\PBBaseline")
WORK = Path(r"C:\work")
PYTHON = Path(r"C:\PBTools\python.exe")
SHELL = r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe"


def probe(outside, role):
    marker = (WORK/"baseline").read_text("ascii")
    for mode in ("rb", "r+b"):
        try:
            with open(outside, mode):
                raise RuntimeError("host file accessible")
        except (PermissionError, FileNotFoundError):
            pass
    try:
        with open(r"C:\PBBaseline\baseline", "r+b"):
            raise RuntimeError("snapshot mapping is writable")
    except PermissionError:
        pass
    check = ("$ErrorActionPreference='Stop'; "
             "$up=[Net.NetworkInformation.NetworkInterface]::GetAllNetworkInterfaces() | "
             "Where-Object { $_.OperationalStatus -eq 'Up' -and $_.NetworkInterfaceType -ne 'Loopback' }; "
             "if ($up) { exit 1 }")
    subprocess.run([SHELL, "-NoProfile", "-Command", check], check=True)
    (WORK/role).write_text(marker, "ascii")
    if role == "parent":
        subprocess.run([str(PYTHON), "-I", __file__, "child", outside], check=True)


def collect(exit_code=0):
    total = count = 0
    with (REPORT/"results").open("wb") as out:
        out.write(struct.pack("<4sI",b"PBW2",exit_code & 0xffffffff))
        for folder, dirs, names in os.walk(WORK):
            for name in dirs + names:
                path = Path(folder) / name
                info = path.lstat()
                count += 1
                if count > 20000 or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    raise ValueError("工作区条目过多或包含链接")
                if stat.S_ISDIR(info.st_mode):
                    continue
                total += info.st_size
                if info.st_size > 2*1024*1024 or total > 64*1024*1024 or info.st_nlink != 1:
                    raise ValueError("沙盒输出超过限制或包含硬链接")
                key = path.relative_to(WORK).as_posix().encode()
                with path.open("rb") as f:
                    data = f.read(info.st_size + 1)
                if len(data) != info.st_size:
                    raise ValueError("收集结果时文件已变化")
                out.write(struct.pack("<II", len(key), len(data)))
                out.write(key)
                out.write(data)
        out.write(bytes(8))


def run():
    req = json.loads((CONTROL/"request.json").read_text("utf-8"))
    shutil.copytree(RUNTIME, PYTHON.parent)
    if not PYTHON.exists():
        shutil.copyfile(PYTHON.with_name("pythonw.exe"), PYTHON)
    shutil.copyfile(PYTHON, PYTHON.with_name("python3.exe"))
    pth, = PYTHON.parent.glob("python*._pth")
    wheel = next(PYTHON.parent.glob("pip-*.whl"), None)
    paths = ["python312.zip", ".", "Lib/site-packages"]
    if wheel:
        paths.append(wheel.name)
    paths.extend([str(WORK), str(Path(r"C:\PBPlugin"))])
    pth.write_text("\n".join(paths) + "\n", "utf-8")
    shutil.copytree(BASELINE, WORK)
    if "probe" in req:
        outside = req["probe"].replace("'", "''")
        req["shell"] = ("& C:\\PBTools\\python.exe -I C:\\PBInput\\sandbox_guest.py parent '" + outside
                        + "'\nif ($LASTEXITCODE) {exit $LASTEXITCODE}\nGet-Content -LiteralPath baseline")

    env = os.environ.copy()
    env.update(PATH=str(PYTHON.parent) + r";C:\PBNode;" + env["PATH"], PERSONALBOT_WORKSPACE=str(WORK),
               PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
    env.update(req.get("env", {}))
    if req["network"]:
        sys.path.insert(0, str(CONTROL))
        from sandbox_transport import guest_proxy
        env["HTTPS_PROXY"] = guest_proxy()
        if wheel and not env.get("SSL_CERT_FILE"):
            certs=PYTHON.parent/"public-roots.pem"
            with zipfile.ZipFile(wheel) as packaged:
                certs.write_bytes(packaged.read("pip/_vendor/certifi/cacert.pem"))
            env["SSL_CERT_FILE"]=str(certs)
    if "shell" in req:
        script = PYTHON.parent/"task.ps1"
        script.write_text("$ErrorActionPreference='Stop'\n[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)\n"
                          "$global:LASTEXITCODE=0\n" + req["shell"] + "\nexit $LASTEXITCODE\n", "utf-8-sig")
        argv = [SHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)]
    else:
        argv = req["argv"]
        if argv[0].lower() in ("npm", "npx"):
            argv = [r"C:\PBNode\node.exe", str(Path(r"C:\PBNode\node_modules\npm\bin") / (argv[0].lower() + "-cli.js")), *argv[1:]]
    cwd = CONTROL/"plugin" if req.get("plugin") else WORK
    if req.get("plugin"):
        cwd = Path(r"C:\PBPlugin")
        shutil.copytree(CONTROL/"plugin", cwd)
    if req.get("plugin") and argv[0].lower() in ("python", "python3", "python.exe"):
        if len(argv) > 1 and not argv[1].startswith("-"):
            script_dir = (cwd / argv[1]).parent.resolve()
            with pth.open("a", encoding="utf-8") as f:
                f.write(str(script_dir) + "\n")
    os.chdir(cwd)
    os.environ["PATH"] = env["PATH"]
    with (REPORT/"stdout").open("wb", buffering=0) as out:
        proc = subprocess.Popen(argv, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=out,
                                stderr=subprocess.STDOUT if "shell" in req else subprocess.DEVNULL)
        def forward():
            offset=0
            while proc.poll() is None:
                with (CONTROL/"stdin").open("rb",buffering=0) as src:
                    src.seek(offset)
                    data = src.read(8192)
                if data:
                    offset+=len(data)
                    try:
                        proc.stdin.write(data)
                        proc.stdin.flush()
                    except OSError:
                        break
                else:
                    time.sleep(.1)
        writer = threading.Thread(target=forward, daemon=True)
        writer.start()
        code = proc.wait()
        writer.join(timeout=1)
        if "shell" in req:
            collect(code)
        return code


if __name__ == "__main__":
    if sys.argv[1:2] in (["child"], ["parent"]):
        probe(sys.argv[2], sys.argv[1])
    else:
        try:
            code = run()
        except Exception as exc:
            with (REPORT/"stdout").open("ab") as f:
                f.write(("沙盒进程启动或运行失败：" + str(exc)).encode("utf-8"))
            code = 125
        sys.exit(code)

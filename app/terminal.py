import atexit
import codecs
import contextlib
import contextvars
import ctypes
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
import secrets
import struct
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from xml.etree import ElementTree as ET

from project import Notice
from storage import DATA
from workspace import MAX_FILE, pinned_directory, relative, root_identity

GUEST_BRIDGE = r"C:\PBRuntime\pythonw.exe -I C:\PBInput\sandbox_guest.py"
BACKEND = "windows-sandbox-v1"
guard = threading.RLock()
session = contextvars.ContextVar("terminal_run", default=None)
live = {}
vm_lock = threading.Lock()
probe_lock = threading.Lock()
state = {"state": "unchecked", "reason": "", "setup_action": None, "id": "", "tools": "Windows PowerShell · Python"}


def config(root=None):
    with guard:
        return dict(state, previously_verified=(DATA / BACKEND).is_file())


def unavailable(reason, setup_action=None):
    with guard:
        state.update(state="failed", id="", reason=reason, setup_action=setup_action)
    return Notice(reason)


def launcher():
    local = ctypes.create_unicode_buffer(32768)
    if ctypes.windll.shell32.SHGetFolderPathW(None, 0x1c, None, 0, local) != 0:
        raise unavailable("无法定位 Windows 应用执行别名目录。")
    for path in (Path(os.environ["SystemRoot"]) / "System32/wsb.exe",
                 Path(local.value) / "Microsoft/WindowsApps/wsb.exe"):
        try:
            available=path.is_file()
        except OSError as exc:
            if path.parent.name=="WindowsApps":
                raise unavailable("当前 Windows 用户无法访问沙盒命令接口。请在当前用户的 Windows 沙盒客户端完成更新后复检。","client") from exc
            continue
        if available:
            return str(path)
    if sys.getwindowsversion().build < 26100:
        raise unavailable("此系统版本缺少所需的沙盒命令接口。运行本地工具需要支持 Windows 沙盒的 Windows 11 24H2 或更高版本。")
    if (Path(os.environ["SystemRoot"]) / "System32/WindowsSandbox.exe").is_file():
        raise unavailable("检测到沙盒客户端，但缺少命令接口 wsb.exe。请打开 Windows 沙盒，等待系统更新客户端。若系统提示功能未启用，请先在 Windows 功能中勾选「Windows 沙盒」。更新完成后保存沙盒中的文件、关闭沙盒窗口，再点「复检」。若更新失败，请检查 Microsoft Store 的下载和更新。", "client")
    raise unavailable("未找到 Windows 沙盒。请在 Windows 功能中勾选「Windows 沙盒」，按系统提示重启后返回复检。若列表没有此项，请检查系统版本是否支持 Windows 沙盒，以及虚拟化是否已启用。", "features")


def invoke(*args, timeout=120):
    try:
        p = subprocess.run([launcher(), *args], capture_output=True, timeout=timeout,
                           creationflags=subprocess.CREATE_NO_WINDOW)
    except subprocess.TimeoutExpired as exc:
        raise unavailable("Windows 沙盒操作超时。请确认其他沙盒已关闭。") from exc
    except OSError as exc:
        raise unavailable("Windows 沙盒启动失败：" + str(exc)) from exc
    if p.returncode:
        if args[0] == "start" and p.returncode & 0xffffffff == 0x800401F6:
            raise unavailable("Windows 沙盒已有实例占用（0x800401F6）。请先保存沙盒内要保留的文件，关闭已打开的 Windows 沙盒窗口，然后复检。")
        output = p.stderr or p.stdout
        try:
            detail = output.decode("utf-8")
        except UnicodeDecodeError:
            detail = output.decode("mbcs", "replace")
        detail = detail.strip()[-400:]
        raise unavailable(f"Windows 沙盒 {args[0]} 失败（{p.returncode}）。{detail}")


def open_features():
    if config()["state"] != "failed":
        raise Notice("隔离检测失败后可打开 Windows 功能设置。")
    try:
        subprocess.Popen([str(Path(os.environ["SystemRoot"])/"System32/OptionalFeatures.exe")])
    except OSError as exc:
        raise Notice("请从开始菜单搜索「启用或关闭 Windows 功能」。") from exc
    return True


def open_client():
    status = config()
    if status["state"] != "failed" or status["setup_action"] != "client":
        raise Notice("请先检查沙盒设置。")
    try:
        subprocess.Popen([str(Path(os.environ["SystemRoot"]) / "System32/WindowsSandbox.exe")])
    except OSError as exc:
        raise Notice("无法打开 Windows 沙盒，请从开始菜单打开并按系统提示操作。") from exc
    return True


def require_ready():
    status = qualify()
    if status["state"] != "passed":
        raise Notice("已停止本次本地执行。" + status["reason"] + " 可返回对话查看沙盒设置并复检。")


def require_available():
    if session.get() is None:
        raise Notice("缺少隔离任务上下文，已停止执行。")
    require_ready()


def ps_arg(value):
    return "'" + "".join(char*2 if char in "'‘’‚‛" else char for char in value) + "'"


def ps_command(argv):
    return "& " + " ".join(map(ps_arg, argv))


def pip_install(target, package):
    dest = ps_arg(target)
    return ("New-Item -ItemType Directory -Force -Path " + dest + " | Out-Null\n"
            + "Copy-Item -Path C:\\PBRuntime\\* -Destination " + dest + " -Recurse -Force\n"
            + "Copy-Item C:\\PBTools\\python312._pth -Destination " + dest + " -Force\n"
            + ps_command([target + r"\python.exe", "-m", "pip", "install", "--no-warn-script-location",
                          "--disable-pip-version-check", "--no-input", "--", package]))


class Job:
    def __init__(self, root, tid, progress=None):
        self.root, self.tid, self.progress = root, tid, progress
        self.id = uuid.uuid4().hex
        self.vm = str(uuid.uuid4())
        self.image_id = BACKEND
        self.started = time.time()
        self.scope = self.preview = self.process = None
        self.cancelled = threading.Event()
        self.output = ""
        self.preview_lock = threading.Lock()

    def check(self):
        if self.cancelled.is_set():
            raise Notice("已停止本次终端任务。")

    def emit(self, **fields):
        if self.progress:
            self.progress(**fields)

    def stop(self):
        self.cancelled.set()

    def input(self, value):
        if not isinstance(value, str) or len(value.encode()) > 8192 or not self.process:
            raise Notice("进程未运行或输入超过 8192 字节。")
        self.process.stdin.write((value + "\n").encode())
        os.fsync(self.process.stdin.fileno())


@contextlib.contextmanager
def context(root, tid, progress=None):
    job = Job(root, tid, progress)
    token = session.set(job)
    try:
        yield job
    finally:
        session.reset(token)


def configuration(mappings):
    config = ET.Element("Configuration")
    for name in ("Networking", "VGpu", "AudioInput", "VideoInput", "PrinterRedirection", "ClipboardRedirection"):
        ET.SubElement(config, name).text = "Disable"
    folders = ET.SubElement(config, "MappedFolders")
    for path, guest, writable in mappings:
        folder = ET.SubElement(folders, "MappedFolder")
        ET.SubElement(folder, "HostFolder").text = str(path.resolve(strict=True))
        ET.SubElement(folder, "SandboxFolder").text = guest
        ET.SubElement(folder, "ReadOnly").text = "false" if writable else "true"
    return ET.tostring(config, encoding="unicode")


def runtime(temp):
    here = Path(__file__).resolve().parents[1]
    bundled = here / "runtime"
    if (bundled / "python.exe").is_file():
        return bundled
    for filename in ("Personalbot-workbench-Windows-x64.zip","Personalbot-Windows-x64.zip"):
        archive = here / "dist" / filename
        if not archive.is_file():
            continue
        dest = temp / "runtime"
        dest.mkdir()
        with zipfile.ZipFile(archive) as z:
            for name in z.namelist():
                prefix = "Personalbot/runtime/"
                if name.startswith(prefix):
                    leaf = relative(name[len(prefix):])
                    if "/" in leaf:
                        raise Notice("随包 Python 目录格式无效。")
                    (dest/leaf).write_bytes(z.read(name))
        if (dest / "python.exe").is_file():
            return dest
        raise Notice("发行包缺少 Python 可执行文件，请重新构建或解压工作台。")
    raise Notice("缺少随包 Python 运行时，请重新完整解压 Personalbot。")


def guest_exec(job, script):
    return [launcher(), "exec", "--id", job.vm, "--run-as", "System", "--command", script]


class Output:
    def __init__(self, stream, process, job):
        self.stream, self.process, self.job = stream, process, job

    def readline(self, limit):
        data = bytearray()
        while len(data) < limit:
            self.job.check()
            part = self.stream.readline(limit-len(data))
            data.extend(part)
            if part.endswith(b"\n") or (not part and self.process.poll() is not None):
                break
            if not part:
                time.sleep(.04)
        return bytes(data)


@contextlib.contextmanager
def machine(job, work, request, *, network=False, assets=None):
    launcher()
    if not vm_lock.acquire(blocking=False):
        raise Notice("Windows 沙盒正在运行另一个任务，请等待该任务结束。")
    with guard:
        live[job.id] = job
    try:
        with tempfile.TemporaryDirectory(prefix="personalbot-vm-") as tmp, contextlib.ExitStack() as stack:
            base = Path(tmp)
            control, report = base/"control", base/"report"
            control.mkdir()
            report.mkdir()
            mappings = [(control, r"C:\PBInput", False), (report, r"C:\PBReport", True),
                        (work, r"C:\PBBaseline", False), (runtime(base), r"C:\PBRuntime", False)]
            node = Path(os.environ["ProgramFiles"])/"nodejs"
            if (node/"node.exe").is_file():
                mappings.append((node, r"C:\PBNode", False))
            if job.root:
                key = hashlib.sha256(json.dumps([os.path.normcase(job.root), root_identity(job.root), BACKEND]).encode()).hexdigest()
                deps = DATA/"sandbox-deps"/key
            else:
                deps = base/"deps"
            deps.mkdir(parents=True, exist_ok=True)
            stack.enter_context(pinned_directory(deps))
            mappings.append((deps, r"C:\deps", True))
            if assets:
                plugin = control/"plugin"
                for name, data in assets.items():
                    path = plugin/relative(name)
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("xb") as f:
                        f.write(data)
            for name in ("sandbox_guest.py", "sandbox_transport.py"):
                shutil.copyfile(Path(__file__).with_name(name), control/name)
            (control/"request.json").write_text(json.dumps(dict(request, network=network)), encoding="utf-8")
            stdin = stack.enter_context((control/"stdin").open("wb", buffering=0))
            output = stack.enter_context((report/"stdout").open("w+b", buffering=0))
            job.results = stack.enter_context((report/"results").open("w+b", buffering=0))
            job.preview_stream = stack.enter_context((report/"preview").open("w+b", buffering=0))
            if network:
                from sandbox_transport import host_proxy
                stack.enter_context(host_proxy(control, report))
            job.check()
            marker = DATA/"sandbox-instance"
            DATA.mkdir(parents=True, exist_ok=True)
            if marker.exists():
                previous = str(uuid.UUID(marker.read_text(encoding="ascii")))
                inventory = subprocess.run([launcher(), "list"], capture_output=True, timeout=20,
                                           creationflags=subprocess.CREATE_NO_WINDOW, check=True)
                if previous.encode() in inventory.stdout.lower() or previous.encode("utf-16-le") in inventory.stdout.lower():
                    invoke("stop", "--id", previous)
            marker.write_text(job.vm, encoding="ascii")
            started = False
            proc = lease = None
            try:
                invoke("start", "--id", job.vm, "--config", configuration(mappings))
                started = True
                lease = subprocess.Popen([sys.executable, "-I", str(Path(__file__).with_name("sandbox_lease.py")),
                                          launcher(), job.vm], stdin=subprocess.PIPE,
                                         creationflags=subprocess.CREATE_NO_WINDOW)
                job.check()
                if job.scope:
                    with job.scope.guard():
                        pass
                proc = subprocess.Popen(guest_exec(job, GUEST_BRIDGE), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        creationflags=subprocess.CREATE_NO_WINDOW)
                job.process = SimpleNamespace(stdin=stdin, stdout=Output(output, proc, job), poll=proc.poll)
                yield proc, output
            finally:
                job.cancelled.set()
                job.process = None
                if job.preview:
                    job.preview.shutdown()
                    job.preview.server_close()
                try:
                    if started:
                        invoke("stop", "--id", job.vm)
                        if lease:
                            lease.stdin.write(b"1")
                            lease.stdin.flush()
                        marker.unlink(missing_ok=True)
                finally:
                    if lease:
                        lease.stdin.close()
                        lease.wait(timeout=100)
                    if proc and proc.poll() is None:
                        proc.kill()
                        proc.wait()
    finally:
        with guard:
            live.pop(job.id, None)
        vm_lock.release()


def read_results(stream, *, include_status=False):
    stream.seek(0)
    header=stream.read(8)
    if len(header)!=8 or header[:4]!=b"PBW2":
        raise Notice("沙盒未返回完整的工作区结果。")
    code=struct.unpack_from("<I",header,4)[0]
    files, seen, total = {}, set(), 0
    while True:
        header = stream.read(8)
        if len(header) != 8:
            raise Notice("沙盒工作区结果不完整。")
        length, size = struct.unpack("<II", header)
        if not length and not size and not stream.read(1):
            return (code,files) if include_status else files
        if not 0 < length <= 32768 or size > MAX_FILE or len(files) >= 20000 or total+size > 64*1024*1024:
            raise Notice("沙盒文件数量或大小超出限制。")
        name = relative(stream.read(length).decode("utf-8"))
        content = stream.read(size)
        if len(content) != size or name.casefold() in seen:
            raise Notice("沙盒文件不完整或路径重复。")
        seen.add(name.casefold())
        total += size
        files[name] = content, None


def execute(job, work, request, network=False, timeout=None):
    decoder = codecs.getincrementaldecoder("utf-8")("replace")
    with machine(job, work, request, network=network) as (proc, output):
        job.emit(run_id=job.id, started=job.started, output="", workspace=job.root)
        deadline = time.monotonic() + (timeout or 3600)
        while True:
            job.check()
            if time.monotonic() > deadline:
                raise Notice("Windows 沙盒命令执行超时。")
            part = output.read(65536)
            if part:
                job.output = (job.output + decoder.decode(part))[-24000:]
                job.emit(output=job.output)
            elif proc.poll() is not None:
                break
            else:
                time.sleep(.1)
        if not job.results.seek(0, 2):
            reason = "沙盒隔离探针执行失败。" if "probe" in request else "沙盒未返回执行结果。"
            raise Notice(reason + job.output[-400:])
        guest_code,files = read_results(job.results,include_status=True)
        code=guest_code or proc.returncode
        job.output = (job.output + decoder.decode(b"", final=True))[-24000:]
    job.emit(waiting=False, ended=time.time(), preview_url=None)
    return dict(exit_code=code, output=job.output, files=files)


def run(snapshot_path, command, *, network=False):
    require_available()
    return execute(session.get(), snapshot_path, {"shell": command}, network)


@contextlib.contextmanager
def stdio(root, argv, *, scope=None, assets=None, guest_env=None, protected_args=None):
    from operations import snapshot
    with context(root, scope.tid if scope else None) as job, tempfile.TemporaryDirectory(prefix="personalbot-mcp-") as tmp:
        require_available()
        work = Path(tmp)
        if work.is_relative_to(Path(root)):
            raise Notice("临时目录位于工作区内。")
        with scope.guard() if scope else contextlib.nullcontext():
            snapshot(root, work)
        job.scope = scope
        with machine(job, work, {"argv": argv, "env": guest_env or {}, "plugin": bool(assets)}, assets=assets):
            yield job.process


def probe():
    launcher()
    with tempfile.TemporaryDirectory(prefix="personalbot-check-") as tmp:
        parent = Path(tmp)
        work = parent/"work"
        work.mkdir()
        marker = secrets.token_hex(24)
        outside = parent/"private.txt"
        outside.write_text(marker, encoding="ascii")
        (work/"baseline").write_text(marker, encoding="ascii")
        result = execute(Job(None, None), work, {"probe": str(outside)}, timeout=45)
        if (result["exit_code"] or outside.read_text("ascii") != marker
                or result["output"].strip() != marker
                or any(result["files"].get(name, (None,))[0] != marker.encode() for name in ("parent", "child"))):
            raise Notice("父子进程的读写、宿主文件或断网验证失败。")


def qualify(retry=False):
    with probe_lock:
        current = config()
        if current["state"] == "passed" or current["state"] == "failed" and not retry:
            return current
        with guard:
            state.update(state="checking", reason="", id="", setup_action=None)
        try:
            probe()
        except Exception as exc:
            reason = str(exc) if isinstance(exc, (Notice, OSError)) else "隔离测试未正常完成。"
            with guard:
                state.update(state="failed", reason=reason, id="")
        else:
            with contextlib.suppress(OSError):
                (DATA / BACKEND).touch()
            with guard:
                state.update(state="passed", reason="", id=BACKEND)
        return config()


@atexit.register
def stop_all():
    with guard:
        jobs = list(live.values())
    for job in jobs:
        job.stop()
        with contextlib.suppress(Exception):
            invoke("stop", "--id", job.vm, timeout=20)

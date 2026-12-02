"""Disposable Linux containers on the local Docker Desktop named pipe."""
import atexit
import uuid
import codecs
import contextlib
import contextvars
import hashlib
import io
import json
import os
import queue
import re
import secrets
import shlex
import socket
import subprocess
import tarfile
import tempfile
import threading
import time
from pathlib import Path

from project import Notice
from storage import DATA, db
from workspace import MAX_FILE, relative

DEFAULT_IMAGE = "public.ecr.aws/docker/library/python:3.11-slim-bookworm"
DOCKER = Path(os.environ.get("ProgramFiles", "C:/Program Files")) / "Docker/Docker/resources/bin/docker.exe"
POLICY_IMAGE = "public.ecr.aws/docker/library/python@sha256:ef56ae98435cc40d8a27020b0b32a9941515acd5840f0fba34858bb34dd362d1"
PIPE = "npipe:////./pipe/dockerDesktopLinuxEngine"
session = contextvars.ContextVar("terminal_run", default=None)
live = {}
guard = threading.RLock()
MAX_ARCHIVE = 96 * 1024 * 1024
IMAGE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9./:@_-]{0,240}")
DIGEST = re.compile(r"sha256:[a-f0-9]{64}")


def cli(*args):
    if not DOCKER.is_file():
        raise Notice("终端命令已停止。请安装 Docker Desktop，启用 Linux 容器后在此复检。")
    config = DATA / "terminal-docker"
    config.mkdir(parents=True, exist_ok=True)
    return [str(DOCKER), "--config", str(config), "--host", PIPE, *args]


def invoke(args, *, data=None, timeout=30):
    try:
        result = subprocess.run(cli(*args), input=data, capture_output=True, timeout=timeout,
                                creationflags=subprocess.CREATE_NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise Notice("Docker Desktop 无响应，请启动 Linux 引擎并复检。") from exc
    if result.returncode:
        detail = result.stderr.decode("utf-8", "replace").strip()[-1000:]
        raise Notice("Docker 操作失败：" + (detail or str(result.returncode)))
    return result.stdout


def setting_key(root):
    return "terminal-image:" + hashlib.sha256(os.path.normcase(root).encode()).hexdigest()


def config(root):
    if root:
        with db() as conn:
            row = conn.execute("select value from settings where name=?", (setting_key(root),)).fetchone()
            if row:
                return json.loads(row[0])
    return {"image": DEFAULT_IMAGE, "id": "", "tools": ""}


def require_available():
    ctx = session.get()
    if not ctx or not DIGEST.fullmatch(ctx.image_id):
        raise Notice("终端命令已停止。请从设置检测本工作区的 Docker Desktop 隔离环境并选择工具链镜像。")
    if config(ctx.root).get("id") != ctx.image_id:
        raise Notice("终端命令已停止。工作区工具链已变化，请核对当前镜像后重新执行。")


class Job:
    def __init__(self, root, tid, image_id, progress=None):
        self.root, self.tid, self.image_id = root, tid, image_id
        self.progress = progress
        self.id = secrets.token_hex(16)
        self.name = "personalbot-" + self.id
        self.process = None
        self.cleanup_lock = threading.Lock()
        self.lease = None
        self.cancelled = threading.Event()
        self.preview = None
        self.scope = None
        self.started = time.time()
        self.output = ""

    def check(self):
        if self.cancelled.is_set():
            raise Notice("已停止本次终端任务。")

    def emit(self, **fields):
        if self.progress:
            self.progress(**fields)

    def stop(self):
        self.cancelled.set()
        cleanup(self)

    def input(self, value):
        if not isinstance(value, str) or len(value.encode()) > 8192:
            raise Notice("输入须在 8192 字节以内。")
        p = self.process
        if not p or p.poll() is not None:
            raise Notice("当前任务未运行或已结束。")
        try:
            p.stdin.write((value + "\n").encode())
            p.stdin.flush()
        except (ValueError, OSError) as exc:
            raise Notice("进程输入已关闭。") from exc


def cleanup(job):
    with job.cleanup_lock:
        try:
            invoke(["container","rm","--force","--volumes",job.name], timeout=30)
        except Notice as exc:
            if "no such container" not in str(exc).lower():
                raise


def stop_all():
    with guard:
        jobs = list(live.values())
    for job in jobs:
        with contextlib.suppress(Notice):
            job.stop()


atexit.register(stop_all)


@contextlib.contextmanager
def context(root, tid, progress=None):
    job = Job(root, tid, config(root)["id"], progress)
    token = session.set(job)
    try:
        yield job
    finally:
        session.reset(token)


def flags(image, online):
    return ["--pull=never","--network", "bridge" if online else "none",
            "--cap-drop=ALL","--security-opt=no-new-privileges","--read-only","--no-healthcheck",
            "--pids-limit=128","--memory=512m","--memory-swap=512m","--cpus=2","--user=65534:65534",
            "--tmpfs","/work:rw,exec,nosuid,nodev,size=200m,mode=1777",
            "--tmpfs","/tmp:rw,exec,nosuid,nodev,size=96m,mode=1777","-w","/work",
            "-e","HOME=/tmp","-e","PYTHONUNBUFFERED=1","--entrypoint","/bin/sh"]


def ensure_image(tag, pull=False):
    if not isinstance(tag,str) or not IMAGE.fullmatch(tag):
        raise Notice("请输入有效的 Docker 工具链镜像名。")
    if invoke(["info","--format","{{.OSType}}"]).strip() != b"linux":
        raise Notice("需要启用 Docker Desktop 的 Linux 容器引擎。")
    if pull:
        invoke(["image","pull",tag], timeout=600)
    image = json.loads(invoke(["image","inspect",tag]))[0]
    if not DIGEST.fullmatch(image["Id"]) or image.get("Os") != "linux" or image["Config"].get("Volumes"):
        raise Notice("请选择 Linux 工具链镜像，镜像不能声明额外的数据卷。")
    return image["Id"]


def qualify(root, tag, pull=False):
    key = setting_key(root)
    with db() as conn:
        conn.execute("delete from settings where name=?", (key,))
    image = ensure_image(tag,pull)
    marker = secrets.token_hex(16)
    cmd = """
set -eu
test "$(id -u)" = 65534
test ! -e /var/run/docker.sock
test ! -e /run/desktop/mnt/host
test "$(ls /sys/class/net)" = lo
test "$(awk '/^CapEff:/ {print $2}' /proc/self/status)" = 0000000000000000
test "$(awk '/^NoNewPrivs:/ {print $2}' /proc/self/status)" = 1
test "$(awk '/^Seccomp:/ {print $2}' /proc/self/status)" = 2
test ! -e /host
for ctl in /bin/tar /bin/chmod /bin/sleep /usr/bin/timeout /bin/dd; do test -x "$ctl"; done
printf %s "$1" > /work/marker
/bin/sh -c 'test "$(cat /work/marker)" = "$1" && test "$(ls /sys/class/net)" = lo && test ! -e /run/desktop/mnt/host && test ! -e /var/run/docker.sock' sh "$1"
printf '%s\n' "$1"
for t in python3 node npm git; do if command -v "$t" >/dev/null; then "$t" --version; fi; done
"""
    result = invoke(["run","--rm",*flags(image,False),image,"-c",cmd,"sh",marker],timeout=45)
    lines = result.decode("utf-8","replace").splitlines()
    if not lines or lines[0] != marker:
        raise Notice("父子进程、文件或网络检测失败，已禁止执行。")
    record = dict(image=tag,id=image,tools=" · ".join(lines[1:])[:300])
    with db() as conn:
        conn.execute("insert or replace into settings values(?,?)",(key,json.dumps(record)))
    return record


def source_archive(path):
    stream = io.BytesIO()
    with tarfile.open(fileobj=stream, mode="w") as out:
        for f in path.rglob("*"):
            out.add(f,arcname=f.relative_to(path).as_posix(),recursive=False)
    if stream.tell() > MAX_ARCHIVE:
        raise Notice("工作区归档超出传输限制。")
    return stream.getvalue()


def results_archive(job):
    # Read a bounded, uncompressed tar stream. Guest names never reach a host extraction API.
    with subprocess.Popen(cli(*exec_args(job,"/bin/tar","-C","/work","-cf","-",".")),
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW) as p:
        timer = threading.Timer(30,p.kill)
        timer.start()
        try:
            payload = p.stdout.read(MAX_ARCHIVE+1)
            if len(payload)>MAX_ARCHIVE:
                p.kill()
                raise Notice("临时文件超过大小限制，无法生成写回差异。")
            if p.wait():
                raise Notice("未能完整取得临时工作区文件。")
        finally:
            timer.cancel()
    files, seen, size = {}, set(), 0
    try:
        with tarfile.open(fileobj=io.BytesIO(payload),mode="r:") as src:
            for item in src:
                if item.name=="." and item.isdir():
                    continue
                name = relative(item.name.removeprefix("./"))
                if name.casefold() in seen or len(seen)>=20000 or "\\" in item.name:
                    raise Notice("临时区包含重复或不兼容的文件名。")
                seen.add(name.casefold())
                if item.isdir():
                    continue
                if not item.isreg() or item.size > MAX_FILE:
                    raise Notice("临时区包含链接、特殊文件或大于 2 MiB 的文件。")
                size += item.size
                if size>64*1024*1024:
                    raise Notice("临时区超出 64 MiB。")
                files[name] = (src.extractfile(item).read(),None)
    except tarfile.TarError as exc:
        raise Notice("临时区归档无效。") from exc
    return files


recovered = set()


def owner_id():
    """A random installation ID scopes cleanup to this app data directory."""
    with db() as c:
        c.execute("insert or ignore into settings values('terminal-owner',?)",(uuid.uuid4().hex,))
        return c.execute("select value from settings where name='terminal-owner'").fetchone()[0]


def recover(owner):
    with guard:
        if owner in recovered:
            return
        old = invoke(["ps","-aq","--no-trunc","--filter","label=io.personalbot.owner="+owner])
        for cid in old.decode("ascii").splitlines():
            if not re.fullmatch(r"[0-9a-f]{64}",cid):
                raise Notice("无法确认遗留容器身份。")
            invoke(["container","rm","--force","--volumes",cid])
        recovered.add(owner)


def dependencies(job,owner):
    from workspace import root_identity
    ident = [owner,setting_key(job.root),list(root_identity(job.root)),job.image_id]
    name = "personalbot-deps-v3-" + hashlib.sha256(json.dumps(ident).encode()).hexdigest()[:32]
    invoke(["volume","create","--driver","local","--label","io.personalbot.owner="+owner,name])
    spec=json.loads(invoke(["volume","inspect",name]))[0]
    if (spec.get("Name")!=name or spec.get("Driver")!="local" or spec.get("Scope")!="local"
            or spec.get("Options") or (spec.get("Labels") or {}).get("io.personalbot.owner")!=owner):
        raise Notice("工作区依赖卷的所有者、驱动或挂载选项不符合隔离要求。")
    mount="type=volume,src="+name+",dst=/deps,volume-nocopy"
    invoke(["run","--rm",*flags(job.image_id,False),"--user=0:0","--mount",mount,
            job.image_id,"-c","/bin/chmod 1777 /deps"])
    return name,["--mount",mount,"-e","PYTHONUSERBASE=/deps","-e","npm_config_prefix=/deps",
                 "-e","NODE_PATH=/deps/lib/node_modules",
                 "-e","PATH=/deps/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"]


def exec_args(job,*args,interactive=False):
    return ["exec",*(["-i"] if interactive else []),"--user","65534:65534",job.name,*args]


LEASE = 'while [ "$(/usr/bin/timeout 12 /bin/dd bs=1 count=1 status=none)" = . ]; do :; done'


def configure_egress(job,spec):
    # This fixed content digest is the only image that receives NET_ADMIN.
    try:
        image=json.loads(invoke(["image","inspect",POLICY_IMAGE]))[0]
    except Notice as exc:
        raise Notice("联网任务需要公共出口组件。在终端设置中点击「下载联网隔离组件」后重试。") from exc
    if POLICY_IMAGE not in image.get("RepoDigests",[]):
        raise Notice("联网隔离组件的内容校验失败。")
    addresses={str(item[4][0]) for item in socket.getaddrinfo(socket.gethostname(),None,socket.AF_INET)}
    for net in spec["NetworkSettings"]["Networks"].values():
        if net.get("Gateway"):
            addresses.add(net["Gateway"])
    script=Path(__file__).with_name("terminal_netpolicy.py").read_bytes()
    invoke(["run","--rm","-i","--pull=never","--network","container:"+job.name,
            "--cap-drop=ALL","--cap-add=NET_ADMIN","--security-opt=no-new-privileges",
            "--read-only","--user=0:0","--memory=48m","--pids-limit=12","--no-healthcheck",
            "--entrypoint","/usr/local/bin/python3",POLICY_IMAGE,"-IS","-",*sorted(addresses)],data=script)


def launch(job,network,deps,owner):
    # PID 1 has a different, unprivileged UID. Commands cannot write its lease
    # pipe, replace its binaries, or prevent expiration by suspending the reader.
    args = ["run","-i","--rm","--name",job.name,"--label","io.personalbot.owner="+owner,
            *flags(job.image_id,network),*(["--dns","1.1.1.1","--dns","8.8.8.8"] if network else []),
            "--user=65533:65533",*deps,job.image_id,"-c",LEASE]
    proc=subprocess.Popen(cli(*args),stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,
                          stderr=subprocess.PIPE,bufsize=0,creationflags=subprocess.CREATE_NO_WINDOW)
    job.lease=proc
    def pulse():
        while proc.poll() is None and not job.cancelled.is_set():
            try:
                proc.stdin.write(b".")
                proc.stdin.flush()
            except (OSError,ValueError):
                break
            if job.cancelled.wait(2):
                break
    threading.Thread(target=pulse,daemon=True).start()
    end=time.monotonic()+25
    while time.monotonic()<end:
        if proc.poll() is not None:
            raise Notice("无法启动隔离容器："+proc.stderr.read(1200).decode("utf-8","replace"))
        try:
            info=json.loads(invoke(["inspect",job.name]))[0]
            if info["State"]["Running"]:
                return info
        except Notice as exc:
            if "no such" not in str(exc).lower():
                raise
        time.sleep(.1)
    raise Notice("隔离容器未能及时就绪。")


@contextlib.contextmanager
def container(job, folder, network, cache=True):
    require_available()
    job.check()
    owner=owner_id()
    recover(owner)
    volume,deps=dependencies(job,owner) if cache else (None,[])
    with guard:
        live[job.id] = job
    try:
        spec=launch(job,network,deps,owner)
        job.check()
        if (spec["HostConfig"]["NetworkMode"] != ("bridge" if network else "none")
                or not spec["HostConfig"]["ReadonlyRootfs"] or spec["HostConfig"]["Privileged"]
                or any(m["Type"]!="volume" or not cache or m.get("Name")!=volume
                       or m["Destination"]!="/deps" for m in spec["Mounts"] if m["Type"]!="tmpfs")
                or any(m["Destination"] not in {"/tmp","/work"} for m in spec["Mounts"] if m["Type"]=="tmpfs")):
            raise Notice("Docker 返回的挂载或隔离配置不符合要求，命令已停止。")
        if network:
            configure_egress(job,spec)
        invoke(exec_args(job,"/bin/tar","--no-same-owner","-C","/work","-xf","-",interactive=True),
               data=source_archive(folder))
        job.check()
        if job.scope:
            with job.scope.guard():
                pass
        yield
    finally:
        try:
            if job.preview:
                job.preview.shutdown()
                job.preview.server_close()
            cleanup(job)
        finally:
            job.cancelled.set()
            lease=job.lease
            if lease:
                lease.stdin.close()
                try:
                    lease.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    lease.kill()
                    lease.wait()
                lease.stderr.close()
            with guard:
                live.pop(job.id,None)


# The parent of the command can inspect /proc/<pid>/syscall under Yama's
# ptrace policy. Match the actual descriptor being read to this exec's stdin.
SUPERVISE = """
toolpath=$PATH
PATH=/usr/bin:/bin
stdin=$(readlink /proc/$$/fd/0) || exit 125
statefile=$2
exec 3<&0
PATH=$toolpath /bin/sh -c "$1" <&3 3<&- &
child=$!
exec 3<&-
case "$(uname -m)" in x86_64) readnr=0 ;; aarch64) readnr=63 ;; *) readnr=-1 ;; esac
while kill -0 "$child" 2>/dev/null; do
    waiting=0
    set -- "$child"
    while [ "$#" -gt 0 ]; do
        pid=$1
        shift
        d=/proc/$pid
        descendants=$(cat "$d/task/$pid/children" 2>/dev/null)
        set -- "$@" $descendants
        { read -r nr fd rest < "$d/syscall"; } 2>/dev/null || continue
        [ "$nr" = "$readnr" ] || continue
        case "$fd" in 0x[0-9a-f]*|[0-9]*) ;; *) continue ;; esac
        src=$(readlink "$d/fd/$((fd))" 2>/dev/null) || continue
        [ "$src" = "$stdin" ] || continue
        case "$(cat "$d/wchan" 2>/dev/null)" in *pipe_read) waiting=1; break ;; esac
    done
    printf %s "$waiting" > "$statefile"
    sleep 0.2
done
wait "$child"
"""


def run(snapshot_path,command,*,network=False):
    require_available()
    job = session.get()
    with container(job,snapshot_path,network):
        job.emit(run_id=job.id,started=job.started,output="",workspace=job.root)
        proc = subprocess.Popen(cli(*exec_args(job,"/bin/sh","-c",SUPERVISE,"sh",command,"/tmp/.pb-wait-"+job.id,interactive=True)),
                                stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                                bufsize=0,creationflags=subprocess.CREATE_NO_WINDOW)
        job.process = proc
        chunks = queue.Queue(maxsize=32)
        def reader():
            try:
                while part := proc.stdout.read(4096):
                    chunks.put(part)
            finally:
                chunks.put(None)
        threading.Thread(target=reader,daemon=True).start()
        decoder = codecs.getincrementaldecoder("utf-8")("replace")
        last = last_probe = 0
        waiting = False
        try:
            while True:
                try:
                    part = chunks.get(timeout=.25)
                except queue.Empty:
                    part = b""
                job.check()
                if part is None:
                    break
                job.output = (job.output + decoder.decode(part))[-24000:]
                now = time.monotonic()
                if not part and now-last_probe>2 and proc.poll() is None:
                    probe = '/bin/cat "$1" 2>/dev/null || :'
                    waiting = invoke(exec_args(job,"/bin/sh","-c",probe,"sh",
                                      "/tmp/.pb-wait-"+job.id)).strip()==b"1"
                    last_probe = now
                if now-last>.25:
                    job.emit(output=job.output,waiting=waiting)
                    last=now
            job.output = (job.output + decoder.decode(b"",final=True))[-24000:]
            code = proc.wait(timeout=10)
            job.check()
            files = results_archive(job)
            return dict(exit_code=code,output=job.output,files=files)
        finally:
            job.process = None
            proc.stdin.close()
            if proc.poll() is None:
                proc.kill()
                proc.wait()
            proc.stdout.close()
            job.emit(waiting=False,ended=time.time(),preview_url=None)


def stdio_command(argv, guest_env, protected_args):
    # Only generated names enter the Docker client's environment. User-chosen
    # names (including PATH) apply exclusively inside the guest process.
    forwarded = {}
    def reference(value):
        alias = "PB_MCP_" + secrets.token_hex(12)
        forwarded[alias] = value
        return '"$' + alias + '"'

    if not guest_env and not protected_args:
        return argv, {}, []
    exports = []
    for name, value in (guest_env or {}).items():
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name):
            raise Notice("MCP 环境变量名称无效。")
        exports.append("export " + name + "=" + reference(value))
    command = [reference(arg) if arg in (protected_args or []) else shlex.quote(arg) for arg in argv]
    script = "\n".join([*exports, "exec " + " ".join(command)])
    flags = [part for name in forwarded for part in ("--env", name)]
    return ["/bin/sh", "-c", script], forwarded, flags


@contextlib.contextmanager
def stdio(root,argv,*,scope=None,assets=None,guest_env=None,protected_args=None):
    if not isinstance(argv,list) or not argv or any(not isinstance(v,str) or "\x00" in v for v in argv):
        raise Notice("无效的 stdio MCP 命令。")
    from operations import snapshot
    with context(root,scope.tid if scope else None) as job, tempfile.TemporaryDirectory(prefix="personalbot-mcp-") as tmp:
        require_available()
        dest = Path(tmp)
        if dest.is_relative_to(Path(root)):
            raise Notice("临时目录位于项目内，无法建立快照。")
        with scope.guard() if scope else contextlib.nullcontext():
            snapshot(root,dest)
        job.scope = scope
        with container(job,dest,False):
            workdir = "/work"
            if assets:
                workdir = "/tmp/personalbot-plugin-" + secrets.token_hex(16)
                archive = io.BytesIO()
                with tarfile.open(fileobj=archive,mode="w") as tar:
                    for name,data in assets.items():
                        info = tarfile.TarInfo(relative(name))
                        info.size = len(data)
                        info.mode = 0o700
                        if archive.tell() + len(data) > MAX_ARCHIVE:
                            raise Notice("插件文件超过传输限制。")
                        tar.addfile(info,io.BytesIO(data))
                invoke(exec_args(job,"/bin/mkdir","-m","700",workdir))
                invoke(exec_args(job,"/bin/tar","--no-same-owner","-C",workdir,"-xf","-",interactive=True),
                       data=archive.getvalue())
            with scope.guard() if scope else contextlib.nullcontext():
                job.check()
                command, forwarded, flags = stdio_command(argv, guest_env, protected_args)
                proc = subprocess.Popen(cli("exec","-i","--user","65534:65534","--workdir",workdir,
                        "--env","PERSONALBOT_WORKSPACE=/work",*flags,job.name,*command),
                        env=os.environ | forwarded,
                        stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                        creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                yield proc
            finally:
                cleanup(job)
                if proc.poll() is None:
                    proc.kill()
                proc.stdin.close()
                proc.stdout.close()
                proc.wait()

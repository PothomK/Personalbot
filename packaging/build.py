import argparse
import os
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

ROOT=Path(__file__).resolve().parents[1]
BUILD=ROOT/"dist"
RUNTIME=Path(sys.base_prefix)
EXCLUDE={"test","tests","site-packages","__pycache__","ensurepip","idlelib","tkinter","turtledemo","venv","lib2to3"}

def build(filename="Personalbot-v3-Windows-x64.zip"):
    if os.name!="nt" or sys.version_info[:2]!=(3,12) or struct.calcsize("P")!=8:
        raise SystemExit("Build with 64-bit CPython 3.12 on Windows.")
    BUILD.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
        target=Path(tmp)/"Personalbot"
        runtime=target/"runtime"
        runtime.mkdir(parents=True)
        compiler=Path(os.environ["WINDIR"])/"Microsoft.NET/Framework64/v4.0.30319/csc.exe"
        subprocess.run([str(compiler),"/nologo","/target:winexe","/platform:x64","/reference:System.Windows.Forms.dll",
                        "/out:"+str(target/"Personalbot.exe"),str(ROOT/"packaging/Launcher.cs")],check=True)
        for name in ("python.exe","pythonw.exe","python312.dll","python3.dll","vcruntime140.dll","vcruntime140_1.dll","LICENSE.txt"):
            shutil.copy2(RUNTIME/name,runtime)
        for name in ("_ctypes.pyd","_socket.pyd","_sqlite3.pyd","_ssl.pyd","_hashlib.pyd","select.pyd","pyexpat.pyd","_elementtree.pyd",
                     "_bz2.pyd","_lzma.pyd","_queue.pyd","unicodedata.pyd","libcrypto-3.dll","libffi-8.dll",
                     "libssl-3.dll","sqlite3.dll","zlib1.dll"):
            shutil.copy2(RUNTIME/"DLLs"/name,runtime)
        with ZipFile(runtime/"python312.zip","w",ZIP_DEFLATED) as archive:
            for src in (RUNTIME/"Lib").rglob("*.py"):
                rel=src.relative_to(RUNTIME/"Lib")
                if not EXCLUDE.intersection(rel.parts):
                    archive.write(src,rel.as_posix())
        (runtime/"python312._pth").write_text("python312.zip\n.\n../app\n",encoding="ascii")
        wheel, = (RUNTIME/"Lib/ensurepip/_bundled").glob("pip-*.whl")
        shutil.copy2(wheel, runtime)
        shutil.copytree(ROOT/"app",target/"app",ignore=shutil.ignore_patterns("__pycache__","*.pyc"))
        shutil.copy2(ROOT/"README.md",target/"README.md")
        shutil.copy2(ROOT/"LICENSE",target/"LICENSE")
        out=BUILD/filename
        tempzip=Path(tmp)/out.name
        with ZipFile(tempzip,"w",ZIP_DEFLATED) as archive:
            for f in sorted(target.rglob("*")):
                if f.is_file():archive.write(f,f.relative_to(target.parent))
        tempzip.replace(out)
        print(out, out.stat().st_size, "bytes")

if __name__=="__main__":
    parser = argparse.ArgumentParser()
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument("--apps-release", action="store_true", help="Write the Apps edition alongside the V3 release")
    edition.add_argument("--v4-preview", action="store_true", help="Build the V4 chat UI preview")
    edition.add_argument("--memory-release", action="store_true")
    edition.add_argument("--workbench-release", action="store_true")
    edition.add_argument("--weixin-release", action="store_true")
    edition.add_argument("--chat-release", action="store_true")
    edition.add_argument("--settings-release", action="store_true", help="Build the settings and chat layout edition")
    args = parser.parse_args()
    if args.workbench_release:
        build("Personalbot-workbench-Windows-x64.zip")
        raise SystemExit
    if args.memory_release:
        build("Personalbot-memory-Windows-x64.zip")
        raise SystemExit
    if args.weixin_release:
        build("Personalbot-weixin-Windows-x64.zip")
        raise SystemExit
    if args.settings_release:
        build("Personalbot-settings-Windows-x64.zip")
        raise SystemExit
    if args.chat_release:
        build("Personalbot-chat-Windows-x64.zip")
        raise SystemExit
    if args.v4_preview:
        build("Personalbot-Windows-x64.zip")
    elif args.apps_release:
        build("Personalbot-v3-apps-Windows-x64.zip")
    else:
        build()


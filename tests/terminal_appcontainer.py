"""Windows x64 file-access canaries for regular and less-privileged AppContainer.

Every grant is made on this process's own temporary test tree. No persistent
profile, launcher, account, package registration or firewall rule is created.
"""
import ctypes as c
from ctypes import wintypes as w
import os
from pathlib import Path
import subprocess
import tempfile
import uuid


class Capabilities(c.Structure):
    _fields_ = [("sid", c.c_void_p), ("capabilities", c.c_void_p),
                ("count", w.DWORD), ("reserved", w.DWORD)]


class ProcessInfo(c.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE),
                ("pid", w.DWORD), ("tid", w.DWORD)]


class Startup(c.Structure):
    _fields_ = [("cb", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR),
                ("title", w.LPWSTR)] + [
                    (field, w.DWORD) for field in ("x", "y", "width", "height",
                                                   "columns", "rows", "fill", "flags")
                ] + [("show", w.WORD), ("reserved_size", w.WORD), ("data", c.c_void_p),
                     ("stdin", w.HANDLE), ("stdout", w.HANDLE), ("stderr", w.HANDLE),
                     ("attributes", c.c_void_p)]


kernel = c.WinDLL("kernel32", use_last_error=True)
advapi = c.WinDLL("advapi32", use_last_error=True)
userenv = c.WinDLL("userenv", use_last_error=True)
SYSTEM = Path(os.environ["SystemRoot"]) / "System32"
SIZE = c.c_size_t
PTR = c.c_void_p


def checked(result):
    if not result:
        raise c.WinError(c.get_last_error())


def try_read(sid, target, marker, lpac):
    caps = Capabilities(sid, None, 0, 0)
    count = 2 if lpac else 1
    length = SIZE()
    kernel.InitializeProcThreadAttributeList(None, count, 0, c.byref(length))
    buffer = c.create_string_buffer(length.value)
    checked(kernel.InitializeProcThreadAttributeList(buffer, count, 0, c.byref(length)))
    try:
        checked(kernel.UpdateProcThreadAttribute(buffer, 0, SIZE(0x20009), c.byref(caps),
                                                 SIZE(c.sizeof(caps)), None, None))
        if lpac:
            opt_out = w.DWORD(1)
            checked(kernel.UpdateProcThreadAttribute(buffer, 0, SIZE(0x2000F), c.byref(opt_out),
                                                     SIZE(c.sizeof(opt_out)), None, None))
        startup = Startup()
        startup.cb = c.sizeof(startup)
        startup.attributes = c.addressof(buffer)
        process = ProcessInfo()
        program = str(SYSTEM / "findstr.exe")
        command = c.create_unicode_buffer(subprocess.list2cmdline([program, "/x", marker, str(target)]))
        checked(kernel.CreateProcessW(program, command, None, None, False,
                                      0x08080000, None, str(SYSTEM), c.byref(startup), c.byref(process)))
        try:
            if kernel.WaitForSingleObject(w.HANDLE(process.process), 8000) != 0:
                checked(kernel.TerminateProcess(w.HANDLE(process.process), 1))
                raise RuntimeError("fixed canary reader did not exit")
            code = w.DWORD()
            checked(kernel.GetExitCodeProcess(w.HANDLE(process.process), c.byref(code)))
            return code.value
        finally:
            kernel.CloseHandle(w.HANDLE(process.thread))
            kernel.CloseHandle(w.HANDLE(process.process))
    finally:
        kernel.DeleteProcThreadAttributeList(buffer)


def grant(path, sid, permission):
    subprocess.run([str(SYSTEM / "icacls.exe"), str(path), "/grant", f"*{sid}:{permission}"],
                   check=True, stdout=subprocess.DEVNULL)


def probe(directory, sid, sid_text):
    marker = "personalbot-" + uuid.uuid4().hex
    # Allow traversal of this synthetic parent. Each individual file below has
    # a different read grant, mirroring independently configured user ACLs.
    grant(directory, sid_text, "(RX)")
    all_apps = "S-1-15-2-1"
    all_lpac = "S-1-15-2-2"
    files = {"snapshot": sid_text, "private": None, "all_apps": all_apps, "all_lpac": all_lpac}
    for name, grant_sid in files.items():
        path = directory / (name + ".txt")
        path.write_text(marker + "\n", encoding="ascii")
        if grant_sid:
            grant(path, grant_sid, "R")
    for mode, lpac in (("ordinary", False), ("LPAC", True)):
        try:
            results = {name: try_read(sid, directory / (name + ".txt"), marker, lpac) for name in files}
        except OSError as error:
            print(mode, "UNAVAILABLE", error)
            continue
        print(mode, "findstr exit codes (0 = marker read):", results)
        if results["snapshot"] != 0:
            print(mode, "INCONCLUSIVE: positive control could not read snapshot")
        elif results["all_apps"] == 0 or results["all_lpac"] == 0 or results["private"] == 0:
            print(mode, "REJECTED: another user file was readable despite no workspace grant")
        else:
            print(mode, "These probes denied access; exhaustive isolation remains unverified")


if __name__ == "__main__":
    sid = PTR()
    status = userenv.DeriveAppContainerSidFromAppContainerName(
        "Personalbot.Probe." + uuid.uuid4().hex, c.byref(sid))
    if status:
        raise OSError(f"DeriveAppContainerSidFromAppContainerName: HRESULT {status & 0xffffffff:#x}")
    try:
        sid_text = w.LPWSTR()
        checked(advapi.ConvertSidToStringSidW(sid, c.byref(sid_text)))
        try:
            with tempfile.TemporaryDirectory(prefix="pb-ac-canary-") as temp:
                probe(Path(temp), sid, sid_text.value)
        finally:
            kernel.LocalFree(c.cast(sid_text, PTR))
    finally:
        advapi.FreeSid(sid)

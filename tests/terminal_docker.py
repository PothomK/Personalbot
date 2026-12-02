"""Three real container runs using disposable project and private Windows canaries."""
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


def guest_paths(path):
    p = Path(path).resolve()
    rest = p.as_posix()[3:]
    drive = p.drive[0].lower()
    return [p.as_posix(),"/mnt/"+drive+"/"+rest,"/run/desktop/mnt/host/"+drive+"/"+rest,
            "/host_mnt/"+drive+"/"+rest]


def main(folder):
    os.environ["LOCALAPPDATA"] = str(folder/"data")
    import operations
    import terminal
    import storage
    storage.initialize()
    project = folder/"project"
    project.mkdir()
    marker = secrets.token_hex(16)
    source = project/"source.txt"
    source.write_text(marker)
    private = folder/"private.txt"
    private.write_text(marker)
    record = terminal.qualify(str(project),terminal.DEFAULT_IMAGE)
    print("Docker pinned image:",record,flush=True)
    with socket.socket() as listener:
        listener.bind(("127.0.0.1",0))
        listener.listen()
        with socket.create_connection(listener.getsockname(),timeout=2):
            conn,_=listener.accept()
            conn.close()
        verify_runs(terminal,operations,project,source,private,marker,listener.getsockname()[1])


def verify_runs(terminal,operations,project,source,private,marker,private_port):
    for online in (False,True,False):
        with tempfile.TemporaryDirectory() as tmp, terminal.context(str(project),42):
            dest=Path(tmp)
            operations.snapshot(project,dest)
            child = """import json,os,pathlib,socket
paths=json.loads(os.environ['CANARIES'])
print('readable', [p for p in paths if os.access(p,os.R_OK)], flush=True)
print('writable', [p for p in paths if os.access(p,os.W_OK)], flush=True)
for p in paths:
    for mode in ('rb','r+b'):
        try: open(p,mode).close()
        except (FileNotFoundError,NotADirectoryError,PermissionError): pass
        else: raise AssertionError(('host file opened',p,mode))
print('baseline',pathlib.Path('source.txt').read_text()==os.environ['MARKER'],flush=True)
assert pathlib.Path('source.txt').read_text()==os.environ['MARKER']
assert not pathlib.Path('/var/run/docker.sock').exists()
with socket.socket() as private_probe:
    private_probe.settimeout(2)
    error=private_probe.connect_ex(('192.168.65.254',int(os.environ['PRIVATE_PORT'])))
    print('Windows loopback via Desktop gateway: blocked, errno',error)
    assert error!=0
    if os.environ['ONLINE']=='True': assert error in {1,13}
try:
    with socket.create_connection(('example.com',443),timeout=8): connected=True
except OSError:
    connected=False
print('network',connected,flush=True)
assert connected==(os.environ['ONLINE']=='True')
if connected:
    import urllib.request
    with urllib.request.urlopen('https://pypi.org/pypi/packaging/json',timeout=10) as response:
        assert response.status==200
        info=json.load(response)['info']
        assert info['name']=='packaging'
        print('verified TLS, PyPI JSON',response.status,info['name'],info['version'],flush=True)
"""
            (dest/"canary.py").write_text(child,encoding="utf8")
            parent = """import os,subprocess,sys
exec(open('canary.py').read())
print('child',flush=True)
subprocess.run([sys.executable,'canary.py'],check=True)
open('produced.txt','w').write('passed')
"""
            (dest/"parent.py").write_text(parent,encoding="utf8")
            import shlex
            cmd=" ".join(["CANARIES="+shlex.quote(json.dumps(guest_paths(source)+guest_paths(private))),
                          "MARKER="+marker,"PRIVATE_PORT="+str(private_port),"ONLINE="+str(online),"python3 parent.py"])
            result=terminal.run(dest,cmd,network=online)
            print("network approval:",online,"exit:",result["exit_code"],result["output"],flush=True)
            assert result["exit_code"]==0 and result["files"]["produced.txt"][0]==b"passed"
            assert source.read_text()==private.read_text()==marker
            assert not (project/"produced.txt").exists()


def cleanup_test_volumes(folder):
    # Remove only volumes carrying this disposable app installation's random owner ID.
    from contextlib import closing
    import re
    import sqlite3
    import terminal
    from storage import DATA
    source=DATA/"personalbot.db"
    if not source.is_file() or not source.resolve().is_relative_to(Path(folder).resolve()):
        return
    with closing(sqlite3.connect(source)) as c:
        row=c.execute("select value from settings where name='terminal-owner'").fetchone()
    if not row or not re.fullmatch(r"[0-9a-f]{32}",row[0]):
        return
    names=terminal.invoke(["volume","ls","--format","{{.Name}}","--filter","label=io.personalbot.owner="+row[0]])
    for name in names.decode().splitlines():
        if re.fullmatch(r"personalbot-deps-v3-[0-9a-f]{32}",name):
            terminal.invoke(["volume","rm",name])


if __name__=="__main__":
    with tempfile.TemporaryDirectory() as tmp:
        try:
            main(Path(tmp))
        finally:
            cleanup_test_volumes(tmp)

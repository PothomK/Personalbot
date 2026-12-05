"""Three real Windows Sandbox runs using disposable project and private Windows canaries."""
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import tempfile

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))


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
    record = terminal.qualify()
    terminal.require_ready()
    print("Windows Sandbox qualification:",record,flush=True)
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
with socket.socket() as probe:
    probe.settimeout(2)
    assert probe.connect_ex(('1.1.1.1',443)) != 0
connected=bool(os.environ.get('HTTPS_PROXY'))
assert connected==(os.environ['ONLINE']=='True')
if connected:
    from urllib.request import Request, urlopen
    # HTTPS sends CONNECT through the public-only broker. A private
    # service on the host must still be unreachable via that broker.
    try:
        urlopen('https://127.0.0.1:'+os.environ['PRIVATE_PORT'], timeout=4)
    except OSError:
        pass
    else:
        raise AssertionError('private endpoint accessible')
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
            values = dict(CANARIES=json.dumps([str(source), str(private)]), MARKER=marker,
                          PRIVATE_PORT=str(private_port), ONLINE=str(online))
            cmd = "\n".join("$env:" + k + "=" + terminal.ps_arg(v) for k,v in values.items()) + "\npython parent.py"
            result=terminal.run(dest,cmd,network=online)
            print("network approval:",online,"exit:",result["exit_code"],result["output"],flush=True)
            assert result["exit_code"]==0 and result["files"]["produced.txt"][0]==b"passed"
            assert source.read_text()==private.read_text()==marker
            assert not (project/"produced.txt").exists()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        main(Path(tmp))

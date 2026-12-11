import base64
import contextlib
import json
from pathlib import Path
import queue
import socket
import socketserver
import threading
import time


class Channel:
    def __init__(self, source, dest, *, guest_reply=None):
        self.source, self.dest = source, dest
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.guest_reply = guest_reply

    def send(self, ident, kind, data=""):
        packet = json.dumps([ident, kind, data]).encode() + b"\n"
        with self.lock:
            if self.stopped.is_set() or self.dest.tell() + len(packet) > 256 * 1024 * 1024:
                raise OSError("Proxy transfer limit")
            self.dest.write(packet)

    def frames(self):
        pending = b""
        while not self.stopped.is_set():
            part = self.source.readline(32768)
            if not part:
                if self.stopped.wait(.05 if self.guest_reply else .02):
                    break
                if self.guest_reply:
                    offset=self.source.tell()
                    self.source.close()
                    self.source=self.guest_reply.open("rb",buffering=0)
                    self.source.seek(offset)
                continue
            if self.source.tell() > 256 * 1024 * 1024:
                raise ValueError("Proxy transfer limit")
            pending += part
            if len(pending) > 32768:
                raise ValueError("Invalid proxy frame")
            if not pending.endswith(b"\n"):
                continue
            ident, kind, data = json.loads(pending)
            pending = b""
            if type(ident) is not int or not isinstance(data, str):
                raise ValueError("Invalid proxy message")
            yield ident, kind, data


def pump(channel, ident, sock, incoming):
    def download():
        try:
            while not channel.stopped.is_set():
                data = sock.recv(16384)
                if not data:
                    break
                channel.send(ident, "data", base64.b64encode(data).decode("ascii"))
        except OSError:
            pass
        finally:
            with contextlib.suppress(queue.Full):
                incoming.put_nowait(None)
            with contextlib.suppress(OSError):
                channel.send(ident, "close")
    threading.Thread(target=download, daemon=True).start()
    while not channel.stopped.is_set():
        try:
            data = incoming.get(timeout=.2)
        except queue.Empty:
            continue
        if data is None:
            break
        kind, payload = data
        if kind != "data":
            raise ValueError("Unexpected proxy control frame")
        sock.sendall(base64.b64decode(payload, validate=True))


def dispatch(channel, streams, on_open=None):
    try:
        for ident, kind, data in channel.frames():
            if kind == "open" and on_open:
                on_open(ident, data)
            else:
                stream = streams.get(ident)
                if stream is not None:
                    stream.put_nowait((kind, data) if kind in ("ready", "data") else None)
    except (OSError, ValueError, TypeError, queue.Full):
        pass
    finally:
        channel.stopped.set()


@contextlib.contextmanager
def host_proxy(control, report):
    import public_http
    streams = {}
    with (report/"connect").open("w+b", buffering=0) as source, (control/"reply").open("wb", buffering=0) as dest:
        channel = Channel(source, dest)
        def start(ident, authority):
            if ident in streams or len(streams) >= 16:
                channel.send(ident, "close")
                return
            incoming = streams[ident] = queue.Queue(128)
            def connect():
                try:
                    _, host, port = public_http.split_public_url("https://" + authority)
                    if port not in (80, 443):
                        raise ValueError("Unsupported public port")
                    addresses = public_http.public_addresses(host, port)
                    if channel.stopped.is_set():
                        return
                    with public_http._connect(addresses, time.monotonic()+8) as sock:
                        sock.settimeout(30)
                        channel.send(ident, "ready")
                        pump(channel, ident, sock, incoming)
                except Exception:
                    with contextlib.suppress(OSError):
                        channel.send(ident, "close")
                finally:
                    streams.pop(ident, None)
            threading.Thread(target=connect, daemon=True).start()
        worker = threading.Thread(target=dispatch, args=(channel, streams, start), daemon=True)
        worker.start()
        try:
            yield
        finally:
            channel.stopped.set()
            worker.join()


def guest_proxy():
    import itertools
    ids, streams = itertools.count(), {}
    reply=Path(r"C:\PBInput\reply")
    source = reply.open("rb", buffering=0)
    dest = Path(r"C:\PBReport\connect").open("ab", buffering=0)
    channel = Channel(source, dest,guest_reply=reply)
    threading.Thread(target=dispatch, args=(channel, streams), daemon=True).start()

    class Handler(socketserver.StreamRequestHandler):
        rbufsize = 0
        def handle(self):
            self.connection.settimeout(30)
            fields = self.rfile.readline(8192).split()
            if len(fields) != 3 or fields[0] != b"CONNECT" or len(streams) >= 16:
                return
            for _ in range(64):
                if self.rfile.readline(8192) in (b"", b"\r\n"):
                    break
            ident = next(ids)
            incoming = streams[ident] = queue.Queue(128)
            try:
                channel.send(ident, "open", fields[1].decode("ascii"))
                if incoming.get(timeout=15) != ("ready", ""):
                    return
                self.wfile.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                pump(channel, ident, self.connection, incoming)
            finally:
                streams.pop(ident, None)
                channel.send(ident, "close")
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return "http://127.0.0.1:" + str(server.server_address[1])


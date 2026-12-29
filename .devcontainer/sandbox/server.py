import base64
import json
import os
import queue
import signal
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

CHUNK_BYTES = 65536
DRAIN_SECONDS = 0.2
PING_SECONDS = 10
PORT = 8080

ENVIRONMENT = {
    name: value
    for name, value in os.environ.items()
    if not name.startswith(("CODESPACE", "GITHUB_", "GIT_"))
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def answer(self, status, body=b""):
        self.send_response(status)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def file(self):
        return Path(parse_qs(urlsplit(self.path).query)["path"][0])

    def do_GET(self):
        if urlsplit(self.path).path == "/health":
            self.answer(200, b"ok")
            return
        try:
            source = self.file().open("rb")
        except OSError as error:
            self.answer(404 if isinstance(error, FileNotFoundError) else 400, str(error).encode())
            return
        with source:
            self.send_response(200)
            self.send_header("content-type", "application/octet-stream")
            self.send_header("transfer-encoding", "chunked")
            self.end_headers()
            while chunk := source.read(CHUNK_BYTES):
                self.write(chunk)
            self.write(b"")

    def do_PUT(self):
        left = int(self.headers["content-length"])
        try:
            self.file().parent.mkdir(parents=True, exist_ok=True)
            with self.file().open("wb") as target:
                while left > 0:
                    chunk = self.rfile.read(min(left, CHUNK_BYTES))
                    if not chunk:
                        raise ConnectionError("the upload ended early")
                    target.write(chunk)
                    left -= len(chunk)
        except OSError as error:
            self.close_connection = True
            self.answer(400, str(error).encode())
            return
        self.answer(204)

    def write(self, chunk):
        self.wfile.write(b"%x\r\n%s\r\n" % (len(chunk), chunk))
        self.wfile.flush()

    def event(self, **fields):
        self.write(json.dumps(fields).encode() + b"\n")

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        process = subprocess.Popen(
            ["/bin/sh", "-c", request["command"]],
            cwd=Path.home(),
            env=ENVIRONMENT | request["env"],
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        events = queue.Queue(maxsize=256)

        def pump(name, stream):
            while chunk := stream.read1(CHUNK_BYTES):
                events.put({"type": name, "data": base64.b64encode(chunk).decode()})

        pumps = [
            threading.Thread(target=pump, args=("stdout", process.stdout), daemon=True),
            threading.Thread(target=pump, args=("stderr", process.stderr), daemon=True),
        ]

        def finish():
            code = process.wait()
            for thread in pumps:
                thread.join(DRAIN_SECONDS)
            events.put({"type": "exit", "code": code if code >= 0 else 128 - code})

        for thread in [*pumps, threading.Thread(target=finish, daemon=True)]:
            thread.start()
        self.send_response(200)
        self.send_header("content-type", "application/x-ndjson")
        self.send_header("transfer-encoding", "chunked")
        self.end_headers()
        try:
            self.event(type="ping")
            while True:
                try:
                    event = events.get(timeout=PING_SECONDS)
                except queue.Empty:
                    event = {"type": "ping"}
                self.event(**event)
                if event["type"] == "exit":
                    break
            self.write(b"")
        except OSError:
            self.close_connection = True
            os.killpg(process.pid, signal.SIGKILL)


ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

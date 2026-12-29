import json, subprocess
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["content-length"]))
        ran = subprocess.run(["bash", "-c", body.decode()], capture_output=True, text=True)
        answer = json.dumps({"exit_code": ran.returncode, "stdout": ran.stdout, "stderr": ran.stderr}).encode()
        self.send_response(200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"up")


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()

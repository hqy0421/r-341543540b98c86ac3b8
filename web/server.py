"""Loopback-only HTTP adapter for the operator desk and sealed reader."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from catalog.fields import InputError, decode
from policy.headers import document_headers

STATIC = Path(__file__).parent / "static"
FILES = {
    "desk.html": "text/html; charset=utf-8",
    "desk.css": "text/css; charset=utf-8",
    "desk.js": "text/javascript; charset=utf-8",
    "views.js": "text/javascript; charset=utf-8",
    "controls.js": "text/javascript; charset=utf-8",
    "observer.js": "text/javascript; charset=utf-8",
}


class NotFound(LookupError):
    pass


class ReviewServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, desk, port):
        self.desk = desk
        super().__init__(("127.0.0.1", port), ReviewHandler)

    @property
    def origin(self):
        return f"http://127.0.0.1:{self.server_port}"


class ReviewHandler(BaseHTTPRequestHandler):
    server_version = "PolicyPreview/1"

    def log_message(self, pattern, *args):
        if getattr(self.server, "verbose", False):
            super().log_message(pattern, *args)

    def send_bytes(self, status, body, headers):
        self.send_response(status)
        headers = {"X-Content-Type-Options": "nosniff", "Cache-Control": "no-store", **headers}
        for key, value in headers.items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, result):
        content = json.dumps(result, ensure_ascii=False, allow_nan=False).encode("utf-8")
        self.send_bytes(status, content, {"Content-Type": "application/json; charset=utf-8"})

    def parts(self):
        if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
            raise InputError("host", "open the printed loopback address")
        parsed = urlsplit(self.path)
        if parsed.netloc or parsed.query or parsed.fragment:
            raise NotFound("unknown local path")
        return parsed.path.strip("/").split("/") if parsed.path.strip("/") else []

    def body(self):
        origin = self.headers.get("Origin")
        if origin is not None and origin != self.server.origin:
            raise InputError("origin", "use the local review desk")
        if self.headers.get_content_type() != "application/json":
            raise InputError("body", "expected application/json")
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or not 0 < int(length) <= 1_000_000:
            raise InputError("body", "invalid body length")
        return decode(self.rfile.read(int(length)).decode("utf-8"), "body")

    def local_file(self, leaf):
        if leaf not in FILES:
            raise NotFound("unknown desk asset")
        headers = {"Content-Type": FILES[leaf]}
        if leaf == "desk.html":
            headers.update(document_headers(("script", "style", "data")))
        return (STATIC / leaf).read_bytes(), headers

    def retrieve(self):
        parts = self.parts()
        if not parts:
            self.send_bytes(200, *self.local_file("desk.html"))
            return
        if parts == ["favicon.ico"]:
            self.send_bytes(204, b"", {})
            return
        if len(parts) == 2 and parts[0] == "static":
            self.send_bytes(200, *self.local_file(parts[1]))
            return
        desk = self.server.desk
        with desk.lock:
            if parts[0] == "api":
                result = desk.read(parts[1:])
            elif parts[0] == "preview":
                body, headers = desk.preview(parts[1:])
            elif parts[0] == "sealed":
                body, headers = desk.sealed(parts[1:])
            elif parts[0] == "download" and len(parts) == 2:
                body, headers = desk.download(parts[1])
            elif parts[0] == "reader" and len(parts) == 2:
                location = desk.reader_location(parts[1])
            else:
                raise NotFound("unknown local resource")
        if parts[0] == "api":
            self.send_json(200, result)
        elif parts[0] == "reader":
            self.send_bytes(302, b"", {"Location": location})
        else:
            self.send_bytes(200, body, headers)

    def mutate(self):
        parts = self.parts()
        if not parts or parts[0] != "api":
            raise NotFound("unknown operation")
        payload = self.body()
        with self.server.desk.lock:
            result = self.server.desk.change(parts[1:], payload)
        self.send_json(200, result)

    def handle_request(self, action):
        try:
            action()
        except NotFound as error:
            self.send_json(404, {"error": str(error)})
        except InputError as error:
            self.send_json(422, {"field": error.field, "error": error.detail})
        except UnicodeError:
            self.send_json(400, {"error": "expected UTF-8 text"})
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            return

    def do_GET(self):
        self.handle_request(self.retrieve)

    def do_POST(self):
        self.handle_request(self.mutate)

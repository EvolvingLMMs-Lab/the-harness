"""Loopback preview of the visual study. No private/public key files are served."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent
FILES = {"index.html": "text/html", "look.css": "text/css"}
FILES.update({f"{name}.mjs": "text/javascript" for name in
              ("atlas", "field", "seeds", "paint", "portrait", "look")})
ASSETS = {name: (ROOT / name, content_type) for name, content_type in FILES.items()}


class Look(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.headers.get("Host") not in ("127.0.0.1:18764", "localhost:18764"):
            self.send_error(403)
            return
        name = urlsplit(self.path).path[1:] or "index.html"
        entry = ASSETS.get(name)
        if entry is None:
            self.send_error(404)
            return
        path, content_type = entry
        if not path.is_file():
            self.send_error(404)
            return
        data = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", content_type + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy",
                         "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
                         "base-uri 'none'; object-src 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    ThreadingHTTPServer(("127.0.0.1", 18764), Look).serve_forever()

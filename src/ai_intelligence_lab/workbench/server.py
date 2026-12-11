"""A small local web server for the workbench, on the standard library only.

It listens on the loopback address and answers GET requests only. The one page it
serves is a fixed file, and every other reply comes from ``api.route``. No part of
a request is ever used as a file path.

    python -m ai_intelligence_lab.workbench.server
"""

import argparse
import json
import sys
from collections.abc import Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ai_intelligence_lab.workbench.api import route
from ai_intelligence_lab.workbench.export import export_csv

HOST = "127.0.0.1"
PORT = 8000
INDEX = Path(__file__).parent / "static" / "index.html"
DEMO = Path(__file__).parent / "static" / "demo.html"
SECURITY_POLICY = (
    "default-src 'none'; script-src 'unsafe-inline'; "
    "style-src 'unsafe-inline'; connect-src 'self'"
)


class Handler(BaseHTTPRequestHandler):
    server_version = "Workbench"

    def do_GET(self) -> None:
        path = self.path.split("?", 1)[0]
        if path in ("/", "/index.html"):
            self._page(INDEX)
        elif path == "/demo":
            self._page(DEMO)
        elif path == "/api/export.csv":
            self._send(*export_csv(self.path))
        elif path.startswith("/api/"):
            status, data = route(self.path)
            body = json.dumps(data, allow_nan=False).encode("utf-8")
            self._send(status, "application/json; charset=utf-8", body)
        else:
            self._send(404, "text/plain; charset=utf-8", b"not found")

    def _page(self, page: Path) -> None:
        try:
            body = page.read_bytes()
        except OSError:
            self._send(503, "text/plain; charset=utf-8", b"the page is missing")
            return
        self._send(200, "text/html; charset=utf-8", body)

    def _send(
        self, status: int, content_type: str, body: bytes, filename: str | None = None
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        if filename is not None:
            self.send_header(
                "Content-Disposition", f'attachment; filename="{filename}"'
            )
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", SECURITY_POLICY)
        self.end_headers()
        self.wfile.write(body)


def make_server(port: int = PORT) -> ThreadingHTTPServer:
    """A server bound to the loopback address; port 0 picks a free port."""
    return ThreadingHTTPServer((HOST, port), Handler)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m ai_intelligence_lab.workbench.server",
        description="Serve the workbench on this computer only.",
    )
    parser.add_argument("--port", type=int, default=PORT)
    args = parser.parse_args(argv)
    server = make_server(args.port)
    print(f"workbench: http://{HOST}:{server.server_address[1]}/  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())

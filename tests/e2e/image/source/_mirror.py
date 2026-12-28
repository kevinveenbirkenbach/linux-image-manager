import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

HKP_LOOKUP = "/pks/lookup"


class Mirror:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.keys: dict[str, bytes] = {}
        self.requests: list[str] = []
        self._server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._server.mirror = self
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self._server.server_address[1]}/"

    @property
    def keyserver(self) -> str:
        return f"hkp://127.0.0.1:{self._server.server_address[1]}"

    def key_lookups(self) -> list[str]:
        return [path for path in self.requests if path.startswith(HKP_LOOKUP)]

    def lookup(self, request_path: str) -> bytes | None:
        parts = urlsplit(request_path)
        if parts.path != HKP_LOOKUP:
            return self.files.get(parts.path.lstrip("/"))
        searches = parse_qs(parts.query).get("search", [])
        wanted = searches[0].removeprefix("0x").upper() if searches else ""
        return next(
            (armored for fpr, armored in self.keys.items() if wanted and fpr.endswith(wanted)),
            None,
        )


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        mirror: Mirror = self.server.mirror
        mirror.requests.append(self.path)
        body = mirror.lookup(self.path)
        if body is None:
            self.send_error(404)
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: object) -> None:
        return

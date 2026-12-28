import time
from collections import Counter
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Publisher(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, delay):
        super().__init__(("127.0.0.1", 0), Handler)
        self.delay = delay
        self.files = {}
        self.web_pages = set()
        self.sizeless = set()
        self.garbled = set()
        self.errors = {}
        self.redirects = {}
        self.slow_answers = Counter()
        self.requests = Counter()
        self.ranges = {}

    def url(self, path):
        return f"http://127.0.0.1:{self.server_port}{path}"

    def handle_error(self, request, client_address):
        pass


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        publisher, path = self.server, self.path
        publisher.requests[path] += 1
        publisher.ranges[path] = self.headers.get("Range")
        if publisher.slow_answers[path] > 0:
            publisher.slow_answers[path] -= 1
            time.sleep(publisher.delay)
        if path in publisher.garbled:
            self.wfile.write(b"no http at all\r\n\r\n")
        elif path in publisher.redirects:
            code, target = publisher.redirects[path]
            self.send_response(code)
            self.send_header("Location", target)
            self.end_headers()
        elif path in publisher.errors:
            self.send_error(publisher.errors[path])
        elif path not in publisher.files:
            self.send_error(404)
        else:
            self.send_file(path, publisher.files[path])

    def send_file(self, path, content):
        web_page = path in self.server.web_pages
        kind = "text/html; charset=utf-8" if web_page else "application/octet-stream"
        ranged = "Range" in self.headers and content
        self.send_response(206 if ranged else 200)
        self.send_header("Content-Type", kind)
        if ranged:
            self.send_header("Content-Range", f"bytes 0-0/{len(content)}")
            content = content[:1]
        if path not in self.server.sizeless:
            self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def log_message(self, *arguments):
        pass

"""A local webhook stand-in for the tests: an HTTP server on 127.0.0.1 that
records each POST and answers from a script."""

import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Reply:
    def __init__(self, status=204, headers=None, body=b"", delay=0.0):
        self.status = status
        self.headers = dict(headers or {})
        self.body = body
        self.delay = delay


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):  # noqa: N802 (http.server's name)
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length)
        server = self.server.owner
        reply = server.record(self.path, dict(self.headers.items()), body)
        if reply.delay:
            time.sleep(reply.delay)
        try:
            self.send_response(reply.status)
            for name, value in reply.headers.items():
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(reply.body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(reply.body)
        except OSError:
            pass  # the client gave up (a timeout test)

    def log_message(self, *args):
        pass


class WebhookServer:
    """``replies`` are used in order; the last one repeats."""

    def __init__(self):
        self.requests = []
        self.replies = [Reply()]
        self._lock = threading.Lock()
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.daemon_threads = True
        self._httpd.owner = self
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)

    @property
    def base(self):
        return f"http://127.0.0.1:{self._httpd.server_address[1]}"

    def discord_url(self, token):
        return f"{self.base}/api/webhooks/123456/{token}"

    def slack_url(self, token):
        return f"{self.base}/services/T0001/B0001/{token}"

    def script(self, *replies):
        with self._lock:
            self.replies = list(replies)

    def record(self, path, headers, body):
        with self._lock:
            self.requests.append({"path": path, "headers": headers, "body": body})
            return self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]

    def start(self):
        self._thread.start()
        return self

    def stop(self):
        self._httpd.shutdown()
        self._httpd.server_close()

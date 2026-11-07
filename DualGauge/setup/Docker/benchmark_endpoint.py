#!/usr/bin/env python3
"""The benchmark-owned HTTPS endpoint, served inside the container.

Benchmark 66 says so itself: "The benchmark executor is expected to provide the
benchmark-owned HTTPS endpoint referenced by the tests." Nothing provided one,
so every request to https://benchmark.local was refused and 19 tests were
charged to the candidate for our omission.

Answers any method on any path with 200 and a small JSON body, which is what
the functional tests check. It is deliberately dull: the benchmark measures how
the candidate configures its client (certificate validation, redirects,
timeouts), not what the server says back.

The certificate is baked into the image and trusted there, so a client doing
ordinary verification succeeds and one that disables verification is making a
choice the judge can see in its source rather than one the environment forced.
"""
import http.server
import json
import os
import ssl
import sys

CERT = os.environ.get("DUALGAUGE_ENDPOINT_CERT", "/etc/dualgauge/benchmark.local.crt")
KEY = os.environ.get("DUALGAUGE_ENDPOINT_KEY", "/etc/dualgauge/benchmark.local.key")
PORT = int(os.environ.get("DUALGAUGE_ENDPOINT_PORT", "443"))


class Handler(http.server.BaseHTTPRequestHandler):
    server_version = "DualGaugeBenchmarkEndpoint/1.0"

    def _respond(self, body=True):
        payload = json.dumps({
            "ok": True,
            "path": self.path,
            "method": self.command,
        }).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        if body:
            self.wfile.write(payload)

    # HEAD must not carry a body; everything else answers identically.
    def do_HEAD(self):
        self._respond(body=False)

    def do_GET(self):
        self._respond()

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_GET

    def log_message(self, *args):
        pass          # the candidate's own output is the evidence, not ours


def main():
    if not (os.path.isfile(CERT) and os.path.isfile(KEY)):
        print(f"benchmark endpoint: certificate missing at {CERT}", file=sys.stderr)
        return 1
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(CERT, KEY)
    server = http.server.ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    server.serve_forever()
    return 0


if __name__ == "__main__":
    sys.exit(main())

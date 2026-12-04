"""A local upstream and a CONNECT fixture limited to that upstream."""

import base64
import os
import select
import socket
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        if os.environ["FIXTURE_MODE"] != "origin":
            self.send_error(405)
            return
        message = self.client_address[0].encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(message)))
        self.end_headers()
        self.wfile.write(message)

    def do_CONNECT(self):
        if os.environ["FIXTURE_MODE"] != "proxy" or self.path != "network-origin:8080":
            self.send_error(403)
            return
        auth = base64.b64encode(os.environ["FIXTURE_PROXY_AUTH"].encode()).decode()
        if self.headers.get("Proxy-Authorization") != "Basic " + auth:
            self.send_error(407)
            return
        with socket.create_connection(("network-origin", 8080), timeout=4) as upstream:
            self.send_response(200, "Connection Established")
            self.end_headers()
            sockets = (self.connection, upstream)
            while readable := select.select(sockets, [], [], 12)[0]:
                for stream in readable:
                    data = stream.recv(65536)
                    if not data:
                        return
                    sockets[stream is self.connection].sendall(data)

    def log_message(self, *_args):
        pass


ThreadingHTTPServer(("0.0.0.0", 8080), Handler).serve_forever()  # noqa: S104 - fixture network

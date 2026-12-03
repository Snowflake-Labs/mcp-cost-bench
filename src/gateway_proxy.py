"""Localhost pass-through to Cortex AI Gateway that removes one anthropic-beta value.

The gateway serves tool search without a beta header but rejects the value
"advanced-tool-use-2025-11-20", which Claude Code 2.1.332 sends with it. Without this
the request fails and Claude Code retries with no tools. Everything else, including
the request body, the other beta values and the streamed response, is forwarded as is.

  python src/gateway_proxy.py <gateway host> <port>
"""
import http.client
import http.server
import sys

HOST, PORT = sys.argv[1], int(sys.argv[2])
DROP = {"advanced-tool-use-2025-11-20"}
HOP = {"host", "content-length", "connection", "transfer-encoding", "keep-alive"}


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP}
        for k in list(headers):
            if k.lower() == "anthropic-beta":
                kept = [b for b in headers[k].split(",") if b.strip() not in DROP]
                if kept:
                    headers[k] = ",".join(kept)
                else:
                    del headers[k]
        upstream = http.client.HTTPSConnection(HOST, timeout=900)
        upstream.request("POST", self.path, body=body, headers=headers)
        r = upstream.getresponse()
        self.send_response(r.status)
        for k, v in r.getheaders():
            if k.lower() not in HOP:
                self.send_header(k, v)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        while chunk := r.read1(65536):
            self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
            self.wfile.flush()
        self.wfile.write(b"0\r\n\r\n")
        upstream.close()

    def log_message(self, *args):
        pass


http.server.ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()

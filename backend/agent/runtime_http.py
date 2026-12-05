"""AgentCore HTTP contract adapter; hosting and forwarded identity require verification."""
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def handler_for(boundary):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass  # raw request paths/headers must not enter logs

        def do_GET(self):
            if self.path != "/ping": return self._reply(404, {"code": "NOT_FOUND"})
            self._reply(200, {"status": "Healthy"})

        def do_POST(self):
            if self.path != "/invocations": return self._reply(404, {"code": "NOT_FOUND"})
            try:
                length = int(self.headers.get("Content-Length", "0"))
                if not 0 < length <= 16384: raise ValueError()
                payload = json.loads(self.rfile.read(length))
                result = boundary.invoke({"verified_bearer": self.headers.get("Authorization", "").removeprefix("Bearer ")}, payload)
                self._reply(200, result)
            except (ValueError, PermissionError):
                self._reply(403, {"code": "DENIED"})
            except Exception:
                self._reply(500, {"code": "AGENT_UNAVAILABLE"})

        def _reply(self, code, body):
            raw = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    return Handler


def serve(boundary, host="0.0.0.0", port=8080):
    ThreadingHTTPServer((host, port), handler_for(boundary)).serve_forever()

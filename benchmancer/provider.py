"""Host-side Chat Completions gateway. Only the host knows the upstream URL and key."""

import http.server
import json
import os
import socketserver
import threading
import urllib.error
import urllib.request


class Request(http.server.BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if self.path != "/v1/chat/completions":
            return self.send_error(404)
        self.connection.settimeout(15)
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if not 0 < n <= 2000000:
                return self.send_error(413)
            data = json.loads(self.rfile.read(n))
            request = self.server.payload(data)
            rec = {
                "settings": self.server.settings,
                "messages": len(request["messages"]),
                "tools": [tool["function"]["name"] for tool in request.get("tools", [])],
            }
        except (ValueError, KeyError, TypeError):
            return self.send_error(400)
        headers = {"Content-Type": "application/json"}
        if os.getenv("QUALITY_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["QUALITY_API_KEY"]
        with self.server.lock:
            if len(self.server.trace) >= self.server.limit:
                self.server.exhausted = True
                return self.send_error(403, "Model call budget exhausted")
            self.server.trace.append(rec)
        query = urllib.request.Request(self.server.url, json.dumps(request).encode(), headers=headers)
        try:
            with urllib.request.urlopen(query, timeout=180) as response:
                self.send_response(200)
                self.send_header("Content-Type", response.headers["Content-Type"])
                self.end_headers()
                lines = response if request["stream"] else [response.read()]
                for line in lines:
                    self.wfile.write(line)
                    if request["stream"] and not line.startswith(b"data:"):
                        continue
                    raw = line.removeprefix(b"data:").strip()
                    if not raw or raw == b"[DONE]":
                        continue
                    chunk = json.loads(raw)
                    if chunk.get("usage"):
                        rec["usage"] = chunk["usage"]
                    for choice in chunk.get("choices", []):
                        if choice.get("finish_reason"):
                            rec["finish"] = choice["finish_reason"]
        except (ConnectionResetError, BrokenPipeError):
            rec["cancelled"] = True
        except (OSError, ValueError) as exc:
            rec["error"] = str(exc)
            self.send_error(400, "Inference endpoint failed")


class Gateway(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True

    def __init__(self, path, url, model, settings, limit):
        super().__init__(str(path), Request)
        self.url = url.rstrip("/") + "/v1/chat/completions"
        self.model = model
        self.settings = settings
        self.limit = limit
        self.lock = threading.Lock()
        self.exhausted = False
        self.trace = []

    def payload(self, data):
        messages = data["messages"]
        if not isinstance(messages, list) or not messages:
            raise ValueError("empty messages")
        result = dict(messages=messages, model=self.model, stream=bool(data.get("stream")), **self.settings)
        if result["stream"]:
            result["stream_options"] = {"include_usage": True}
        if data.get("tools"):
            result["tools"] = data["tools"]
        return result

    def __enter__(self):
        threading.Thread(target=self.serve_forever, daemon=True).start()
        return self

    def __exit__(self, *args):
        self.shutdown()
        self.server_close()

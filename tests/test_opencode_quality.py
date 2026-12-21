"""Offline harness checks. No external API or OpenCode installation required."""

import http.client
import json
import socket
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from benchmancer.opencode import changes, config
from benchmancer.provider import Gateway
from benchmancer.repairs import CASES, validate, write_tree


class TestOpenCode(unittest.TestCase):
    def test_isolate_changes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {"module.py": b"initial", "tests/test.py": b"tests"}
            write_tree(root, files)
            self.assertEqual(changes(root, files), {})
            (root / "module.py").write_bytes(b"edited")
            self.assertEqual(changes(root, files), {"module.py": b"edited"})
            (root / "tests/test.py").unlink()
            (root / "another").symlink_to("/etc")
            diff = changes(root, files)
            self.assertEqual(diff, {"module.py": b"edited", "another": None, "tests/test.py": None})

    def test_provider_settings_and_network(self):
        options = config(8192)
        self.assertEqual(options["enabled_providers"], ["bench"])
        self.assertEqual(options["provider"]["bench"]["models"]["local"]["limit"]["output"], 8192)
        self.assertEqual(options["permission"]["*"], "deny")

    def test_fixtures_are_pinned(self):
        self.assertEqual(len({case.repo for case in CASES.values()}), 3)
        for case in CASES.values():
            self.assertRegex(case.fix, "^[0-9a-f]{40}$")
            self.assertNotIn(case.fix, case.prompt)

    def test_baseline_requires_reproduction(self):
        checks = [{"ok": True, "exit": 0, "counts": {"passed": 5}}] * 3
        with patch("benchmancer.repairs.test_tree", side_effect=checks), self.assertRaises(RuntimeError):
            validate(CASES["indexed-set"], {}, {}, {}, "mock")

    def test_gateway_overrides_client_and_counts_sse_once(self):
        seen = []

        class Fake(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                seen.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                self.wfile.write(
                    b': keep-alive\n\ndata: {"choices":[{"finish_reason":"stop"}],'
                    b'"usage":{"completion_tokens":9}}\n\ndata: [DONE]\n\n'
                )

        def chat(sock):
            client = http.client.HTTPConnection("localhost", timeout=4)
            client.sock = socket.socket(socket.AF_UNIX)
            client.sock.settimeout(4)
            client.sock.connect(str(sock))
            client.request(
                "POST",
                "/v1/chat/completions",
                json.dumps(
                    {
                        "messages": [{"role": "user", "content": "hi"}],
                        "model": "other",
                        "temperature": 1,
                        "max_tokens": 1,
                        "reasoning_effort": "max",
                        "stream": True,
                    }
                ),
            )
            reply = client.getresponse()
            reply.read()
            client.close()
            return reply.status

        with tempfile.TemporaryDirectory() as tmp, HTTPServer(("127.0.0.1", 0), Fake) as httpd:
            threading.Thread(target=httpd.handle_request, daemon=True).start()
            sock = Path(tmp) / "proxy"
            settings = {"temperature": 0, "max_tokens": 8192, "reasoning_effort": "low"}
            with Gateway(sock, f"http://127.0.0.1:{httpd.server_port}", "target", settings, 1) as proxy:
                self.assertEqual(chat(sock), 200)
                self.assertEqual(chat(sock), 403)
                self.assertTrue(proxy.exhausted)
                self.assertEqual(proxy.trace[0]["usage"]["completion_tokens"], 9)
                self.assertEqual(proxy.trace[0]["finish"], "stop")
            self.assertEqual(seen[0]["model"], "target")
            for key, value in settings.items():
                self.assertEqual(seen[0][key], value)

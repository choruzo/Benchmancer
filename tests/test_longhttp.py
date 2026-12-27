"""Offline stream parsing and bounded loopback tests."""
import io
import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from benchmancer import longcases as lc
from benchmancer import longhttp as http


def event(delta=None, finish=None, **extra):
    obj = {"id": "test", "choices": [{"index": 0, "delta": delta or {}, "finish_reason": finish}], **extra}
    return b"data: " + json.dumps(obj).encode() + b"\r\n\r\n"


def final(n=2, p=7680, cached=0, finish="stop"):
    return event(finish=finish, usage=dict(prompt_tokens=p, completion_tokens=n, total_tokens=p + n,
                 prompt_tokens_details=dict(cached_tokens=cached)), timings=dict(cache_n=cached, prompt_n=p-cached,
                 predicted_n=n, predicted_ms=25, predicted_per_second=80, prompt_ms=250, draft_n=4,
                 draft_n_accepted=2))


DONE = b"data: [DONE]\n\n"


class StreamTests(unittest.TestCase):
    def consume(self, data):
        result, events = {}, []
        http.consume(io.BytesIO(data), result, events, iter(range(50)).__next__)
        return result

    def test_content_reasoning_role_progress(self):
        data = (b": keep-alive\n\n" + event({"role": "assistant", "content": ""})
                + event(prompt_progress={"processed": 512}) + event({"reasoning_content": "private"})
                + event({"content": "ok"}) + final() + DONE)
        result = self.consume(data)
        self.assertEqual((result["first_ns"], result["visible_ns"], result["text"]), (2, 3, "ok"))
        self.assertNotIn("private", str(result))
        self.assertEqual(http.validate(result, 7680, 512), "ok")
        self.assertEqual(http.validate(result, 7679, 512), "prompt_mismatch")
        result["timings"]["draft_n_accepted"] = 10
        self.assertEqual(http.validate(result, 7680, 512), "bad_counters")

    def test_incomplete_streams_and_false_successes(self):
        for data in (event({"content": "answer"}), final(), DONE, b'data: {"error":"oops"}\n\n' + DONE,
                     final() + final() + DONE):
            with self.subTest(data=data), self.assertRaises(http.ProtocolError):
                self.consume(data)
        for data, reason in ((final(n=0) + DONE, "empty"),
                             (event({"content": "ok"}) + final(finish="length") + DONE, "truncated"),
                             (event({"tool_calls": [{}]}) + final(finish="tool_calls") + DONE, "unexpected_tool"),
                             (final(finish="cancel") + DONE, "cancelled")):
            self.assertEqual(http.validate(self.consume(data), 7680, 512), reason)

    def test_disconnect_requires_observed_intermediate_progress(self):
        pp = event(prompt_progress={"processed": 512, "total": 7680})
        for stage, stream in (("prefill", pp), ("decode", event({"content": "a"}) * 3)):
            with self.assertRaises(http.ProtocolError) as caught:
                http.consume(io.BytesIO(stream), {}, [], cancel=stage)
            self.assertEqual(caught.exception.status, "client_cancel")
        out = {}
        http.consume(io.BytesIO(event(prompt_progress={"processed": 7680, "total": 7680}) + final() + DONE),
                     out, [], cancel="prefill")
        self.assertEqual(out["finish"], "stop")
        whitespace = event({"content": " "}) * 3 + event({"content": "ok"}) + final() + DONE
        http.consume(io.BytesIO(whitespace), out, [], cancel="decode")
        self.assertEqual(out["text"], "   ok")

    def test_bad_json_and_structural_errors_are_classified(self):
        for data in (b"data: []\n\n", b"data: {bad}\n\n", event("x"), event({"content": 1}),
                     event(prompt_progress=[1]), event(prompt_progress={"processed": True}),
                     event(choices=[None]), event(choices=[{"index": False}]), event(usage="x", finish="stop"),
                     event(finish="stop", timings=[]), event(timings={"x": float("inf")}),
                     b'data: {"choices":[],"choices":[]}\n\n'):
            with self.subTest(data=data), self.assertRaises(http.ProtocolError) as caught:
                self.consume(data)
            self.assertEqual(caught.exception.status, "bad_stream")

    def test_counts_are_integers_and_objects(self):
        row = self.consume(event({"content": "ok"}) + final(n=1, p=1) + DONE)
        self.assertEqual(http.validate(row, 1, 1), "ok")
        for field in ("prompt_n", "predicted_n", "cache_n", "predicted_ms"):
            bad = dict(row, timings={**row["timings"], field: field != "cache_n"})
            self.assertEqual(http.validate(bad, 1, 1), "bad_counters")
        for field, value, reason in (("usage", "x", "bad_usage"), ("timings", [], "missing_timings"),
                                     ("usage", dict(row["usage"], prompt_tokens_details=[]), "bad_counters"),
                                     ("usage", dict(row["usage"], total_tokens=2.0), "bad_usage")):
            self.assertEqual(http.validate(dict(row, **{field: value}), 1, 1), reason)

    def test_inkling_none_reconciles_special_tokens_exactly_once(self):
        c = http.Client("http://127.0.0.1:8123", "m", "none", 10)
        with patch.object(c, "_tokens", side_effect=[[91, 92], [1, 2], [3, 91, 92]]), \
                patch.object(c, "decode", return_value="<|message_model|><|content_text|>"):
            c.configure({"engine_kind": "ik2"})
            self.assertEqual(c.chat([]), [1, 2, 91, 92])
            self.assertEqual(c.chat([]), [3, 91, 92])
        with self.assertRaises(ValueError):
            http.Client("https://example.com", "m", "none", 10)

    def test_engine_aliases_and_fresh_stream_ids(self):
        for engine, effort in (("ik2", "none"), ("ik2-metal", 0)):
            client = http.Client("http://127.0.0.1", "m", effort, 1)
            with patch.object(client, "_tokens", side_effect=[[91, 92], [1]]), \
                    patch.object(client, "decode", return_value="<|message_model|><|content_text|>"):
                client.configure({"engine": engine})
                self.assertEqual(client.chat([]), [1, 91, 92])
        row = {"server_id": "previous"}
        http.consume(io.BytesIO(final() + DONE), row, [])
        self.assertEqual(row["server_id"], "test")
        with self.assertRaisesRegex(http.ProtocolError, "request id changed"):
            self.consume(event({"content": "a"}, id="first") + final() + DONE)

    def test_http_statuses_and_deadline(self):
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                self.send_response(self.server.code)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                if self.server.code != 200:
                    if self.server.code == 422:
                        self.wfile.write(b"context full, private diagnostic")
                    return
                if self.server.body:
                    self.wfile.write(self.server.body)
                    return
                try:
                    for _ in range(20):
                        self.wfile.write(b": ping\n\n")
                        self.wfile.flush()
                        time.sleep(0.02)
                except OSError:
                    pass

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                c = http.Client(f"http://127.0.0.1:{server.server_port}", "m", "none", 0.12)
                case = lc.Prepared({"case_id": "c", "reserve": 512, "prompt_n": 7680}, [], [])
                server.body = b""
                for code in (413, 422, 429, 503, 200):
                    server.code = code
                    row, _ = c.stream(case, "r", threading.Barrier(1))
                    self.assertEqual(row["status"], {422: "context_limit", 200: "timeout"}.get(code, f"http_{code}"))
                    self.assertNotIn("private diagnostic", str(row))
                    self.assertTrue(row["submitted"])
                with self.assertRaises(TimeoutError):
                    c.json("/tokenize", {})
                c.timeout = 3
                for data, reason in ((event({"content": 2}), "bad_stream"),
                                     (event({"content": "ok"}) * 3, "client_cancel"),
                                     (event({"content": "ok"}) + final() + DONE, "ok")):
                    server.body = data
                    row, _ = c.stream(case, "r", threading.Barrier(1), cancel="decode")
                    self.assertEqual(row["status"], reason)
                broken = threading.Barrier(2)
                broken.abort()
                row, events = c.stream(case, "r", broken)
                self.assertEqual((row["status"], row["submitted"], events), ("barrier_timeout", False, []))
            finally:
                server.shutdown()
                thread.join()

    def test_dedicated_loopback_and_tokenizer_contract(self):
        for url in ("http://example.org", "http://localhost:81/path", "http://localhost?x",
                    "http://localhost#x", "http://user@localhost"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                http.Client(url, "m", "none", 10)
        client = http.Client("http://[::1]:1234", "m", "none", 1)
        for ids, count in (([True], 1), ([-1], 1), ([0], True), ("x", 1), ([1], 2)):
            with patch.object(client, "json", return_value={"tokens": ids, "count": count}):
                with self.assertRaisesRegex(http.ProtocolError, "tokenize"):
                    client.text("a")
        client.suffix = [11, 12]
        client.configure({"engine_kind": "other"})
        self.assertEqual(client.suffix, [])
        with patch.object(client, "_tokens", return_value=[1, 2]), patch.object(client, "decode", return_value="x"):
            with self.assertRaisesRegex(http.ProtocolError, "markers"):
                client.configure({"engine_kind": "ik2"})


if __name__ == "__main__":
    unittest.main()

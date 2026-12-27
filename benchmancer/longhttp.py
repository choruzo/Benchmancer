"""Loopback-only Tintero client for LongServe. One HTTP request, no retries."""
from __future__ import annotations

import http.client
import json
import math
import socket
import sys
import threading
import time
from contextlib import contextmanager
from urllib.parse import urlsplit

from .longcases import canonical


class ProtocolError(ValueError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def _error(response):
    body = response.read(4096).decode("utf-8", "replace")
    state = f"http_{response.status}"
    if response.status in (400, 413, 422) and "context" in body.lower():
        state = "context_limit"
    raise ProtocolError(state, f"HTTP {response.status}")


def _number(value):
    return type(value) in (float, int) and 0 <= value <= sys.float_info.max


def _object(value):
    if not isinstance(value, dict):
        raise ProtocolError("bad_stream", "expected a JSON object")
    return value


def _json(data):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate key")
        return dict(pairs)

    def finite(token):
        value = float(token)
        if not math.isfinite(value):
            raise ValueError("nonfinite number")
        return value

    try:
        return _object(json.loads(data, object_pairs_hook=unique, parse_constant=finite, parse_float=finite))
    except (ValueError, RecursionError) as exc:
        raise ProtocolError("bad_stream", "invalid JSON object") from exc


def _events(response):
    data = []
    for line in response:
        line = line.rstrip(b"\r\n")
        if not line:
            if data:
                yield b"\n".join(data)
                data.clear()
        elif line.startswith(b"data:"):
            data.append(line[5:].lstrip(b" "))
    raise ProtocolError("incomplete", "stream ended before [DONE]")


def consume(response, row, events, clock=time.monotonic_ns, *, cancel=None):
    """SSE framing is independent of TCP reads. Never save hidden reasoning."""
    row.pop("server_id", None)
    row.update(text="", first_ns=None, visible_ns=None, last_ns=None, finish=None, usage={}, timings={})
    visible = 0
    for data in _events(response):
        now = clock()
        if data == b"[DONE]":
            if row["finish"] is None or not row["usage"]:
                raise ProtocolError("incomplete", "[DONE] without finish and usage")
            events.append([now, "done", 0])
            return
        obj = _json(data)
        if "error" in obj:
            raise ProtocolError("stream_error", "server sent an error event")
        if "id" in obj and (not isinstance(obj["id"], str) or row.setdefault("server_id", obj["id"]) != obj["id"]):
            raise ProtocolError("bad_stream", "request id changed")
        if row["finish"] is not None:
            raise ProtocolError("bad_stream", "payload after finish")
        choices = obj.get("choices")
        if not isinstance(choices, list) or len(choices) != 1:
            raise ProtocolError("bad_stream", "expected one choice")
        choice = _object(choices[0])
        index = choice.get("index", 0)
        if type(index) is not int or index != 0:
            raise ProtocolError("bad_stream", "expected choice zero")
        delta = _object(choice.get("delta", {}))
        if obj.get("prompt_progress") is not None:
            pp = _object(obj["prompt_progress"])
            processed, total = pp.get("processed"), pp.get("total")
            if (type(processed) is not int or processed < 0
                    or (total is not None and (type(total) is not int or total < processed))):
                raise ProtocolError("bad_stream", "invalid prompt progress")
            events.append([now, "progress", processed])
            if cancel == "prefill" and total is not None and 0 < processed < total:
                raise ProtocolError("client_cancel", "disconnect during prefill")
        for name in ("reasoning_content", "tool_calls", "content"):
            part = delta.get(name)
            if part is not None and not isinstance(part, list if name == "tool_calls" else str):
                raise ProtocolError("bad_stream", "invalid delta type")
            if part:
                if row["first_ns"] is None:
                    row["first_ns"] = now
                row["last_ns"] = now
                if name == "content":
                    if part.strip():
                        visible += 1
                        if row["visible_ns"] is None:
                            row["visible_ns"] = now
                    row["text"] += part
                events.append([now, name, len(part)])
                if cancel == "decode" and visible == 3:
                    raise ProtocolError("client_cancel", "disconnect after three content deltas")
        if choice.get("finish_reason") is not None:
            if not isinstance(choice["finish_reason"], str):
                raise ProtocolError("bad_stream", "invalid finish reason")
            row.update(finish=choice["finish_reason"], usage=_object(obj.get("usage", {})),
                       timings=_object(obj.get("timings", {})))
            events.append([now, "finish", 0])


def validate(row, prompt, reserve):
    usage, t = row["usage"], row["timings"]
    if row["finish"] not in ("stop", "length", "tool_calls"):
        return "cancelled" if row["finish"] in ("cancel", "cancelled") else "bad_finish"
    if not isinstance(usage, dict):
        return "bad_usage"
    p, n, total = (usage.get(k) for k in ("prompt_tokens", "completion_tokens", "total_tokens"))
    if any(type(x) is not int for x in (p, n, total)) or p < 0 or not 0 <= n <= reserve or total != p + n:
        return "bad_usage"
    if p != prompt:
        return "prompt_mismatch"
    if not isinstance(t, dict) or not t:
        return "missing_timings"
    details = usage.get("prompt_tokens_details")
    if not isinstance(details, dict):
        return "bad_counters"
    cache, new, predicted = (t.get(k) for k in ("cache_n", "prompt_n", "predicted_n"))
    cached = details.get("cached_tokens")
    if (any(type(x) is not int for x in (cache, new, predicted, cached))
            or not 0 <= cache <= p or new != p - cache or cached != cache or predicted != n):
        return "bad_counters"
    for field in ("prompt_ms", "predicted_ms"):
        v = t.get(field)
        if not _number(v):
            return "bad_counters"
    if "draft_n" in t or "draft_n_accepted" in t:
        offered, accepted = t.get("draft_n"), t.get("draft_n_accepted")
        if type(offered) is not int or type(accepted) is not int or not 0 <= accepted <= offered:
            return "bad_counters"
    if row["finish"] == "length":
        return "truncated"
    if row["finish"] == "tool_calls":
        return "unexpected_tool"
    if not n or not row["text"].strip():
        return "empty"
    return "ok"


def _interrupt(sock):
    try:
        sock.shutdown(socket.SHUT_RDWR)
    except OSError:
        pass


class Client:
    def __init__(self, url, model, effort, timeout):
        parts = urlsplit(url)
        if (parts.scheme != "http" or parts.hostname not in ("127.0.0.1", "::1", "localhost")
                or parts.username is not None or parts.path not in ("", "/") or parts.query or parts.fragment):
            raise ValueError("use a dedicated loopback HTTP server root")
        if not _number(timeout) or not 0 < timeout <= threading.TIMEOUT_MAX:
            raise ValueError("timeout must be positive")
        self.host, self.port, self.timeout = parts.hostname, parts.port, timeout
        self.options = dict(model=model, temperature=0, reasoning_effort=effort, loop_guard=False)
        self.suffix = []

    def configure(self, engine):
        self.suffix = []
        # Tintero 75685722, Service.prepare: text-only Inkling requests with
        # thinking off append two special tokens after rendering. /tokenize
        # omits that suffix. Resolve the markers with this server's tokenizer.
        inkling = engine.get("engine_kind") == "ik2" or engine.get("engine") in ("ik2", "ik2-metal")
        if inkling and self.options["reasoning_effort"] in ("none", 0):
            markers = "<|message_model|><|content_text|>"
            ids = self._tokens(dict(content=markers, parse_special=True))
            if len(ids) != 2 or self.decode(ids) != markers:
                raise ProtocolError("bad_tokenizer", "unexpected Inkling segment markers")
            self.suffix = ids

    @contextmanager
    def _connection(self, timeout, start_ns):
        """One absolute budget, including slow responses that never go idle."""
        conn = http.client.HTTPConnection(self.host, self.port, timeout=timeout)
        timer = None
        try:
            conn.connect()
            remaining = timeout - (time.monotonic_ns() - start_ns) / 1e9
            if remaining <= 0:
                raise TimeoutError("request deadline exceeded")
            timer = threading.Timer(remaining, _interrupt, args=(conn.sock,))
            timer.daemon = True
            timer.start()
            yield conn
        except (ProtocolError, OSError, http.client.HTTPException) as exc:
            if isinstance(exc, ProtocolError) and exc.status == "client_cancel":
                raise
            if (time.monotonic_ns() - start_ns) / 1e9 >= timeout:
                raise TimeoutError("request deadline exceeded") from exc
            raise
        finally:
            if timer:
                timer.cancel()
            conn.close()
        if (time.monotonic_ns() - start_ns) / 1e9 >= timeout:
            raise TimeoutError("request deadline exceeded")

    def json(self, path, body=None, timeout=None):
        limit = self.timeout if timeout is None else timeout
        if not _number(limit) or not 0 < limit <= threading.TIMEOUT_MAX:
            raise ValueError("invalid timeout")
        data = None if body is None else canonical(body).encode()
        with self._connection(limit, time.monotonic_ns()) as conn:
            conn.request("GET" if data is None else "POST", path, data, {"Content-Type": "application/json"})
            with conn.getresponse() as response:
                if response.status != 200:
                    _error(response)
                return _json(response.read())

    def _tokens(self, request):
        result = self.json("/tokenize", request)
        ids = result.get("tokens")
        if (not isinstance(ids, list) or type(result.get("count")) is not int or result["count"] != len(ids)
                or any(type(i) is not int or not 0 <= i < 2**32 for i in ids)):
            raise ProtocolError("bad_tokenizer", "inconsistent /tokenize")
        return ids

    def text(self, text):
        return self._tokens(dict(content=text, parse_special=False))

    def decode(self, tokens):
        text = self.json("/detokenize", dict(tokens=tokens)).get("content")
        if not isinstance(text, str):
            raise ProtocolError("bad_tokenizer", "inconsistent /detokenize")
        return text

    def chat(self, messages):
        ids = self._tokens(dict(self.options, messages=messages))
        if self.suffix and ids[-len(self.suffix):] != self.suffix:
            ids.extend(self.suffix)
        return ids

    def stream(self, case, rid, barrier, cancel=None, delay_ms=0):
        payload = canonical(dict(self.options, messages=case.messages, max_tokens=case.meta["reserve"],
                                 stream=True, return_progress=True)).encode()
        row = dict(rid=rid, case_id=case.meta["case_id"], status="infrastructure", submitted=False,
                   text="", timings={}, usage={})
        events = []
        try:
            barrier.wait(timeout=self.timeout)
        except threading.BrokenBarrierError:
            now = time.monotonic_ns()
            return dict(row, start_ns=now, end_ns=now, status="barrier_timeout"), events
        if delay_ms:
            time.sleep(delay_ms / 1000)
        row["start_ns"] = time.monotonic_ns()
        try:
            with self._connection(self.timeout, row["start_ns"]) as conn:
                conn.request("POST", "/v1/chat/completions", payload, {"Content-Type": "application/json"})
                row["submitted"] = True
                with conn.getresponse() as response:
                    if response.status != 200:
                        _error(response)
                    if response.headers.get_content_type() != "text/event-stream":
                        raise ProtocolError("bad_stream", "expected text/event-stream")
                    consume(response, row, events, cancel=cancel)
            row["status"] = validate(row, case.meta["prompt_n"], case.meta["reserve"])
        except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as exc:
            status = "timeout" if isinstance(exc, TimeoutError) else "infrastructure"
            row.update(status=getattr(exc, "status", status), error=type(exc).__name__)
        finally:
            row["end_ns"] = time.monotonic_ns()
        return row, events

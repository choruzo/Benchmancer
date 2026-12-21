"""Shared plumbing for the opt-in, versioned suites (contracts, recovery, long context).

Nothing here is used by the original 50-task benchmark. Each suite writes its
own JSONL file, one self-contained row per attempt, and refuses to append to
an existing file so a run can never mix protocols.
"""

import hashlib
import json
import os
import time
import urllib.error
import urllib.request

from .cases import canonical


class Rejected(Exception):
    """The backend refused the request itself (HTTP 4xx): an unsupported feature, not an agent failure."""


class Infrastructure(Exception):
    """Network, timeout or server error. Never counted against the model."""


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Backend:
    """A Chat Completions endpoint. ``transport`` replaces HTTP in tests."""

    def __init__(self, url, model, settings, *, timeout=180, transport=None):
        self.url = url.rstrip("/") if url else url
        self.model = model
        self.settings = dict(settings)
        self.timeout = timeout
        self.transport = transport

    def post(self, path, payload):
        if self.transport:
            return self.transport(path, payload)
        headers = {"Content-Type": "application/json"}
        if os.getenv("QUALITY_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["QUALITY_API_KEY"]
        request = urllib.request.Request(self.url + path, data=canonical(payload).encode(), headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return json.load(response)
        except urllib.error.HTTPError as exc:
            detail = exc.read(2048).decode(errors="replace")
            if 400 <= exc.code < 500 and exc.code not in (401, 403, 408, 429):
                raise Rejected(f"HTTP {exc.code}: {detail}") from None
            raise Infrastructure(f"HTTP {exc.code}: {detail}") from None
        except (OSError, ValueError) as exc:
            raise Infrastructure(str(exc)) from None

    def chat(self, payload):
        started = time.monotonic()
        response = self.post("/v1/chat/completions", {"model": self.model, **self.settings, **payload})
        if not isinstance(response, dict) or not response.get("choices"):
            raise Infrastructure("response without choices")
        return response, round(time.monotonic() - started, 3)

    def count(self, payload):
        """Prompt tokens with the server tokenizer and chat template, or None if unavailable."""
        return self.tokens(payload)[0]

    def tokens(self, payload):
        """``(count, method)``. Tries a chat-aware ``/tokenize``, then llama.cpp ``/apply-template``."""
        try:
            reply = self.post("/tokenize", dict(payload, **self.settings))
            if isinstance(reply, dict) and type(reply.get("count")) is int:
                return reply["count"], "tokenize_messages"
        except (Rejected, Infrastructure):
            pass
        try:
            prompt = self.post("/apply-template", {"messages": payload["messages"]}).get("prompt")
            reply = self.post("/tokenize", {"content": prompt, "add_special": True, "parse_special": True})
            tokens = reply.get("tokens") if isinstance(reply, dict) else None
            if isinstance(prompt, str) and isinstance(tokens, list):
                return len(tokens), "apply_template"
        except (Rejected, Infrastructure, AttributeError):
            pass
        return None, None

    def context_limit(self):
        """``(tokens, source)`` from llama.cpp ``/props``, or ``(None, None)``."""
        try:
            request = urllib.request.Request(self.url + "/props") if not self.transport else None
            props = self.transport("/props", None) if self.transport else json.load(
                urllib.request.urlopen(request, timeout=30))
            n_ctx = props["default_generation_settings"]["n_ctx"]
            return (n_ctx, "props") if type(n_ctx) is int else (None, None)
        except (OSError, ValueError, KeyError, TypeError, Rejected, Infrastructure):
            return None, None


def usage(response):
    raw = response.get("usage") if isinstance(response, dict) else None
    raw = raw if isinstance(raw, dict) else {}
    return {k: raw[k] for k in ("prompt_tokens", "completion_tokens") if type(raw.get(k)) is int}


def write_rows(path, rows):
    """Create the file exclusively and write one canonical row per line, flushing each."""
    with open(path, "x", encoding="utf-8") as out:
        for row in rows:
            print(canonical(row), file=out, flush=True)
            yield row


def read_rows(path, suite, version=None):
    rows = []
    with open(path, encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            if row.get("suite") != suite:
                raise ValueError(f"{path}: not a {suite} run")
            if version is not None and row.get("version") != version:
                raise ValueError(f"{path}: {suite} version {row.get('version')!r}, expected {version}")
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: empty run")
    return rows


def message_of(response):
    """The first choice's message, or Infrastructure if the server broke the protocol."""
    choices = response.get("choices") if isinstance(response, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    message = choice.get("message") if isinstance(choice, dict) else None
    if not isinstance(message, dict):
        raise Infrastructure("malformed response: no message object")
    calls = message.get("tool_calls")
    if calls is not None and not isinstance(calls, list):
        raise Infrastructure("malformed response: tool_calls is not a list")
    content = message.get("content")
    if content is not None and not isinstance(content, str):
        raise Infrastructure("malformed response: content is not a string")
    return message, choice.get("finish_reason")


def rate(passed, total):
    return f"{passed}/{total} ({passed / total:.0%})" if total else "—"

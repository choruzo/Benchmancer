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
        try:
            reply = self.post("/tokenize", dict(payload, **self.settings))
        except (Rejected, Infrastructure):
            return None
        count = reply.get("count") if isinstance(reply, dict) else None
        return count if type(count) is int else None


def usage(response):
    raw = response.get("usage") or {}
    return {k: raw[k] for k in ("prompt_tokens", "completion_tokens") if type(raw.get(k)) is int}


def write_rows(path, rows):
    """Create the file exclusively and write one canonical row per line, flushing each."""
    with open(path, "x", encoding="utf-8") as out:
        for row in rows:
            print(canonical(row), file=out, flush=True)
            yield row


def read_rows(path, suite):
    rows = []
    with open(path, encoding="utf-8") as source:
        for line in source:
            row = json.loads(line)
            if row.get("suite") != suite:
                raise ValueError(f"{path}: not a {suite} run")
            rows.append(row)
    if not rows:
        raise ValueError(f"{path}: empty run")
    return rows


def rate(passed, total):
    return f"{passed}/{total} ({passed / total:.0%})" if total else "—"

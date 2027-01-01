"""Offline exact-tokenizer codec built from Tintero's own frontend. No server.

The LongServe renderers need a codec with ``text()``, ``decode()`` and ``chat()``.
``longhttp.Client`` implements them with a running server's ``POST /tokenize``
and ``/detokenize``. This module returns the same ids without any server: it
loads Tintero's tokenizer and chat template from the GGUF metadata exactly as
``serve.server.gguf_frontend`` does for a config with ``tokenizer_from_model``,
and answers through Tintero's own ``Service.tokenize`` / ``Service.detokenize``
(``chat_prompt`` + ``render_ids``) bound to a minimal service object.

Only the standard library is imported here. Tintero's modules are imported
lazily from a user-supplied source tree (``--tintero-src``), so its environment
(``jinja2``, ``regex``) is needed only when the codec is built. The weights file
(``--gguf``) is opened for its metadata only. Every use runs with sockets
disabled: any attempt to open one raises ``NetworkRefused``.

    python -m benchmancer.tintero_codec render-ls02 --tintero-src SRC --gguf MODEL --corpus C --plan P
    python -m benchmancer.tintero_codec drift-ls02 --tintero-src SRC --gguf MODEL --corpus C --plan P
    python -m benchmancer.tintero_codec render-ladder --tintero-src SRC --gguf MODEL --corpus C --plan P
    python -m benchmancer.tintero_codec check-run --tintero-src SRC --gguf MODEL --corpus C RUN_DIR

``check-run`` re-renders every case of a closed LongServe run and compares its
``messages_sha256``, ``prompt_n`` and ``tokens_sha256`` with the run's cases.jsonl.
Use it with the collector release that produced the run (its ``longcases``).
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import socket
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

CODEC_VERSION = "tintero-codec-1"


class NetworkRefused(RuntimeError):
    """The offline codec tried to open a network connection."""


# --- no-network guard --------------------------------------------------------------------------------

def _refuse(*_args, **_kwargs):
    raise NetworkRefused("the offline Tintero codec never opens a socket")


class _RefusedSocket(socket.socket):
    def __init__(self, *_args, **_kwargs):  # noqa: D401 - a subclass keeps isinstance() and class bases working
        _refuse()


_GUARDED = ("socket", "create_connection", "create_server", "getaddrinfo", "gethostbyname", "socketpair", "fromfd")
_guard_lock = threading.RLock()
_guard_depth = 0
_guard_saved: dict = {}


@contextmanager
def no_network():
    """Disable socket creation and name resolution for the duration (reentrant)."""
    global _guard_depth
    with _guard_lock:
        if _guard_depth == 0:
            _guard_saved.clear()
            for name in _GUARDED:
                if hasattr(socket, name):
                    _guard_saved[name] = getattr(socket, name)
                    setattr(socket, name, _RefusedSocket if name == "socket" else _refuse)
        _guard_depth += 1
    try:
        yield
    finally:
        with _guard_lock:
            _guard_depth -= 1
            if _guard_depth == 0:
                for name, value in _guard_saved.items():
                    setattr(socket, name, value)
                _guard_saved.clear()


# --- Tintero loading ---------------------------------------------------------------------------------

def _json_roundtrip(obj):
    """What the server sees and what the client reads back (longhttp sends canonical JSON)."""
    return json.loads(json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False))


def load_server(tintero_src):
    """Import ``serve.server`` from a Tintero source tree, with sockets disabled."""
    root = Path(tintero_src).resolve()
    if not (root / "serve" / "server.py").is_file() or not (root / "tools" / "strata_tokenizer.py").is_file():
        raise ValueError("--tintero-src must be a Tintero source tree (serve/server.py, tools/strata_tokenizer.py)")
    loaded = sys.modules.get("serve")
    if loaded is not None and Path(getattr(loaded, "__file__", "") or "").resolve().parent.parent != root:
        raise ValueError("another 'serve' package is already imported")
    for path in (str(root / "tools"), str(root)):
        if path not in sys.path:
            sys.path.insert(0, path)
    with no_network():
        return importlib.import_module("serve.server")


def read_config(path):
    """The server's run config (it may be private: it is read, never copied)."""
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(cfg, dict):
        raise ValueError("the server config must be a JSON object")
    return cfg


class _Engine:
    """Only what Service.tokenize reads from the engine."""

    def __init__(self, max_context):
        self.max_context = max_context
        self.info = {}


class TinteroCodec:
    """``text``/``decode``/``chat`` as ``longhttp.Client`` returns them from a Tintero server.

    ``effort`` and ``model`` are the Client's request options (``longserve run
    --effort``/``--model``; LS-02 ``server_codec`` uses effort ``none``). ``config``
    is the server's run config: its ``reasoning_effort`` becomes the default level,
    as in ``serve.server.main``, and ``tokenizer_from_model`` must be true, since
    only the tokenizer embedded in the GGUF is reproduced here.
    """

    def __init__(self, tintero_src, gguf, config=None, effort="none", model=None):
        cfg = read_config(config) if config else {}
        if cfg and cfg.get("tokenizer_from_model") is not True:
            raise ValueError("the config does not serve the GGUF's embedded tokenizer (tokenizer_from_model)")
        server = load_server(tintero_src)
        started = time.monotonic()
        with no_network():
            env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
            for key in ("MAYA_PROMPT_MEMO", "MAYA_TURN_TRACE"):   # as serve.server.main copies them
                if key in env:
                    os.environ[key] = str(env[key])
            tok, template = server.gguf_frontend(Path(gguf))
            cfg = server.checked_config_effort(cfg, template, True) if cfg else cfg
            svc = object.__new__(server.Service)
            svc.tok, svc.template, svc.vision, svc.mcp = tok, template, None, None
            svc.model = cfg.get("model_name", "qwen4")
            svc.literals = server.literal_tags(getattr(tok, "special_tokens", None))
            svc.default_effort = cfg.get("reasoning_effort") or None
            args = cfg.get("args") or []
            limit = int(args[args.index("--max-context") + 1]) if "--max-context" in args else None
            svc.engine = _Engine(limit)
        self.server, self.service, self.tok, self.template = server, svc, tok, template
        self.load_s = round(time.monotonic() - started, 3)
        self.options = dict(model=model or svc.model, temperature=0, reasoning_effort=effort, loop_guard=False)
        self.suffix = []
        self.configure()

    def configure(self):
        """longhttp.Client.configure: Inkling with thinking off appends two markers /tokenize omits."""
        self.suffix = []
        inkling = getattr(self.template, "inkling", False)
        if inkling and self.options["reasoning_effort"] in ("none", 0):
            markers = "<|message_model|><|content_text|>"
            ids = self._tokens(dict(content=markers, parse_special=True))
            if len(ids) != 2 or self.decode(ids) != markers:
                raise ValueError("unexpected Inkling segment markers")
            self.suffix = ids

    def _tokens(self, request):
        with no_network():
            result = _json_roundtrip(self.service.tokenize(_json_roundtrip(request)))
        ids = result.get("tokens")
        if (not isinstance(ids, list) or type(result.get("count")) is not int or result["count"] != len(ids)
                or any(type(i) is not int or not 0 <= i < 2**32 for i in ids)):
            raise ValueError("inconsistent tokenize result")
        return ids

    def text(self, text):
        return self._tokens(dict(content=text, parse_special=False))

    def decode(self, tokens):
        with no_network():
            text = _json_roundtrip(self.service.detokenize(_json_roundtrip(dict(tokens=list(tokens))))).get("content")
        if not isinstance(text, str):
            raise ValueError("inconsistent detokenize result")
        return text

    def chat(self, messages):
        ids = self._tokens(dict(self.options, messages=messages))
        if self.suffix and ids[-len(self.suffix):] != self.suffix:
            ids.extend(self.suffix)
        return ids

    def describe(self):
        """Public facts only: no paths, no file names."""
        return dict(codec=CODEC_VERSION, vocabulary=len(getattr(self.tok, "tokens", ()) or ()),
                    pre=getattr(self.tok, "pre", None), template_sha256=hashlib.sha256(
                        self.template.source.encode()).hexdigest() if isinstance(
                        getattr(self.template, "source", None), str) else None,
                    request=self.options, rendered_suffix_ids=self.suffix)


# --- gates -------------------------------------------------------------------------------------------

def check_run(corpus_path, run_dir, codec, limit=None, progress=None):
    """Re-render a closed LongServe run's cases and compare them with its cases.jsonl."""
    from .longcases import Corpus, Renderer
    from .longserve import Wave
    run_dir = Path(run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    corpus = Corpus(corpus_path)
    if manifest.get("corpus_sha256") != corpus.digest:
        raise ValueError("the corpus is not the run's corpus")
    if manifest.get("request") and manifest["request"] != codec.options:
        raise ValueError("the codec's request options differ from the run's (use --effort/--model)")
    if manifest.get("rendered_suffix_ids", []) != codec.suffix:
        raise ValueError("the codec's rendered suffix differs from the run's")
    recorded = {}
    with (run_dir / "cases.jsonl").open(encoding="utf-8") as f:
        for line in f:
            row = json.loads(line)
            recorded[row["rid"]] = row
    renderer = Renderer(corpus, codec)
    rows, started = [], time.monotonic()
    for wave in (Wave(**w) for w in manifest["plan"]):
        for i, case in enumerate(wave.cases()):
            rid = f"{manifest['run_id']}/{wave.id}/{i}"
            if rid not in recorded:
                continue
            if limit is not None and len(rows) >= limit:
                break
            want = recorded[rid]
            t0 = time.monotonic()
            got = renderer.prepare(case, wave.window, wave.reserve, wave.boundary)
            row = dict(rid=rid, window=wave.window, seconds=round(time.monotonic() - t0, 2),
                       messages=got.meta["messages_sha256"] == want["messages_sha256"],
                       prompt_n=got.meta["prompt_n"] == want["prompt_n"],
                       tokens=got.meta["tokens_sha256"] == want["tokens_sha256"],
                       prompt_delta=got.meta["prompt_n"] - want["prompt_n"])
            rows.append(row)
            if progress:
                progress(row)
    bad = [r for r in rows if not (r["messages"] and r["prompt_n"] and r["tokens"])]
    return dict(codec=codec.describe(), cases=len(rows), recorded=len(recorded),
                messages_sha256_matches=sum(r["messages"] for r in rows),
                prompt_n_matches=sum(r["prompt_n"] for r in rows),
                tokens_sha256_matches=sum(r["tokens"] for r in rows),
                mismatches=[{k: r[k] for k in ("rid", "messages", "prompt_n", "tokens", "prompt_delta")} for r in bad],
                seconds=round(time.monotonic() - started, 1))


def _codec(args):
    return TinteroCodec(args.tintero_src, args.gguf, args.config, args.effort, args.model)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m benchmancer.tintero_codec", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("render-ls02", "LS-02 render: matched-variant parity with the exact tokenizer"),
                       ("drift-ls02", "LS-02 drift: ES/EN twins with the exact tokenizer"),
                       ("render-ladder", "LS-03 ladder render with the exact tokenizer"),
                       ("check-run", "compare a closed LongServe run's cases with an offline re-render")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--tintero-src", type=Path, required=True, help="Tintero source tree (read only)")
        cmd.add_argument("--gguf", type=Path, required=True, help="served GGUF (first shard); metadata only")
        cmd.add_argument("--config", type=Path, help="the server's run config (default reasoning effort)")
        cmd.add_argument("--effort", default="none", help="the client's reasoning_effort (LongServe: none)")
        cmd.add_argument("--model", help="the client's model name (default: the config's model_name)")
        cmd.add_argument("--corpus", type=Path, required=True)
        if name == "check-run":
            cmd.add_argument("run", type=Path)
            cmd.add_argument("--limit", type=int)
            cmd.add_argument("--progress", action="store_true")
        else:
            cmd.add_argument("--plan", type=Path, required=True)
            if name != "drift-ls02":
                cmd.add_argument("--window", type=int, action="append")
    args = parser.parse_args(argv)
    try:
        codec = _codec(args)
    except (OSError, ValueError, KeyError) as exc:
        parser.error(str(exc))
    started = time.monotonic()
    status = 0
    with no_network():
        if args.command == "render-ls02":
            from . import ls02_analysis as ls02
            from .longcases import Corpus
            result = ls02.render(Corpus(args.corpus), args.plan, codec, windows=args.window)
            status = 1 if result["outside_limits"] or result["oracle_mismatches"] else 0
        elif args.command == "drift-ls02":
            from . import ls02_analysis as ls02
            from .longcases import Corpus
            result = ls02.language_drift(ls02._metas(Corpus(args.corpus), args.plan, codec))
            status = 1 if result["orphans"] or result["oracle_mismatches"] or result["outside_limits"] else 0
        elif args.command == "render-ladder":
            from . import ladder
            from .longcases import Corpus
            result = ladder.render(Corpus(args.corpus), args.plan, codec, windows=args.window)
            status = 1 if result["failed"] else 0
        else:
            log = (lambda r: print(json.dumps(r), file=sys.stderr, flush=True)) if args.progress else None
            result = check_run(args.corpus, args.run, codec, args.limit, log)
            status = 0 if not result["mismatches"] and result["cases"] == result["recorded"] else 1
    result = dict(result, codec=codec.describe(), load_s=codec.load_s,
                  elapsed_s=round(time.monotonic() - started, 1))
    print(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())

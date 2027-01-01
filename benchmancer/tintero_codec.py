"""Offline exact-tokenizer codec built from Tintero's own frontend. No server.

The LongServe renderers need a codec with ``text()``, ``decode()`` and ``chat()``.
``longhttp.Client`` implements them with a running server's ``POST /tokenize``
and ``/detokenize``. This module returns the same ids without any server: a
worker process loads Tintero's tokenizer and chat template from the GGUF
metadata exactly as ``serve.server.gguf_frontend`` does for a config with
``tokenizer_from_model``, and answers through Tintero's own
``Service.tokenize`` / ``Service.detokenize`` (``chat_prompt`` + ``render_ids``)
bound to a minimal service object.

Isolation. Tintero is imported only in the worker: ``python -I -B`` (no
bytecode written, no user site, no PYTHON* variables), a minimal environment,
and a fresh scratch directory as working directory, HOME and TMPDIR. This
process's ``os.environ``, ``sys.path`` and ``sys.modules`` are never touched;
threads, signal handlers, logging handlers and atexit callbacks created by the
import stay in the worker and are reported. Before the import the worker
installs an audit hook (it cannot be removed, which is why it lives in a
disposable process) that refuses socket creation and name resolution, process
creation (subprocess, os.system, exec, spawn, fork) and any file write, rename,
deletion or metadata change. The Tintero tree, the GGUF and the config are
checked by stat before and after (added, removed or changed entries, including
``__pycache__``), and the scratch directory must stay empty.

Scope of the guard: it is a Python-level guard in the worker process. It is not
OS isolation: C extensions, raw system calls or anything not routed through
Python's audit events are not covered. For real isolation run the whole command
in a network namespace without interfaces (for example ``sudo unshare --net --
sudo -u "$USER" <command>``, or a systemd unit with ``PrivateNetwork=yes``) or
behind an owner-matched firewall rule, and mount the Tintero tree read-only.

Only the standard library is imported here. The worker's interpreter
(``--python``, default: this one) needs Tintero's dependencies (``jinja2``,
``regex``), e.g. the Tintero environment's Python.

    python -m benchmancer.tintero_codec render-ls02   --tintero-src SRC --config CFG --corpus C --plan P
    python -m benchmancer.tintero_codec drift-ls02    --tintero-src SRC --config CFG --corpus C --plan P
    python -m benchmancer.tintero_codec render-ladder --tintero-src SRC --config CFG --corpus C --plan P
    python -m benchmancer.tintero_codec check-run     --tintero-src SRC --config CFG --corpus C RUN_DIR
    python -m benchmancer.tintero_codec check-tree    --tintero-src SRC --config CFG
    python -m benchmancer.tintero_codec bench         --tintero-src SRC --config CFG --corpus C RUN_DIR

``--gguf`` defaults to the config's model (``cwd`` / ``args --model``, as the
server resolves it); when both are given they must be the same file. Reports
carry hashes only, never paths or file names.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

CODEC_VERSION = "tintero-codec-2"
INKLING_MARKERS = "<|message_model|><|content_text|>"
SOURCE_FILES = ("serve/server.py", "serve/frontend.py", "tools/strata_tokenizer.py", "tools/gguf_reader.py",
                "tools/maya_names.py")


class NetworkRefused(RuntimeError):
    """The worker tried to open a socket or resolve a name."""


class ProcessRefused(RuntimeError):
    """The worker tried to start a process."""


class WriteRefused(PermissionError):
    """The worker tried to write, create, rename or delete a file."""


class WorkerError(RuntimeError):
    """The worker failed (Tintero raised, or the worker ended)."""


ERRORS = {c.__name__: c for c in (NetworkRefused, ProcessRefused, WriteRefused, ValueError, KeyError, TypeError)}


def sha(data):
    return hashlib.sha256(data.encode() if isinstance(data, str) else data).hexdigest()


def canonical(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


# --- the worker's audit guard ------------------------------------------------------------------------

_NETWORK = ("socket.",)
_PROCESS = ("subprocess.Popen", "os.system", "os.posix_spawn", "os.spawn", "os.exec", "os.fork", "os.forkpty",
            "pty.spawn", "os.startfile")
_WRITES = ("os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.chmod", "os.chown", "os.chflags", "os.utime",
           "os.truncate", "os.link", "os.symlink", "os.mkfifo", "os.mknod", "os.setxattr", "os.removexattr",
           "shutil.copyfile", "shutil.copymode", "shutil.copystat", "shutil.copytree", "shutil.rmtree",
           "shutil.move", "shutil.make_archive", "shutil.unpack_archive")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _write_open(args):
    path, mode, flags = (list(args) + [None, None, None])[:3]
    if isinstance(path, int):
        return False            # an already open descriptor
    if isinstance(mode, str) and any(c in mode for c in "wax+"):
        return True
    return isinstance(flags, int) and bool(flags & _WRITE_FLAGS)


def install_guard(log=None):
    """Refuse network, process creation and writes for the rest of this process (audit hooks stay)."""
    def hook(event, args):
        kind = None
        if event.startswith(_NETWORK):
            kind = NetworkRefused
        elif event.startswith(_PROCESS):
            kind = ProcessRefused
        elif event in _WRITES or (event == "open" and _write_open(args)):
            kind = WriteRefused
        if kind is not None:
            if log is not None:
                log.append(event)
            raise kind(f"refused by the offline Tintero codec: {event}")
    sys.addaudithook(hook)


# --- worker process ----------------------------------------------------------------------------------

def _send(stream, obj):
    data = json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False).encode()
    stream.write(struct.pack(">Q", len(data)) + data)
    stream.flush()


def _receive(stream):
    head = stream.read(8)
    if len(head) != 8:
        raise EOFError("the other side ended")
    (size,) = struct.unpack(">Q", head)
    data = stream.read(size)
    if len(data) != size:
        raise EOFError("truncated message")
    return json.loads(data)


def _process_state():
    import atexit
    import logging
    import signal
    import threading
    handlers = {}
    for s in sorted(signal.valid_signals()):
        try:
            handlers[int(s)] = signal.getsignal(s)
        except (OSError, ValueError):
            pass
    loggers = [logging.getLogger()] + [v for v in logging.root.manager.loggerDict.values()
                                       if isinstance(v, logging.Logger)]
    return dict(threads={t.ident: t.name for t in threading.enumerate()}, signals=handlers,
                log_handlers={lg.name: len(lg.handlers) for lg in loggers if lg.handlers},
                atexit=atexit._ncallbacks(), environ=dict(os.environ), path=list(sys.path))


def _side_effects(before, after, root):
    def where(p):
        try:
            rel = Path(p).resolve().relative_to(root)
            return "<tintero>/" + rel.as_posix() if str(rel) != "." else "<tintero>"
        except (ValueError, OSError):
            return "<other>"
    import signal
    return dict(
        threads=sorted(name for ident, name in after["threads"].items() if ident not in before["threads"]),
        signal_handlers=sorted(signal.Signals(s).name for s, h in after["signals"].items()
                               if before["signals"].get(s) is not h),
        log_handlers={k: v - before["log_handlers"].get(k, 0) for k, v in after["log_handlers"].items()
                      if v != before["log_handlers"].get(k, 0)},
        atexit_callbacks=after["atexit"] - before["atexit"],
        environ_changed=sorted(k for k in set(before["environ"]) | set(after["environ"])
                               if before["environ"].get(k) != after["environ"].get(k)),
        sys_path_added=[where(p) for p in after["path"] if p not in before["path"]])


def _worker():
    # The protocol uses copies of stdin/stdout; stray prints from Tintero go to stderr.
    proto_in, proto_out = os.fdopen(os.dup(0), "rb"), os.fdopen(os.dup(1), "wb")
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.dup2(2, 1)
    blocked = []
    install_guard(blocked)
    try:
        state = _load(_receive(proto_in), blocked)
    except BaseException as exc:  # noqa: BLE001 - everything is reported to the parent
        if os.environ.get("BENCHMANCER_TINTERO_DEBUG"):
            import traceback
            traceback.print_exc()    # local stderr only, never a report
        _send(proto_out, dict(error=_error_name(exc), message=_message(exc), blocked=blocked))
        return
    _send(proto_out, dict(ok=state["ready"]))
    while True:
        try:
            msg = _receive(proto_in)
        except EOFError:
            return
        if msg["op"] == "close":
            _send(proto_out, dict(ok=dict(stats=state["stats"], blocked=blocked)))
            return
        try:
            _send(proto_out, dict(ok=_serve(state, msg)))
        except Exception as exc:  # noqa: BLE001
            _send(proto_out, dict(error=_error_name(exc), message=_message(exc), blocked=blocked))


def _error_name(exc):
    if isinstance(exc, SystemExit):
        return "ValueError"
    return next((c.__name__ for c in type(exc).__mro__ if c.__name__ in ERRORS), "WorkerError")


def _message(exc):
    text = str(exc.code if isinstance(exc, SystemExit) else exc)
    return text.replace(str(Path.home()), "~")[:500]


def _timed(stats, name):
    class Timer:
        def __enter__(self):
            self.t = time.perf_counter()

        def __exit__(self, *exc):
            row = stats.setdefault(name, [0, 0.0])
            row[0] += 1
            row[1] += time.perf_counter() - self.t
    return Timer()


def _load(msg, blocked):
    root, gguf, cfg = Path(msg["root"]), Path(msg["gguf"]), msg["config"]
    before = _process_state()
    stats, timings = {}, {}
    t = time.perf_counter()
    sys.path[:0] = [str(root / "tools"), str(root)]
    server = importlib.import_module("serve.server")
    maya_names = importlib.import_module("maya_names")
    timings["import_s"] = time.perf_counter() - t
    # serve.server.main: the config's env names normalised, its MAYA_PROMPT_MEMO/MAYA_TURN_TRACE exported.
    cfg = maya_names.env_in(cfg) if cfg else {}
    env = cfg.get("env") if isinstance(cfg.get("env"), dict) else {}
    for key in ("MAYA_PROMPT_MEMO", "MAYA_TURN_TRACE"):
        if key in env:
            os.environ[key] = str(env[key])
    if msg["prompt_memo"] is not None:
        os.environ["MAYA_PROMPT_MEMO"] = "1" if msg["prompt_memo"] else "0"
    server.TURN_TRACE = os.environ.get("MAYA_TURN_TRACE", "") not in ("", "0")
    t = time.perf_counter()
    try:
        tok, template = server.gguf_frontend(gguf)
    except (OSError, KeyError, struct.error) as exc:
        raise ValueError(f"unreadable GGUF metadata ({type(exc).__name__})") from None
    timings["frontend_s"] = time.perf_counter() - t
    cfg = server.checked_config_effort(cfg, template, True)
    svc = object.__new__(server.Service)
    svc.tok, svc.template, svc.vision, svc.mcp = tok, template, None, None
    svc.model = cfg.get("model_name", "inkling-2-mini")
    svc.literals = server.literal_tags(getattr(tok, "special_tokens", None))
    svc.default_effort = cfg.get("reasoning_effort") or None
    args = cfg.get("args") or []
    limit = int(args[args.index("--max-context") + 1]) if "--max-context" in args[:-1] else None
    svc.engine = type("Engine", (), dict(max_context=limit, info={}))()
    render = template.render

    def timed_render(*a, **kw):
        with _timed(stats, "template_render"):
            return render(*a, **kw)
    template.render = timed_render           # timing only, on this in-memory object
    after = _process_state()
    # Provenance: a second, timed read of what gguf_frontend read, hashed (never paths).
    gguf_reader, strata = importlib.import_module("gguf_reader"), importlib.import_module("strata_tokenizer")
    frontend = importlib.import_module("serve.frontend")
    t = time.perf_counter()
    reader = gguf_reader.GGUFFile(gguf)
    md = reader.metadata
    timings["metadata_s"] = time.perf_counter() - t
    t = time.perf_counter()
    replay = strata.Tokenizer.from_metadata(md)
    timings["tokenizer_s"] = time.perf_counter() - t
    t = time.perf_counter()
    frontend.ChatTemplate(source=md["tokenizer.chat_template"], tokenizer_pre=replay.pre)
    timings["template_s"] = time.perf_counter() - t
    with open(gguf, "rb") as f:
        header = f.read(int(getattr(reader, "header_end", 0)) or 0)
    tok_md = {k: v for k, v in md.items() if k.startswith("tokenizer.ggml.")}
    loaded = [Path(m.__file__).resolve() for m in list(sys.modules.values())
              if getattr(m, "__file__", None) and Path(m.__file__).resolve().is_relative_to(root.resolve())]
    sources = {p.relative_to(root.resolve()).as_posix(): sha(p.read_bytes()) for p in sorted(set(loaded))}
    for name in SOURCE_FILES:
        if (root / name).is_file():
            sources.setdefault(name, sha((root / name).read_bytes()))
    deps = {}
    for name in ("jinja2", "regex"):
        mod = sys.modules.get(name)
        if mod is not None and getattr(mod, "__file__", None):
            deps[name] = dict(version=getattr(mod, "__version__", None), sha256=sha(Path(mod.__file__).read_bytes()))
    revision = (root / "REVISION").read_text(encoding="utf-8").strip() if (root / "REVISION").is_file() else None
    try:
        probe = svc.chat_prompt(dict(msg["options"], messages=[dict(role="user", content=".")]))[2]
    except ValueError as exc:   # the server answers such a request with a 400; chat() will raise it
        probe = dict(error=str(exc)[:200])
    ready = dict(
        timings={k: round(v, 4) for k, v in timings.items()},
        side_effects=_side_effects(before, after, root.resolve()),
        provenance=dict(
            tintero_revision=revision,
            tintero_sources=sources,
            tintero_sources_sha256=sha(canonical(sources)),
            dependencies=deps,
            gguf_header_sha256=sha(header) if header else None,
            tokenizer=dict(sha256=sha(json.dumps(tok_md, ensure_ascii=True, sort_keys=True, separators=(",", ":"))),
                           vocabulary=len(tok.tokens), merges=len(md.get("tokenizer.ggml.merges") or ()),
                           token_types=len(md.get("tokenizer.ggml.token_type") or ()), pre=tok.pre,
                           tintero_fingerprint=strata._vocab_fingerprint(tok.tokens, tok.ids),
                           replay_matches=strata._vocab_fingerprint(replay.tokens, replay.ids)
                           == strata._vocab_fingerprint(tok.tokens, tok.ids)),
            chat_template_sha256=sha(template.source),
            template=dict(qwen4=bool(getattr(template, "qwen4", False)),
                          inkling=bool(getattr(template, "inkling", False))),
            literals_sha256=sha(canonical(sorted(svc.literals)))),
        service=dict(model_name=svc.model, default_effort=svc.default_effort, max_context=limit,
                     prompt_memo=bool(server.prompt_memo_on()), turn_trace=bool(server.TURN_TRACE),
                     chat_template_kwargs=probe))
    return dict(svc=svc, stats=stats, ready=ready)


def _serve(state, msg):
    svc, stats = state["svc"], state["stats"]
    if msg["op"] == "tokenize":
        with _timed(stats, "tokenize_messages" if "messages" in msg["req"] else "tokenize_text"):
            return svc.tokenize(msg["req"])
    if msg["op"] == "detokenize":
        with _timed(stats, "detokenize"):
            return svc.detokenize(msg["req"])
    if msg["op"] == "stats":
        return {k: [n, seconds] for k, (n, seconds) in stats.items()}
    raise ValueError("unknown operation")


_BOOT = ("import importlib.util, sys\n"
         "spec = importlib.util.spec_from_file_location('_benchmancer_tintero_worker', sys.argv[1])\n"
         "module = importlib.util.module_from_spec(spec)\n"
         "spec.loader.exec_module(module)\n"
         "module._worker()\n")


# --- integrity ---------------------------------------------------------------------------------------

def snapshot(root):
    """Every entry under root (not following links): type, size, mtime and ctime."""
    out = {}
    root = Path(root)
    for base, dirs, files in os.walk(root):
        for name in dirs + files:
            p = Path(base, name)
            try:
                st = p.lstat()
            except OSError:
                continue
            out[p.relative_to(root).as_posix()] = (stat.S_IFMT(st.st_mode), st.st_size, st.st_mtime_ns,
                                                    st.st_ctime_ns)
    return out


def file_stat(path):
    st = Path(path).stat()
    return (st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def tree_diff(before, after, show=20):
    added = sorted(set(after) - set(before))
    removed = sorted(set(before) - set(after))
    changed = sorted(k for k in set(before) & set(after) if before[k] != after[k])
    return dict(entries=len(before), added=len(added), removed=len(removed), changed=len(changed),
                examples=(added + removed + changed)[:show], bytecode=sum(k.endswith(".pyc") or "__pycache__" in k
                                                                         for k in added + changed),
                unchanged=not (added or removed or changed))


# --- the codec ---------------------------------------------------------------------------------------

def read_config(path):
    """The server's run config, read like serve.server.main (it may be private: never copied)."""
    cfg = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(cfg, dict):
        raise ValueError("the server config must be a JSON object")
    return cfg


def config_model(cfg, root):
    """The GGUF a tokenizer_from_model config loads (serve.server.main: cwd / args[--model])."""
    args = cfg.get("args") or []
    if "--model" not in args[:-1]:
        raise ValueError("tokenizer_from_model requires --model in the config's engine args")
    path = Path(cfg.get("cwd") or ".") / args[args.index("--model") + 1]
    # A relative cwd is the service's working directory; the service unit runs in the Tintero tree.
    return path if path.is_absolute() else Path(root) / path


class TinteroCodec:
    """``text``/``decode``/``chat`` as ``longhttp.Client`` returns them from a Tintero server.

    ``effort`` and ``model`` are the Client's request options (``longserve run
    --effort``/``--model``; LS-02 ``server_codec`` uses effort ``none``).
    ``engine_kind`` plays the role of the ``/metrics`` engine kind that
    ``Client.configure`` reads to append the Inkling suffix; offline it defaults to
    ``ik2`` when the chat template is Inkling's and to the template's family
    otherwise (see docs). ``prompt_memo`` overrides Tintero's prompt memo (None:
    the config's, else Tintero's default).
    """

    def __init__(self, tintero_src, gguf=None, config=None, effort="none", model=None, engine_kind=None,
                 prompt_memo=None, python=None, check_integrity=True):
        root = Path(tintero_src).resolve()
        if not (root / "serve" / "server.py").is_file() or not (root / "tools" / "strata_tokenizer.py").is_file():
            raise ValueError("--tintero-src must be a Tintero source tree (serve/server.py, tools/strata_tokenizer.py)")
        cfg = read_config(config) if config else {}
        if cfg and cfg.get("tokenizer_from_model") is not True:
            raise ValueError("the config does not serve the GGUF's embedded tokenizer (tokenizer_from_model)")
        self.model_matches_config = None
        if cfg:
            expected = config_model(cfg, root)
            if gguf is None:
                gguf = expected
            # Compared as resolved files; neither path is ever printed.
            if not (expected.is_file() and Path(gguf).is_file() and os.path.samefile(gguf, expected)):
                raise ValueError("model_matches_config is false: --gguf is not the model the config serves")
            self.model_matches_config = True
        if gguf is None or not Path(gguf).is_file():
            raise ValueError("give --gguf or a config whose model exists")
        self.root, self.gguf, self.config = root, Path(gguf), Path(config) if config else None
        self.check_integrity = check_integrity
        self._before = (snapshot(root), file_stat(self.gguf), file_stat(self.config) if config else None) \
            if check_integrity else None
        self.scratch = Path(tempfile.mkdtemp(prefix="tintero-codec-"))
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"),
               **{k: v for k, v in os.environ.items() if k == "BENCHMANCER_TINTERO_DEBUG"}, "HOME": str(self.scratch),
               "TMPDIR": str(self.scratch), "XDG_CACHE_HOME": str(self.scratch), "LANG": "C.UTF-8",
               "PYTHONDONTWRITEBYTECODE": "1", "PYTHONNOUSERSITE": "1"}
        self.stats, self.integrity, self._closed = {}, None, False
        self.proc = subprocess.Popen([python or sys.executable, "-I", "-B", "-c", _BOOT, str(Path(__file__).resolve())],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, cwd=self.scratch, env=env)
        self.options = dict(model=model or cfg.get("model_name", "inkling-2-mini"), temperature=0,
                            reasoning_effort=effort, loop_guard=False)
        try:
            t = time.perf_counter()
            self.ready = self._call(None, dict(root=str(root), gguf=str(Path(gguf).resolve()), config=cfg,
                                               options=self.options, prompt_memo=prompt_memo))
            self.load_s = round(time.perf_counter() - t, 3)
            template = self.ready["provenance"]["template"]
            self.engine_kind = engine_kind or ("ik2" if template["inkling"] else "qwen4" if template["qwen4"] else None)
            self.engine_kind_source = "argument" if engine_kind else "inferred from the chat template"
            self.suffix = []
            self.configure(dict(engine_kind=self.engine_kind))
        except BaseException:
            self.close()
            raise

    # longhttp.Client.configure, with the engine dict it reads from /metrics
    def configure(self, engine):
        self.suffix = []
        inkling = engine.get("engine_kind") == "ik2" or engine.get("engine") in ("ik2", "ik2-metal")
        if inkling and self.options["reasoning_effort"] in ("none", 0):
            ids = self._tokens(dict(content=INKLING_MARKERS, parse_special=True))
            if len(ids) != 2 or self.decode(ids) != INKLING_MARKERS:
                raise ValueError("unexpected Inkling segment markers")
            self.suffix = ids

    def _call(self, op, body):
        if self._closed:
            raise WorkerError("the codec is closed")
        t = time.perf_counter()
        msg = body if op is None else dict(op=op, **body)
        try:
            _send(self.proc.stdin, msg)
            reply = _receive(self.proc.stdout)
        except (EOFError, BrokenPipeError, OSError) as exc:
            raise WorkerError("the Tintero worker ended") from exc
        if op is not None:
            row = self.stats.setdefault(op if op != "tokenize" else (
                "tokenize_messages" if "messages" in body["req"] else "tokenize_text"), [0, 0.0])
            row[0] += 1
            row[1] += time.perf_counter() - t
        if "error" in reply:
            raise ERRORS.get(reply["error"], WorkerError)(reply["message"])
        return reply["ok"]

    def _tokens(self, request):
        # longhttp sends canonical JSON; the server json.loads it. The pipe carries the same JSON values.
        result = self._call("tokenize", dict(req=json.loads(canonical(request))))
        ids = result.get("tokens")
        if (not isinstance(ids, list) or type(result.get("count")) is not int or result["count"] != len(ids)
                or any(type(i) is not int or not 0 <= i < 2**32 for i in ids)):
            raise ValueError("inconsistent tokenize result")
        return ids

    def text(self, text):
        return self._tokens(dict(content=text, parse_special=False))

    def decode(self, tokens):
        text = self._call("detokenize", dict(req=dict(tokens=[int(t) for t in tokens]))).get("content")
        if not isinstance(text, str):
            raise ValueError("inconsistent detokenize result")
        return text

    def chat(self, messages):
        ids = self._tokens(dict(self.options, messages=messages))
        if self.suffix and ids[-len(self.suffix):] != self.suffix:
            ids.extend(self.suffix)
        return ids

    def worker_stats(self):
        return self._call("stats", {})

    def close(self):
        """End the worker, then check the tree, the GGUF, the config and the scratch directory."""
        if self._closed:
            return self.integrity
        self._closed = True
        final = None
        try:
            if self.proc.poll() is None:
                _send(self.proc.stdin, dict(op="close"))
                reply = _receive(self.proc.stdout)
                final = reply.get("ok")
        except (EOFError, BrokenPipeError, OSError):
            pass
        finally:
            try:
                self.proc.stdin.close()
                self.proc.wait(timeout=30)
            except (OSError, subprocess.TimeoutExpired):
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
        scratch = sorted(p.relative_to(self.scratch).as_posix() for p in self.scratch.rglob("*"))
        shutil.rmtree(self.scratch, ignore_errors=True)
        result = dict(scratch_files=len(scratch), blocked=(final or {}).get("blocked", []))
        if self._before is not None:
            tree, gguf, config = self._before
            result.update(tintero_tree=tree_diff(tree, snapshot(self.root)),
                          gguf_unchanged=file_stat(self.gguf) == gguf,
                          config_unchanged=config is None or file_stat(self.config) == config)
            result["ok"] = (result["tintero_tree"]["unchanged"] and result["gguf_unchanged"]
                            and result["config_unchanged"] and not scratch and not result["blocked"])
        else:
            result["ok"] = None
        self.integrity = result
        return result

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def __del__(self):
        proc = getattr(self, "proc", None)
        if proc is not None and proc.poll() is None:
            proc.kill()

    def effective(self):
        return dict(request=self.options, rendered_suffix_ids=self.suffix, engine_kind=self.engine_kind,
                    model_matches_config=self.model_matches_config,
                    engine_kind_source=self.engine_kind_source, **self.ready["service"])

    def describe(self):
        """Public facts only: hashes, counts and settings. No paths, no file names."""
        eff = self.effective()
        return dict(codec=CODEC_VERSION, provenance=self.ready["provenance"], effective=eff,
                    effective_sha256=sha(canonical(eff)), load=dict(self.ready["timings"], total_s=self.load_s),
                    import_side_effects=self.ready["side_effects"], integrity=self.integrity)


# --- gates -------------------------------------------------------------------------------------------

def _read_cases(path):
    rows, seen, dups = {}, set(), []
    with Path(path).open(encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            row = json.loads(line)
            rid = row.get("rid")
            if not isinstance(rid, str):
                raise ValueError(f"cases.jsonl line {n} has no request id")
            if rid in seen:
                dups.append(rid)
            seen.add(rid)
            rows[rid] = row
    return rows, dups


def check_run(corpus, run_dir, codec, limit=None, progress=None):
    """Re-render a closed LongServe run's cases and compare them with its cases.jsonl.

    The request ids the plan implies and the recorded ones must correspond exactly:
    duplicates, records outside the plan and empty runs are always refused; missing
    records are refused for a full check. ``limit`` renders only the first N planned
    requests: such a check is partial and never certified.
    """
    from .longcases import Corpus, Renderer
    from .longserve import Wave
    run_dir = Path(run_dir)
    manifest = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
    corpus = corpus if isinstance(corpus, Corpus) else Corpus(corpus)
    if manifest.get("corpus_sha256") != corpus.digest:
        raise ValueError("the corpus is not the run's corpus")
    if manifest.get("request") != codec.options:
        raise ValueError("the codec's request options differ from the run's (use --effort/--model)")
    if manifest.get("rendered_suffix_ids", []) != codec.suffix:
        raise ValueError("the codec's rendered suffix differs from the run's (see --engine-kind)")
    planned = []
    for w in manifest["plan"]:
        wave = Wave(**w)
        planned += [(f"{manifest['run_id']}/{wave.id}/{i}", wave, case) for i, case in enumerate(wave.cases())]
    ids = [rid for rid, _, _ in planned]
    if len(set(ids)) != len(ids):
        raise ValueError("the plan implies duplicate request ids")
    recorded, dups = _read_cases(run_dir / "cases.jsonl")
    if dups:
        raise ValueError(f"duplicate request ids in cases.jsonl: {len(dups)} (first {dups[0]})")
    if not planned or not recorded:
        raise ValueError("empty run: no planned or no recorded requests")
    extra = sorted(set(recorded) - set(ids))
    if extra:
        raise ValueError(f"records not in the plan: {len(extra)} (first {extra[0]})")
    missing = [rid for rid in ids if rid not in recorded]
    full = limit is None
    if missing and full:
        raise ValueError(f"planned requests without a record: {len(missing)} (first {missing[0]})")
    selected = [p for p in planned if p[0] in recorded][:limit] if limit is not None else planned
    renderer = Renderer(corpus, codec)
    rows, started = [], time.perf_counter()
    for rid, wave, case in selected:
        want = recorded[rid]
        t0 = time.perf_counter()
        got = renderer.prepare(case, wave.window, wave.reserve, wave.boundary)
        row = dict(rid=rid, window=wave.window, seconds=round(time.perf_counter() - t0, 4),
                   messages=got.meta["messages_sha256"] == want["messages_sha256"],
                   prompt_n=got.meta["prompt_n"] == want["prompt_n"],
                   tokens=got.meta["tokens_sha256"] == want["tokens_sha256"],
                   prompt_delta=got.meta["prompt_n"] - want["prompt_n"])
        rows.append(row)
        if progress:
            progress(row)
    bad = [r for r in rows if not (r["messages"] and r["prompt_n"] and r["tokens"])]
    scope = "full" if full else f"partial (limit {limit} of {len(ids)})"
    return dict(scope=scope, planned=len(ids), recorded=len(recorded), missing=len(missing), cases=len(rows),
                messages_sha256_matches=sum(r["messages"] for r in rows),
                prompt_n_matches=sum(r["prompt_n"] for r in rows),
                tokens_sha256_matches=sum(r["tokens"] for r in rows),
                mismatches=[{k: r[k] for k in ("rid", "messages", "prompt_n", "tokens", "prompt_delta")} for r in bad],
                certified=full and not bad and len(rows) == len(ids),
                prepare_s=round(sum(r["seconds"] for r in rows), 3), seconds=round(time.perf_counter() - started, 3))


def bench(corpus, run_dir, make_codec):
    """Load, render and tokenization time, prompt memo on/off, cold (new worker) and warm (second pass)."""
    rows = []
    for memo in (True, False):
        codec = make_codec(memo)
        try:
            load = dict(codec.ready["timings"], total_s=codec.load_s)
            for phase in ("cold", "warm"):
                before_parent = {k: list(v) for k, v in codec.stats.items()}
                before_worker = codec.worker_stats()
                result = check_run(corpus, run_dir, codec)
                after_worker = codec.worker_stats()

                def delta(after, before, key):
                    a, b = after.get(key, [0, 0.0]), before.get(key, [0, 0.0])
                    return a[0] - b[0], a[1] - b[1]
                parent = {k: delta(codec.stats, before_parent, k) for k in codec.stats if k != "stats"}
                worker = {k: delta(after_worker, before_worker, k) for k in after_worker}
                roundtrip = sum(s for _, s in parent.values())
                inside = sum(s for k, (_, s) in worker.items() if k != "template_render")
                rows.append(dict(
                    prompt_memo="on" if memo else "off", phase=phase, cases=result["cases"],
                    certified=result["certified"], load=load if phase == "cold" else None,
                    wall_s=round(result["seconds"], 3),
                    calls={k: n for k, (n, _) in parent.items()},
                    codec_roundtrip_s=round(roundtrip, 3), tintero_s=round(inside, 3),
                    template_render_s=round(worker.get("template_render", (0, 0.0))[1], 3),
                    encode_s=round(inside - worker.get("template_render", (0, 0.0))[1], 3),
                    ipc_s=round(roundtrip - inside, 3), renderer_python_s=round(result["seconds"] - roundtrip, 3),
                    by_op={k: round(s, 3) for k, (_, s) in worker.items()}))
        finally:
            integrity = codec.close()
        for row in rows[-2:]:
            row["integrity_ok"] = integrity["ok"]
    return rows


def _codec(args, prompt_memo=None):
    memo = {"on": True, "off": False}.get(args.prompt_memo) if prompt_memo is None else prompt_memo
    return TinteroCodec(args.tintero_src, args.gguf, args.config, args.effort, args.model, args.engine_kind,
                        memo, args.python, not args.no_integrity_check)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="python -m benchmancer.tintero_codec", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name, text in (("render-ls02", "LS-02 render: matched-variant parity with the exact tokenizer"),
                       ("drift-ls02", "LS-02 drift: ES/EN twins with the exact tokenizer"),
                       ("render-ladder", "LS-03 ladder render with the exact tokenizer"),
                       ("check-run", "compare a closed LongServe run's cases with an offline re-render"),
                       ("check-tree", "load the frontend, tokenize a probe and check nothing was written"),
                       ("bench", "time load, rendering and tokenization, memo on/off, cold/warm")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("--tintero-src", type=Path, required=True, help="Tintero source tree (read only)")
        cmd.add_argument("--gguf", type=Path, help="served GGUF (first shard); default: the config's model")
        cmd.add_argument("--config", type=Path, help="the server's run config")
        cmd.add_argument("--effort", default="none", help="the client's reasoning_effort (LongServe: none)")
        cmd.add_argument("--model", help="the client's model name (default: the config's model_name)")
        cmd.add_argument("--engine-kind", help="the engine kind /metrics would report (Inkling suffix rule)")
        cmd.add_argument("--prompt-memo", choices=("config", "on", "off"), default="config")
        cmd.add_argument("--python", help="worker interpreter with Tintero's dependencies (default: this one)")
        cmd.add_argument("--no-integrity-check", action="store_true", help="skip the before/after tree check")
        if name != "check-tree":
            cmd.add_argument("--corpus", type=Path, required=True)
        if name in ("check-run", "bench"):
            cmd.add_argument("run", type=Path)
        if name == "check-run":
            cmd.add_argument("--limit", type=int, help="partial check of the first N requests (never certified)")
            cmd.add_argument("--progress", action="store_true")
        if name in ("render-ls02", "drift-ls02", "render-ladder"):
            cmd.add_argument("--plan", type=Path, required=True)
        if name in ("render-ls02", "render-ladder"):
            cmd.add_argument("--window", type=int, action="append")
    args = parser.parse_args(argv)
    if args.command == "bench":
        try:
            rows = bench(args.corpus, args.run, lambda memo: _codec(args, memo))
        except (OSError, ValueError, KeyError, WorkerError) as exc:
            parser.exit(2, f"error: {type(exc).__name__}: {exc}\n")
        print(json.dumps(rows, indent=1, sort_keys=True))
        return 0 if all(r["certified"] for r in rows) and all(r.get("integrity_ok", True) for r in rows) else 1
    try:
        codec = _codec(args)
    except (OSError, ValueError, KeyError, WorkerError, NetworkRefused, ProcessRefused) as exc:
        parser.exit(2, f"error: {type(exc).__name__}: {exc}\n")
    started = time.perf_counter()
    status = 0
    try:
        from .longcases import Corpus
        if args.command == "render-ls02":
            from . import ls02_analysis as ls02
            result = ls02.render(Corpus(args.corpus), args.plan, codec, windows=args.window)
            status = 1 if result["outside_limits"] or result["oracle_mismatches"] else 0
        elif args.command == "drift-ls02":
            from . import ls02_analysis as ls02
            result = ls02.language_drift(ls02._metas(Corpus(args.corpus), args.plan, codec))
            status = 1 if result["orphans"] or result["oracle_mismatches"] or result["outside_limits"] else 0
        elif args.command == "render-ladder":
            from . import ladder
            result = ladder.render(Corpus(args.corpus), args.plan, codec, windows=args.window)
            status = 1 if result["failed"] else 0
        elif args.command == "check-tree":
            ids = codec.chat([dict(role="system", content="probe <|im_end|>"), dict(role="user", content="hola")])
            result = dict(probe_tokens=len(ids), probe_roundtrip=codec.decode(codec.text("héllo")) == "héllo")
            status = 0 if result["probe_roundtrip"] else 1
        else:
            log = (lambda r: print(json.dumps(r), file=sys.stderr, flush=True)) if args.progress else None
            result = check_run(args.corpus, args.run, codec, args.limit, log)
            status = 0 if result["certified"] else 1
    except (OSError, ValueError, KeyError) as exc:
        codec.close()
        parser.exit(2, f"error: {type(exc).__name__}: {exc}\n")
    finally:
        codec.close()
    if codec.integrity.get("ok") is False:
        status = 3
    result = dict(result, codec=codec.describe(), elapsed_s=round(time.perf_counter() - started, 3))
    print(json.dumps(result, indent=1, ensure_ascii=False, sort_keys=True))
    return status


if __name__ == "__main__":
    sys.exit(main())

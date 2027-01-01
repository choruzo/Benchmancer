"""Offline Tintero codec: a fake Tintero tree (worker isolation, audit guard,
tree immutability, provenance, Inkling suffix rule), strict check_run, and
(only when real files are supplied) the real frontend.

Integration tests need BENCHMANCER_TINTERO_SRC plus BENCHMANCER_TINTERO_CONFIG
and/or BENCHMANCER_TINTERO_GGUF; optionally BENCHMANCER_TINTERO_RUN and
BENCHMANCER_TINTERO_CORPUS (a closed LongServe run), and
BENCHMANCER_TINTERO_INKLING_GGUF (an Inkling GGUF with an embedded tokenizer).
BENCHMANCER_TINTERO_PYTHON is the worker interpreter (Tintero's environment).
CI has none of them.
"""
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import unittest
import unittest.mock
from pathlib import Path

from benchmancer import longcases as lc
from benchmancer import tintero_codec as tc
from tests.test_longcases import Codec, fixtures

SPECIALS = ["<|im_start|>", "<|im_end|>", "<|message_model|>", "<|content_text|>"]

FAKE = {
    "serve/__init__.py": "",
    "tools/maya_names.py": """
        def env_in(cfg):
            e = cfg.get("env")
            if isinstance(e, dict):
                cfg["env"] = {("MAYA_" + k[8:] if k.startswith("TINTERO_") else k): v for k, v in e.items()}
            return cfg
    """,
    "tools/gguf_reader.py": """
        import json, pathlib

        def self_name(path):
            return pathlib.Path(path).name

        class GGUFFile:
            def __init__(self, path):
                raw = pathlib.Path(path).read_bytes()
                try:
                    self.metadata = json.loads(raw)
                except ValueError:
                    raise ValueError(f"{self_name(path)}: not a GGUF file (in {path})") from None
                self.header_end = len(raw)
    """,
    "tools/strata_tokenizer.py": """
        import hashlib

        def _vocab_fingerprint(tokens, ids):
            return hashlib.sha1("\\0".join(tokens).encode()).hexdigest()[:16]

        class Tokenizer:
            def __init__(self, specials, pre):
                self.pre = pre
                self.tokens = [chr(i) for i in range(256)] + list(specials)
                self.ids = {t: i for i, t in enumerate(self.tokens)}
                self.special_tokens = {s: 256 + i for i, s in enumerate(specials)}

            @classmethod
            def from_metadata(cls, md):
                return cls(md["tokenizer.ggml.specials"], md["tokenizer.ggml.pre"])

            def encode(self, text, parse_special=False, plain=()):
                out, i = [], 0
                while i < len(text):
                    for s, n in self.special_tokens.items():
                        if parse_special and text.startswith(s, i):
                            out.append(n)
                            i += len(s)
                            break
                    else:
                        out.extend(text[i].encode())
                        i += 1
                return out

            def decode(self, ids):
                names = {n: s for s, n in self.special_tokens.items()}
                return b"".join(names[i].encode() if i in names else bytes([i]) for i in ids).decode(errors="replace")
    """,
    "serve/frontend.py": """
        class ChatTemplate:
            def __init__(self, source, tokenizer_pre=None):
                self.source = source
                self.qwen4 = tokenizer_pre == "qwen4"
                self.inkling = "INKLING" in source

            def render(self, messages, tools=None, **kw):
                level = kw.get("reasoning_effort", "off" if kw.get("enable_thinking") is False else "auto")
                body = "".join(f"<|im_start|>{m['role']}\\n\\x00{m['content']}\\x00<|im_end|>" for m in messages)
                return f"[{level}]" + body + "<|im_start|>assistant\\n"
    """,
    "serve/server.py": """
        import json, os, pathlib, sys
        from serve.frontend import ChatTemplate
        import maya_names

        ROOT = pathlib.Path(__file__).resolve().parents[1]
        sys.path.insert(0, str(ROOT / "tools"))
        TURN_TRACE = False
        B = json.loads((ROOT / "behaviour.json").read_text()) if (ROOT / "behaviour.json").is_file() else {}
        if "print" in B:
            print("hello from the import", ROOT)
            print("and on stderr", ROOT, f"{ROOT}-tmp", f"{ROOT}_old", file=sys.stderr)
        if "environ" in B:
            os.environ["FAKE_TINTERO_IMPORT"] = "1"
        if "thread" in B:
            import threading, time
            threading.Thread(target=time.sleep, args=(60,), name="fake-import-thread", daemon=True).start()
        if "signal" in B:
            import signal
            signal.signal(signal.SIGUSR1, lambda *a: None)
        if "logging" in B:
            import logging
            logging.getLogger("fake").addHandler(logging.StreamHandler())
        if "write" in B:
            (ROOT / "written-by-import.txt").write_text("x")
        if "subprocess" in B:
            import subprocess
            subprocess.run(["true"])

        def prompt_memo_on():
            return os.environ.get("MAYA_PROMPT_MEMO", "1") != "0"

        def gguf_frontend(path):
            from gguf_reader import GGUFFile
            from strata_tokenizer import Tokenizer
            if "connect" in B:
                import socket
                socket.socket()          # creation alone is refused; nothing here ever connects
            md = GGUFFile(path).metadata
            if "tokenizer.chat_template" not in md:
                raise ValueError(f"{path}: missing tokenizer.chat_template")
            tok = Tokenizer.from_metadata(md)
            return tok, ChatTemplate(source=md["tokenizer.chat_template"], tokenizer_pre=tok.pre)

        def checked_config_effort(cfg, template, maya):
            if "reasoning_effort" not in cfg and maya:
                cfg = dict(cfg, reasoning_effort="auto")
            if isinstance(cfg.get("reasoning_effort"), float):
                raise SystemExit("[tintero] config reasoning_effort: bad")
            return cfg

        def literal_tags(specials):
            return {s: chr(0xE000 + i) for i, s in enumerate(specials or ())}

        LEVELS = {"none": None, "off": None, "auto": "auto", "low": "low", "medium": "medium", "high": "high"}

        def effort_kwargs(value):
            if value is None:
                return {}
            if value == 0:
                return {"enable_thinking": False}
            if str(value) not in LEVELS:
                raise ValueError(f"unknown reasoning effort {value!r}")
            level = LEVELS[str(value)]
            return {"enable_thinking": False} if level is None else {"reasoning_effort": level}

        class Service:
            def chat_prompt(self, req):
                kw = effort_kwargs(req.get("reasoning_effort"))
                if self.default_effort and "reasoning_effort" not in req:
                    kw = effort_kwargs(self.default_effort)
                return list(req["messages"]), None, kw

            def tokenize(self, req):
                if req.get("content") == "KBINT":
                    raise KeyboardInterrupt(str(ROOT))
                if req.get("content") == "EXIT":
                    raise SystemExit(str(ROOT))
                if req.get("content") == "SLOW" and "slow" in B:
                    import time
                    time.sleep(30)
                if "messages" in req:
                    messages, tools, kw = self.chat_prompt(req)
                    prompt = self.template.render(messages, tools=tools, **kw)
                    pieces = prompt.split("\\x00")
                    ids = []
                    for i, piece in enumerate(pieces):     # message text stays text, template markers are special
                        ids += self.tok.encode(piece, parse_special=i % 2 == 0)
                else:
                    ids = self.tok.encode(req["content"], parse_special=req.get("parse_special", True) is not False)
                return {"tokens": ids, "count": len(ids), "max_model_len": self.engine.max_context}

            def detokenize(self, req):
                text = self.tok.decode(req["tokens"])
                return {"content": text, "prompt": text}
    """,
    "REVISION": "0123456789abcdef0123456789abcdef01234567\n",
}


def fake_tree(root, inkling=False, specials=SPECIALS, behaviour=None):
    for name, text in FAKE.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(text).lstrip())
    if behaviour:
        (root / "behaviour.json").write_text(json.dumps(behaviour))
    model = root.parent / "model.gguf"
    model.write_text(json.dumps({"tokenizer.chat_template": "INKLING" if inkling else "QWEN",
                                 "tokenizer.ggml.pre": "ik2" if inkling else "qwen4",
                                 "tokenizer.ggml.specials": specials}))
    return root, model


class FakeTree(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)

    def tree(self, **kw):
        return fake_tree(self.base / "tintero", **kw)

    def config(self, model, **extra):
        path = self.base / "config.json"
        path.write_text("\ufeff" + json.dumps(dict(dict(tokenizer_from_model=True, reasoning_effort="none",
                                                          model_name="m", args=["--model", str(model),
                                                                                "--max-context", "4096"]),
                                                     **extra)))
        return path

    def codec(self, **kw):
        root, model = self.tree(**{k: kw.pop(k) for k in ("inkling", "specials", "behaviour") if k in kw})
        return tc.TinteroCodec(root, model, self.config(model), **kw)


class Wiring(FakeTree):
    def test_client_interface_and_requests(self):
        with self.codec() as codec:
            self.assertEqual(codec.options, dict(model="m", temperature=0, reasoning_effort="none", loop_guard=False))
            self.assertEqual(codec.suffix, [])
            self.assertEqual(codec.text("<|im_end|>"), list(b"<|im_end|>"))       # parse_special false
            self.assertEqual(codec.decode([256, 104, 105]), "<|im_start|>hi")
            ids = codec.chat([dict(role="user", content="hi <|im_end|>")])
            self.assertEqual(codec.decode(ids), "[off]<|im_start|>user\nhi <|im_end|><|im_end|><|im_start|>assistant\n")
            self.assertEqual(ids.count(257), 1)                                   # the literal stayed text
            eff = codec.effective()
            self.assertEqual((eff["default_effort"], eff["max_context"], eff["model_matches_config"]), ("none", 4096, True))
            self.assertEqual(eff["chat_template_kwargs"], {"enable_thinking": False})
        self.assertTrue(codec.integrity["ok"])

    def test_renderer_uses_the_codec(self):
        with self.codec() as codec:
            item = lc.Renderer(fixtures(self.base / "corpus.json"), codec).prepare(lc.Case("lookup", 1, 50), 8192)
        self.assertEqual(item.meta["prompt_n"], len(item.tokens))
        self.assertLessEqual(item.meta["prompt_n"], 8192 - 512)

    def test_config_env_names_and_prompt_memo(self):
        root, model = self.tree()
        with tc.TinteroCodec(root, model, self.config(model, env={"TINTERO_PROMPT_MEMO": "0"})) as codec:
            self.assertFalse(codec.effective()["prompt_memo"])                   # normalised like env_in
        with tc.TinteroCodec(root, model, self.config(model), prompt_memo=False) as codec:
            self.assertFalse(codec.effective()["prompt_memo"])
        with tc.TinteroCodec(root, model, self.config(model)) as codec:
            self.assertTrue(codec.effective()["prompt_memo"])

    def test_without_a_config_the_server_defaults_apply(self):
        root, model = self.tree()
        with tc.TinteroCodec(root, model) as codec:
            eff = codec.effective()
        self.assertEqual((eff["default_effort"], eff["model_name"], eff["model_matches_config"]),
                         ("auto", "inkling-2-mini", None))

    def test_refusals(self):
        root, model = self.tree()
        with self.assertRaisesRegex(ValueError, "embedded tokenizer"):
            tc.TinteroCodec(root, model, self.config(model, tokenizer_from_model=False))
        with self.assertRaisesRegex(ValueError, "Tintero source tree"):
            tc.TinteroCodec(self.base, model)
        other = self.base / "other.gguf"
        other.write_bytes(model.read_bytes())
        with self.assertRaisesRegex(ValueError, "model_matches_config is false"):
            tc.TinteroCodec(root, other, self.config(model))
        with self.assertRaisesRegex(ValueError, "SystemExit|bad"):
            tc.TinteroCodec(root, model, self.config(model, reasoning_effort=0.5))
        model.write_text("not json")
        with self.assertRaises(ValueError):
            tc.TinteroCodec(root, model, self.config(model))

    def test_every_cli_mode_fails_loudly_on_a_wrong_gguf(self):
        root, model = self.tree()
        other = self.base / "other.gguf"
        other.write_bytes(model.read_bytes())
        config = self.config(model)
        common = ["--tintero-src", str(root), "--gguf", str(other), "--config", str(config)]
        for argv in (["render-ls02", *common, "--corpus", "c", "--plan", "p"],
                     ["drift-ls02", *common, "--corpus", "c", "--plan", "p"],
                     ["render-ladder", *common, "--corpus", "c", "--plan", "p"],
                     ["check-run", *common, "--corpus", "c", "run"],
                     ["bench", *common, "--corpus", "c", "run"],
                     ["check-tree", *common]):
            with self.subTest(argv[0]), self.assertRaises(SystemExit) as cm:
                from contextlib import redirect_stderr
                import io
                err = io.StringIO()
                with redirect_stderr(err):
                    tc.main(argv)
            self.assertEqual(cm.exception.code, 2)
            self.assertIn("model_matches_config is false", err.getvalue())
            self.assertNotIn(str(other), err.getvalue())
            self.assertNotIn(self.tmp.name, err.getvalue())

    def test_provenance_hashes_without_paths(self):
        with self.codec() as codec:
            described = codec.describe()
        p = described["provenance"]
        root = self.base / "tintero"
        self.assertEqual(p["tintero_revision"], "0123456789abcdef0123456789abcdef01234567")
        self.assertEqual(p["tintero_sources"]["serve/server.py"],
                         hashlib.sha256((root / "serve/server.py").read_bytes()).hexdigest())
        self.assertEqual(set(tc.SOURCE_FILES) - set(p["tintero_sources"]), set())
        self.assertEqual(p["chat_template_sha256"], hashlib.sha256(b"QWEN").hexdigest())
        self.assertEqual(p["gguf_header_sha256"], hashlib.sha256((self.base / "model.gguf").read_bytes()).hexdigest())
        self.assertTrue(p["tokenizer"]["replay_matches"])
        self.assertEqual(set(p["worker_python"]), {"implementation", "version", "cache_tag"})
        self.assertEqual(len(described["effective_sha256"]), 64)
        text = json.dumps(described)
        self.assertNotIn(self.tmp.name, text)
        self.assertNotIn("model.gguf", text)


class Isolation(FakeTree):
    def test_no_side_effects_on_this_process(self):
        with self.codec():
            pass                                                   # warm up lazy stdlib imports
        path, environ, modules = list(sys.path), dict(os.environ), set(sys.modules)
        with self.codec(behaviour=dict(environ=1, print=1)) as codec:
            codec.chat([dict(role="user", content="x")])
        self.assertEqual(sys.path, path)
        self.assertEqual(dict(os.environ), environ)
        self.assertEqual(set(sys.modules), modules)
        self.assertNotIn("serve", sys.modules)
        self.assertEqual(codec.describe()["import_side_effects"]["environ_changed"], ["FAKE_TINTERO_IMPORT"])

    def test_the_codecs_own_settings_are_not_attributed_to_tintero(self):
        root, model = self.tree()
        with tc.TinteroCodec(root, model, self.config(model, env={"TINTERO_PROMPT_MEMO": "0"})) as codec:
            fx = codec.describe()["import_side_effects"]
        self.assertEqual(fx["environ_changed"], [])
        self.assertEqual(fx["sys_path_added"], ["<tintero>/tools"])      # the fake server's own insert only

    def test_import_side_effects_are_reported(self):
        with self.codec(behaviour=dict(thread=1, signal=1, logging=1)) as codec:
            fx = codec.describe()["import_side_effects"]
        self.assertEqual(fx["threads"], ["fake-import-thread"])
        self.assertEqual(fx["signal_handlers"], ["SIGUSR1"])
        self.assertEqual(fx["log_handlers"], {"fake": 1})
        self.assertIn("<tintero>/tools", fx["sys_path_added"])

    def test_no_bytecode_and_an_unchanged_tree(self):
        root, model = self.tree()
        self.assertEqual(list(root.rglob("__pycache__")), [])
        with tc.TinteroCodec(root, model, self.config(model)) as codec:
            codec.chat([dict(role="user", content="x")])
        self.assertEqual(list(root.rglob("__pycache__")), [])
        self.assertEqual(list(root.rglob("*.pyc")), [])
        i = codec.integrity
        self.assertTrue(i["ok"] and i["tintero_tree"]["unchanged"] and i["gguf_unchanged"] and i["config_unchanged"])
        self.assertEqual((i["tintero_tree"]["bytecode"], i["scratch_files"]), (0, 0))

    def test_a_change_in_the_tree_is_detected(self):
        root, model = self.tree()
        codec = tc.TinteroCodec(root, model, self.config(model))
        (root / "serve" / "__pycache__").mkdir()
        (root / "serve" / "__pycache__" / "x.cpython.pyc").write_bytes(b"")
        os.utime(model, ns=(1, 1))
        codec.close()
        i = codec.integrity
        self.assertFalse(i["ok"])
        self.assertEqual((i["tintero_tree"]["added"], i["tintero_tree"]["bytecode"], i["gguf_unchanged"]), (2, 2, False))

    def test_network_process_and_writes_are_refused_in_the_worker(self):
        for behaviour, error in (("connect", tc.NetworkRefused), ("subprocess", tc.ProcessRefused),
                                 ("write", tc.WriteRefused)):
            with self.subTest(behaviour), tempfile.TemporaryDirectory() as d:
                root, model = fake_tree(Path(d) / "tintero", behaviour={behaviour: 1})
                with self.assertRaises(error):
                    tc.TinteroCodec(root, model)
                self.assertFalse((root / "written-by-import.txt").exists())

    def test_audit_guard_directly(self):
        code = textwrap.dedent("""
            import importlib.util, os, subprocess, sys
            spec = importlib.util.spec_from_file_location("g", sys.argv[1])
            g = importlib.util.module_from_spec(spec); spec.loader.exec_module(g)
            import _socket, ctypes, importlib
            dbm_name = next((n for n in ("_gdbm", "_dbm") if importlib.util.find_spec(n)), None)
            g.install_guard()
            dbm_open = importlib.import_module(dbm_name).open if dbm_name else None
            out = []
            if dbm_open is None:
                def dbm_open(*a):
                    raise g.WriteRefused("no dbm module here")
            for name, f in (("_socket", lambda: _socket.socket()),
                            ("socket", lambda: __import__("socket").socket()),
                            ("getaddrinfo", lambda: __import__("socket").getaddrinfo("localhost", 80)),
                            ("subprocess", lambda: subprocess.run(["true"])),
                            ("system", lambda: os.system("true")),
                            ("write", lambda: open(sys.argv[2], "w")),
                            ("os.open", lambda: os.open(sys.argv[2], os.O_WRONLY | os.O_CREAT)),
                            ("mkdir", lambda: os.mkdir(sys.argv[2])),
                            ("sqlite3", lambda: __import__("sqlite3").connect(sys.argv[2])),
                            ("dbm", lambda: dbm_open(sys.argv[2], "c")),
                            ("fork_exec", lambda: __import__("_posixsubprocess").fork_exec()),
                            ("ctypes", lambda: ctypes.CDLL("libc.so.6")),
                            ("read", lambda: open(sys.argv[1]).read(1))):
                try:
                    f()
                    out.append(name + ":allowed")
                except (g.NetworkRefused, g.ProcessRefused, g.WriteRefused, g.ForeignCodeRefused) as exc:
                    out.append(name + ":" + type(exc).__name__)
            print(",".join(out))
        """)
        target = self.base / "nope"
        out = subprocess.run([sys.executable, "-I", "-B", "-c", code, tc.__file__, str(target)],
                             capture_output=True, text=True, check=True).stdout.strip().split(",")
        self.assertEqual(out, ["_socket:NetworkRefused", "socket:NetworkRefused",
                               "getaddrinfo:NetworkRefused", "subprocess:ProcessRefused", "system:ProcessRefused",
                               "write:WriteRefused", "os.open:WriteRefused", "mkdir:WriteRefused",
                               "sqlite3:WriteRefused", "dbm:WriteRefused", "fork_exec:ProcessRefused",
                               "ctypes:ForeignCodeRefused", "read:allowed"])
        self.assertFalse(target.exists())


class Inkling(FakeTree):
    """longhttp.Client.configure: the suffix depends on the engine kind and on effort none/0 only."""

    def test_suffix_rule_combinations(self):
        cases = [  # (template is Inkling, engine_kind argument, effort, expected suffix)
            (True, None, "none", [258, 259]), (True, None, 0, [258, 259]),
            (True, None, "low", []), (True, None, "medium", []), (True, None, "high", []),
            (True, "qwen4", "none", []),                  # Inkling template, non-Inkling engine: no suffix
            (False, "ik2", "none", [258, 259]),           # engine decides, as in the Client
            (False, None, "none", []),
        ]
        for inkling, engine, effort, suffix in cases:
            with self.subTest(inkling=inkling, engine=engine, effort=effort), tempfile.TemporaryDirectory() as d:
                root, model = fake_tree(Path(d) / "t", inkling=inkling)
                with tc.TinteroCodec(root, model, effort=effort, engine_kind=engine) as codec:
                    self.assertEqual(codec.suffix, suffix)
                    self.assertEqual(codec.effective()["engine_kind_source"],
                                     "argument" if engine else "inferred from the chat template")
                    ids = codec.chat([dict(role="user", content="hi")])
                    self.assertEqual(ids[len(ids) - len(suffix):] if suffix else [], suffix)
                    # marker text inside a message stays text: the suffix is still appended once
                    text = codec.chat([dict(role="user", content="x <|message_model|><|content_text|>")])
                    self.assertEqual(text.count(258), 1 if suffix else 0)

    def test_unknown_or_numeric_levels_are_the_servers_400(self):
        root, model = self.tree(inkling=True)
        with tc.TinteroCodec(root, model, effort=50) as codec:
            self.assertEqual(codec.suffix, [])
            with self.assertRaisesRegex(ValueError, "unknown reasoning effort"):
                codec.chat([dict(role="user", content="hi")])

    def test_markers_that_are_not_special_tokens_are_refused(self):
        root, model = self.tree(inkling=False, specials=SPECIALS[:2])
        with self.assertRaisesRegex(ValueError, "Inkling segment markers"):
            tc.TinteroCodec(root, model, engine_kind="ik2")


class Redaction(FakeTree):
    """No error path may print a private path, a weights file name or a config value."""

    def run_cli(self, argv, env=None):
        proc = subprocess.run([sys.executable, "-m", "benchmancer.tintero_codec", *argv], capture_output=True,
                              text=True, cwd=Path(__file__).resolve().parents[1], env=env)
        return proc.returncode, proc.stdout + proc.stderr

    def secret_tree(self):
        root, model = self.tree()
        secret = self.base / "SECRETDIR"
        secret.mkdir()
        weights = secret / "SECRET-WEIGHTS-00001-of-00002.gguf"
        weights.write_bytes(model.read_bytes())
        return root, weights

    def assertClean(self, text):
        self.assertNotIn("SECRET", text)
        self.assertNotIn(self.tmp.name, text)

    def test_frontend_errors(self):
        root, weights = self.secret_tree()
        md = json.loads(weights.read_text())
        for content, expected in ((json.dumps({k: v for k, v in md.items() if k != "tokenizer.chat_template"}),
                                   "missing tokenizer.chat_template"), ("BADMAGIC", "not a GGUF file")):
            with self.subTest(expected):
                weights.write_text(content)
                env = dict(os.environ, BENCHMANCER_TINTERO_DEBUG="1")
                code, out = self.run_cli(["check-tree", "--tintero-src", str(root), "--gguf", str(weights)], env)
                self.assertEqual(code, 2)
                self.assertIn(expected, out)
                self.assertIn("Traceback", out)          # the debug traceback is printed, redacted
                self.assertClean(out)
                with self.assertRaises(ValueError) as cm:
                    tc.TinteroCodec(root, weights)
                self.assertClean(str(cm.exception))

    def test_weights_names_without_an_extension_or_behind_a_link(self):
        root, model = self.tree()
        secret = self.base / "SECRETDIR"
        secret.mkdir()
        plain = secret / "SECRETWEIGHTS"
        plain.write_text("BADMAGIC")
        target = secret / "SECRETTARGET"
        target.write_text("BADMAGIC")
        link = self.base / "link.gguf"
        link.symlink_to(target)
        for weights in (plain, link):
            with self.subTest(weights=weights.name):
                with self.assertRaises(ValueError) as cm:
                    tc.TinteroCodec(root, weights)
                self.assertIn("not a GGUF file", str(cm.exception))
                self.assertClean(str(cm.exception))
                code, out = self.run_cli(["check-tree", "--tintero-src", str(root), "--gguf", str(weights)])
                self.assertEqual(code, 2)
                self.assertClean(out)

    def test_path_like_model_names_are_hashed(self):
        root, model = self.tree()
        config = self.config(model, model_name="/SECRETDIR/SECRET-model.gguf")
        with tc.TinteroCodec(root, model, config) as codec:
            described = json.dumps(codec.describe())
            self.assertEqual(codec.options["model"], "/SECRETDIR/SECRET-model.gguf")   # still sent as given
        self.assertClean(described)
        self.assertIn("<redacted sha256:", described)
        with tc.TinteroCodec(root, model, model="rel/SECRET-name") as codec:
            self.assertClean(json.dumps(codec.describe()))

    def test_bad_config_types_are_usage_errors(self):
        root, model = self.tree()
        for bad in (dict(args=5), dict(cwd={"x": 1}), dict(args=["--model", 3]), dict(env=[1]),
                    dict(reasoning_effort=[1])):
            with self.subTest(bad=bad):
                config = self.config(model, **bad)
                code, out = self.run_cli(["check-tree", "--tintero-src", str(root), "--config", str(config)])
                self.assertEqual(code, 2, out)
                self.assertNotIn("Traceback", out)

    def test_secrets_next_to_word_characters(self):
        root = "/srv/PRIVROOT/tree"
        path = "/srv/PRIVDIR/WEIGHTSNAME-00001-of-00002.gguf"
        name = "WEIGHTSNAME-00001-of-00002.gguf"
        bare = "PRIVWEIGHTS"                         # a distinctive name with no extension
        secrets = tc.secrets_of(root, path, names={bare, "model"})
        forms = [f"{path}-tmp", f"{path}_x", f"{root}-old", f"shard-{bare}", f".{bare}", f"x_{bare}",
                 f"{bare}-00001-of-00002", f"{bare}_backup", f"{bare}-tmp", repr(f"a\n{path}"),
                 json.dumps(f"a\t{root}"), f"{name.upper()}", f"see {name.lower()} here", f"a\\n{bare}"]
        for form in forms:
            with self.subTest(form=form):
                out = tc.redact(form, secrets)
                for piece in ("PRIV", "WEIGHTSNAME", "weightsname"):
                    self.assertNotIn(piece, out)
        # short word-like names stay whole-token only, so the words around them survive
        self.assertEqual(tc.redact("model_matches_config is false", secrets), "model_matches_config is false")
        self.assertEqual(tc.redact("a model here", secrets), "a <redacted> here")
        self.assertEqual(tc.redact("a\\nmodel", secrets), "a\\n<redacted>")

    def test_worker_stderr_next_to_word_characters(self):
        root, model = self.tree(behaviour=dict(print=1))
        script = textwrap.dedent("""
            import sys
            from benchmancer import tintero_codec as tc
            codec = tc.TinteroCodec(sys.argv[1], sys.argv[2])
            codec.close()
        """)
        # the fake server prints ROOT, ROOT-tmp and ROOT_old on stderr at import
        proc = subprocess.run([sys.executable, "-c", script, str(root), str(model)], capture_output=True, text=True,
                              cwd=Path(__file__).resolve().parents[1])
        self.assertIn("and on stderr <redacted> <redacted>-tmp <redacted>_old", proc.stderr)
        self.assertNotIn(str(root), proc.stdout + proc.stderr)
        self.assertNotIn(self.tmp.name, proc.stdout + proc.stderr)

    def test_bytes_repr_of_non_ascii_secrets(self):
        secret = "/srv/PRIVDIR/año-pesos.gguf"
        secrets = tc.secrets_of(secret)
        for form in (repr(secret.encode()), repr(secret.encode())[2:-1], json.dumps(secret),
                     secret.encode("unicode_escape").decode()):
            with self.subTest(form=form):
                out = tc.redact(form, secrets)
                self.assertNotIn("PRIVDIR", out)
                self.assertNotIn("pesos", out)

    def test_escaped_forms_are_redacted(self):
        secrets = tc.secrets_of(names={"SECRET-é-name"})
        for form in (json.dumps("x/SECRET-é-name"), repr("SECRET-é-name"),
                     "SECRET-é-name".encode("unicode_escape").decode()):
            with self.subTest(form=form):
                self.assertNotIn("SECRET", tc.redact(form, secrets))

    def test_missing_files_and_interpreter(self):
        root, weights = self.secret_tree()
        config = self.base / "SECRETDIR" / "SECRET-config.json"
        config.write_text(json.dumps(dict(tokenizer_from_model=True, model_name="m",
                                          args=["--model", str(weights)])))
        missing = str(self.base / "SECRETDIR" / "SECRET-missing")
        cases = (["check-tree", "--tintero-src", str(root), "--config", missing + ".json"],
                 ["check-tree", "--tintero-src", str(root), "--gguf", missing + ".gguf"],
                 ["check-tree", "--tintero-src", str(root), "--config", str(config), "--python", missing],
                 ["render-ls02", "--tintero-src", str(root), "--config", str(config), "--corpus", missing,
                  "--plan", missing],
                 ["check-run", "--tintero-src", str(root), "--config", str(config), "--corpus", missing, missing],
                 ["check-tree", "--tintero-src", missing, "--config", str(config)])
        for argv in cases:
            with self.subTest(argv=argv[0]):
                code, out = self.run_cli(argv)
                self.assertEqual(code, 2, out)
                self.assertClean(out)

    def test_no_scratch_left_when_the_worker_cannot_start(self):
        root, model = self.tree()
        pattern = lambda: set(Path(tempfile.gettempdir()).glob("tintero-codec-*"))
        before = pattern()
        with self.assertRaises(OSError):
            tc.TinteroCodec(root, model, python=str(self.base / "no-such-python"))
        self.assertEqual(pattern() - before, set())

    def test_no_scratch_left_when_the_protocol_breaks(self):
        root, model = self.tree()
        pattern = lambda: set(Path(tempfile.gettempdir()).glob("tintero-codec-*"))
        before = pattern()
        with unittest.mock.patch.object(tc, "_send", side_effect=TypeError("broken")):
            with self.assertRaises(TypeError):
                tc.TinteroCodec(root, model)
        codec = tc.TinteroCodec(root, model)
        with unittest.mock.patch.object(tc, "_send", side_effect=TypeError("broken")):
            codec.close()
        self.assertIsNotNone(codec.proc.poll())
        self.assertEqual(pattern() - before, set())

    def test_check_run_and_bench_require_a_config(self):
        root, model = self.tree()
        for argv in (["check-run", "--tintero-src", str(root), "--gguf", str(model), "--corpus", "c", "run"],
                     ["bench", "--tintero-src", str(root), "--gguf", str(model), "--corpus", "c", "run"],
                     ["check-run", "--tintero-src", str(root), "--gguf", str(model), "--config", "c",
                      "--corpus", "c", "run", "--limit", "0"]):
            with self.subTest(argv=argv[0]):
                code, out = self.run_cli(argv)
                self.assertEqual(code, 2)
                self.assertRegex(out, "required: --config|positive integer")

    def test_bench_exits_3_when_the_tree_changes(self):
        root, model = self.tree()
        config = self.config(model)

        def touching(corpus, run_dir, codec):
            (root / f"changed-{codec.proc.pid}").write_text("x")
            return dict(scope="full", all_match=True, cases=1, seconds=0.0)
        from contextlib import redirect_stdout
        import io
        with unittest.mock.patch.object(tc, "check_run", touching), redirect_stdout(io.StringIO()) as out:
            code = tc.main(["bench", "--tintero-src", str(root), "--config", str(config), "--corpus", "c", "run"])
        self.assertEqual(code, 3)
        rows = json.loads(out.getvalue())
        self.assertEqual([r["integrity"] for r in rows], [False] * 4)
        self.assertFalse(any(r["certified"] for r in rows))

    def test_redact(self):
        text = "x /a/B/SECRET.gguf: y; ~/c d NAME.gguf 0/125 and/or"
        self.assertEqual(tc.redact(text), "x <path>: y; <path> d <gguf> 0/125 and/or")
        secrets = tc.secrets_of({"a": "rel/secret-value-here", "b": "d/WEIGHTS-NAME.GGUF"})
        self.assertEqual(tc.redact("k rel/secret-value-here WEIGHTS-NAME.GGUF", secrets), "k <redacted> <redacted>")
        self.assertEqual(tc.redact("tintero_codec python3.14 ok", secrets), "tintero_codec python3.14 ok")


class Interrupts(FakeTree):
    """KeyboardInterrupt, SystemExit, SIGINT and stray output never reveal the Tintero root."""

    SCRIPT = textwrap.dedent("""
        import sys
        from benchmancer import tintero_codec as tc
        codec = tc.TinteroCodec(sys.argv[1], sys.argv[2])
        for probe in ("KBINT", "EXIT"):
            try:
                codec.text(probe)
            except (tc.WorkerError, ValueError) as exc:
                print("refused", type(exc).__name__, exc)
            codec.close()
            codec = tc.TinteroCodec(sys.argv[1], sys.argv[2])
        codec.close()
    """)

    def test_interrupts_and_prints_are_redacted(self):
        root, model = self.tree(behaviour=dict(print=1))
        proc = subprocess.run([sys.executable, "-c", self.SCRIPT, str(root), str(model)], capture_output=True,
                              text=True, cwd=Path(__file__).resolve().parents[1])
        out = proc.stdout + proc.stderr
        self.assertEqual(proc.returncode, 0, out)
        self.assertIn("refused WorkerError <redacted>", out)                 # KeyboardInterrupt
        self.assertIn("refused ValueError <redacted>", out)                  # SystemExit, as Tintero's own
        self.assertIn("hello from the import", out)
        self.assertIn("and on stderr", out)
        self.assertNotIn(str(root), out)
        self.assertNotIn(self.tmp.name, out)

    def test_ctrl_c_in_the_cli_closes_and_exits_130(self):
        root, model = self.tree()
        closed = []
        real_close = tc.TinteroCodec.close

        def close(codec):
            closed.append(True)
            return real_close(codec)

        from contextlib import redirect_stderr
        import io
        with unittest.mock.patch.object(tc.TinteroCodec, "chat", side_effect=KeyboardInterrupt), \
                unittest.mock.patch.object(tc.TinteroCodec, "close", close), redirect_stderr(io.StringIO()) as err:
            code = tc.main(["check-tree", "--tintero-src", str(root), "--gguf", str(model)])
        self.assertEqual((code, err.getvalue()), (130, "interrupted\n"))
        self.assertTrue(closed)

    def test_sigint_is_ignored_by_the_worker(self):
        import signal
        root, model = self.tree()
        with tc.TinteroCodec(root, model) as codec:
            os.kill(codec.proc.pid, signal.SIGINT)
            __import__("time").sleep(0.2)
            self.assertIsNone(codec.proc.poll())
            self.assertEqual(codec.text("ok"), list(b"ok"))
        self.assertTrue(codec.integrity["ok"])


class Poisoned(FakeTree):
    def test_an_interrupted_call_poisons_the_codec(self):
        root, model = self.tree()
        codec = tc.TinteroCodec(root, model)
        scratch = codec.scratch
        with unittest.mock.patch.object(tc, "_receive_fd", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                codec.text("x")
        self.assertTrue(codec.poisoned)
        with self.assertRaisesRegex(tc.WorkerError, "interrupted mid-call"):
            codec.text("y")
        integrity = codec.close()
        self.assertIsNotNone(codec.proc.poll())
        self.assertTrue(integrity["poisoned"])
        self.assertIsNone(integrity["ok"])                      # unknown, never certified
        self.assertTrue(integrity["tintero_tree"]["unchanged"])
        self.assertFalse(scratch.exists())
        self.assertFalse(tc.certify(dict(scope="full", all_match=True), codec)["certified"])


class Timeout(FakeTree):
    def test_a_silent_worker_is_stopped(self):
        root, model = self.tree(behaviour=dict(slow=1))
        codec = tc.TinteroCodec(root, model, timeout=1)
        t = __import__("time").monotonic()
        with self.assertRaisesRegex(tc.WorkerError, "did not answer within 1 s"):
            codec.text("SLOW")
        self.assertLess(__import__("time").monotonic() - t, 10)
        codec.close()
        self.assertIsNotNone(codec.proc.poll())


class CheckRun(unittest.TestCase):
    """Plan and record correspondence, partial versus full scope."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        base = Path(self.tmp.name)
        self.corpus = fixtures(base / "corpus.json")
        self.codec = Codec()
        self.codec.options = dict(model="m", temperature=0, reasoning_effort="none", loop_guard=False)
        self.codec.suffix = []
        self.codec.model_matches_config, self.codec.integrity = True, dict(ok=True)
        self.run = base / "run-x"
        self.run.mkdir()
        plan = [dict(id=f"w{i}", window=8192, family="lookup", seed=i, depth=50) for i in range(3)]
        (self.run / "manifest.json").write_text(json.dumps(dict(
            run_id="run-x", plan=plan, corpus_sha256=self.corpus.digest, request=self.codec.options,
            rendered_suffix_ids=[])))
        renderer = lc.Renderer(self.corpus, self.codec)
        self.rows = [dict(renderer.prepare(lc.Case("lookup", i, 50), 8192).meta, rid=f"run-x/w{i}/0", group=f"w{i}")
                     for i in range(3)]

    def write(self, rows):
        with (self.run / "cases.jsonl").open("w") as f:
            for row in rows:
                f.write(json.dumps(row) + "\n")

    def check(self, **kw):
        return tc.certify(tc.check_run(self.corpus, self.run, self.codec, **kw), self.codec)

    def test_full_is_certified_and_partial_is_not(self):
        self.write(self.rows)
        full = self.check()
        self.assertEqual((full["scope"], full["certified"], full["cases"]), ("full", True, 3))
        part = self.check(limit=2)
        self.assertEqual((part["scope"], part["certified"], part["cases"]), ("partial (limit 2 of 3)", False, 2))
        self.assertFalse(part["certification"]["scope_full"])

    def test_no_certificate_without_the_config_model_or_a_verified_tree(self):
        self.write(self.rows)
        for model, integrity, reason in ((None, dict(ok=True), "model_matches_config"),
                                         (True, dict(ok=None), "integrity_ok"),
                                         (True, dict(ok=False), "integrity_ok"), (True, None, "integrity_ok")):
            with self.subTest(model=model, integrity=integrity):
                self.codec.model_matches_config, self.codec.integrity = model, integrity
                result = self.check()
                self.assertTrue(result["all_match"])
                self.assertFalse(result["certified"])
                self.assertFalse(result["certification"][reason])

    def test_malformed_records_and_limits(self):
        line = json.dumps(self.rows[0])
        forged = line[:-1] + ', "tokens_sha256": "' + self.rows[0]["tokens_sha256"] + '"}'
        fake_first = '{"tokens_sha256": "0", ' + line[1:]
        for text, message in ((fake_first, "duplicate key"), (forged, "duplicate key"),
                              ("[1, 2]", "not a JSON object"), ('"x"', "not a JSON object")):
            with self.subTest(text=text[:30]):
                with (self.run / "cases.jsonl").open("w") as f:
                    f.write(text + "\n" + "\n".join(json.dumps(r) for r in self.rows[1:]) + "\n")
                with self.assertRaisesRegex(ValueError, message):
                    self.check()
        self.write(self.rows)
        for limit in (0, -1, True, 1.5):
            with self.subTest(limit=limit), self.assertRaisesRegex(ValueError, "positive integer"):
                self.check(limit=limit)

    def test_duplicate_missing_extra_and_empty(self):
        for rows, message in ((self.rows + self.rows[:1], "duplicate request ids"),
                              (self.rows[:2], "planned requests without a record"),
                              (self.rows + [dict(self.rows[0], rid="run-x/w9/0")], "records not in the plan"),
                              ([], "empty run")):
            with self.subTest(message):
                self.write(rows)
                with self.assertRaisesRegex(ValueError, message):
                    self.check()
        self.write(self.rows[:2])
        part = self.check(limit=5)                  # a partial check may run on an incomplete run, uncertified
        self.assertEqual((part["missing"], part["cases"], part["certified"]), (1, 2, False))

    def test_a_mismatch_is_reported_and_not_certified(self):
        self.write([dict(self.rows[0], prompt_n=self.rows[0]["prompt_n"] + 1)] + self.rows[1:])
        result = self.check()
        self.assertFalse(result["certified"])
        self.assertEqual(result["mismatches"], [dict(rid="run-x/w0/0", messages=True, prompt_n=False, tokens=True,
                                                     prompt_delta=-1)])

    def test_options_must_match_the_run(self):
        self.write(self.rows)
        self.codec.options = dict(self.codec.options, reasoning_effort="low")
        with self.assertRaisesRegex(ValueError, "request options"):
            self.check()


ENV = os.environ.get
SRC, PY = ENV("BENCHMANCER_TINTERO_SRC"), ENV("BENCHMANCER_TINTERO_PYTHON")
REAL = bool(SRC and Path(SRC, "serve", "server.py").is_file() and (ENV("BENCHMANCER_TINTERO_CONFIG")
                                                                  or ENV("BENCHMANCER_TINTERO_GGUF")))


@unittest.skipUnless(REAL, "needs BENCHMANCER_TINTERO_SRC and a config or GGUF")
class RealTintero(unittest.TestCase):
    def codec(self, **kw):
        return tc.TinteroCodec(SRC, ENV("BENCHMANCER_TINTERO_GGUF"), ENV("BENCHMANCER_TINTERO_CONFIG"),
                               python=PY, **kw)

    def test_frontend_and_an_unchanged_tree(self):
        with self.codec() as codec:
            messages = [dict(role="system", content="a <|im_end|> b"), dict(role="user", content="hola")]
            ids = codec.chat(messages)
            self.assertIn("a <|im_end|> b", codec.decode(ids))
            self.assertEqual(codec.decode(codec.text("héllo wörld")), "héllo wörld")
            end = codec.text("<|im_end|>")
            self.assertGreater(len(end), 1)                          # a literal in text is not the special token
            described = codec.describe()
        self.assertTrue(codec.integrity["ok"], codec.integrity)
        self.assertTrue(described["provenance"]["tokenizer"]["replay_matches"])
        self.assertIsNotNone(described["provenance"]["tintero_revision"])
        self.assertNotIn(SRC, json.dumps(described))

    @unittest.skipUnless(ENV("BENCHMANCER_TINTERO_RUN") and ENV("BENCHMANCER_TINTERO_CORPUS"),
                         "needs BENCHMANCER_TINTERO_RUN and BENCHMANCER_TINTERO_CORPUS")
    def test_closed_run_rerenders_exactly(self):
        run = Path(ENV("BENCHMANCER_TINTERO_RUN"))
        with self.codec(model=json.loads((run / "manifest.json").read_text())["request"]["model"]) as codec:
            result = tc.check_run(ENV("BENCHMANCER_TINTERO_CORPUS"), run, codec)
        result = tc.certify(result, codec)
        self.assertTrue(result["certified"], (result["certification"], result["mismatches"]))
        self.assertTrue(codec.integrity["ok"])


INKLING = ENV("BENCHMANCER_TINTERO_INKLING_GGUF")


@unittest.skipUnless(SRC and INKLING and Path(INKLING).is_file(), "needs BENCHMANCER_TINTERO_INKLING_GGUF")
class RealInkling(unittest.TestCase):
    def test_levels_and_engine_kind(self):
        for effort, engine, suffixed in (("none", None, True), (0, None, True), ("low", None, False),
                                         ("high", None, False), ("none", "qwen4", False)):
            with self.subTest(effort=effort, engine=engine), \
                    tc.TinteroCodec(SRC, INKLING, effort=effort, engine_kind=engine, python=PY) as codec:
                self.assertEqual(bool(codec.suffix), suffixed)
                ids = codec.chat([dict(role="user", content="hola <|message_model|><|content_text|>")])
                if suffixed:
                    self.assertEqual(ids[-2:], codec.suffix)
                    self.assertEqual(codec.decode(codec.suffix), tc.INKLING_MARKERS)
                    self.assertEqual(sum(ids[i:i + 2] == codec.suffix for i in range(len(ids))), 1)
            self.assertTrue(codec.integrity["ok"])
        with tc.TinteroCodec(SRC, INKLING, effort=50, python=PY) as codec:
            with self.assertRaisesRegex(ValueError, "unknown reasoning effort"):
                codec.chat([dict(role="user", content="hola")])


if __name__ == "__main__":
    unittest.main()

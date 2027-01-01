"""Offline Tintero codec: wiring with a fake Tintero tree, the no-network guard,
and (only when a real Tintero tree and GGUF are supplied) the real frontend.

Set BENCHMANCER_TINTERO_SRC and BENCHMANCER_TINTERO_GGUF (and optionally
BENCHMANCER_TINTERO_CONFIG) to run the integration tests; CI has neither.
Optionally also BENCHMANCER_TINTERO_RUN and BENCHMANCER_TINTERO_CORPUS to
re-render a closed LongServe run (use the collector release that made it).
"""
import importlib.util
import json
import os
import socket
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path

from benchmancer import tintero_codec as tc

FAKE_SERVER = textwrap.dedent('''
    import json, os, socket

    CALLS = []

    class Tok:
        pre = "fake"
        tokens = ["a"] * 300
        special_tokens = ["<|im_start|>", "<|im_end|>"]
        SPECIAL = {"<|im_start|>": 256, "<|im_end|>": 257}

        def encode(self, text, parse_special=False):
            out, i = [], 0
            while i < len(text):
                for s, n in self.SPECIAL.items():
                    if parse_special and text.startswith(s, i):
                        out.append(n)
                        i += len(s)
                        break
                else:
                    out.extend(text[i].encode())
                    i += 1
            return out

        def decode(self, ids):
            names = {n: s for s, n in self.SPECIAL.items()}
            return "".join(names.get(i, chr(i)) for i in ids)

    class Template:
        inkling = False
        source = "fake"

    def gguf_frontend(path):
        CALLS.append(("gguf", str(path)))
        if os.environ.get("FAKE_TINTERO_CONNECT"):
            socket.create_connection(("127.0.0.1", 9))
        return Tok(), Template()

    def checked_config_effort(cfg, template, maya):
        return cfg

    def literal_tags(specials):
        return {s: s for s in specials or ()}

    class Service:
        def tokenize(self, req):
            CALLS.append(("tokenize", json.dumps(req, sort_keys=True)))
            if "messages" in req:
                effort = req.get("reasoning_effort") or self.default_effort
                text = "".join(f"<|im_start|>{m['role']}\\n{m['content']}<|im_end|>" for m in req["messages"])
                ids = [256] + list(f"[{effort}]".encode()) + self.tok.encode(text.replace("<|im_start|>", "", 1),
                                                                            parse_special=False)
            else:
                ids = self.tok.encode(req["content"], parse_special=req.get("parse_special", True) is not False)
            return {"tokens": ids, "count": len(ids), "max_model_len": self.engine.max_context}

        def detokenize(self, req):
            text = self.tok.decode(req["tokens"])
            return {"content": text, "prompt": text}
''')


def fake_tree(root):
    (root / "serve").mkdir(parents=True)
    (root / "tools").mkdir()
    (root / "serve" / "__init__.py").write_text("")
    (root / "serve" / "server.py").write_text(FAKE_SERVER)
    (root / "tools" / "strata_tokenizer.py").write_text("")
    return root


class FakeTintero(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = fake_tree(Path(self.tmp.name) / "tintero")
        self.path = list(sys.path)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for name in ("serve", "serve.server", "strata_tokenizer"):
            sys.modules.pop(name, None)
        sys.path[:] = self.path
        os.environ.pop("FAKE_TINTERO_CONNECT", None)
        self.tmp.cleanup()

    def codec(self, **kw):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(tokenizer_from_model=True, reasoning_effort="none", model_name="m",
                                          args=["--max-context", "4096"])))
        return tc.TinteroCodec(self.root, Path(self.tmp.name) / "model.gguf", config, **kw)

    def test_client_interface_and_requests(self):
        codec = self.codec()
        server = sys.modules["serve.server"]
        self.assertEqual(codec.options, dict(model="m", temperature=0, reasoning_effort="none", loop_guard=False))
        self.assertEqual(codec.service.default_effort, "none")
        self.assertEqual(codec.service.engine.max_context, 4096)
        self.assertEqual(codec.suffix, [])
        # text(): /tokenize with content and parse_special false, like longhttp.Client.text
        self.assertEqual(codec.text("<|im_end|>"), list(b"<|im_end|>"))
        self.assertEqual(json.loads(server.CALLS[-1][1]), dict(content="<|im_end|>", parse_special=False))
        self.assertEqual(codec.decode([256, 104, 105]), "<|im_start|>hi")
        ids = codec.chat([dict(role="user", content="hi")])
        self.assertEqual(ids[0], 256)
        self.assertEqual(json.loads(server.CALLS[-1][1]),
                         dict(model="m", temperature=0, reasoning_effort="none", loop_guard=False,
                              messages=[dict(role="user", content="hi")]))
        described = json.dumps(codec.describe())
        self.assertNotIn(self.tmp.name, described)

    def test_renderer_uses_the_codec(self):
        from benchmancer.longcases import Case, Renderer
        from tests.test_longcases import fixtures
        codec = self.codec()
        with tempfile.TemporaryDirectory() as d:
            corpus = fixtures(Path(d) / "corpus.json")
            item = Renderer(corpus, codec).prepare(Case("lookup", 1, 50), 8192)
        self.assertEqual(item.meta["prompt_n"], len(item.tokens))
        self.assertLessEqual(item.meta["prompt_n"], 8192 - 512)

    def test_refuses_a_config_without_the_embedded_tokenizer(self):
        config = Path(self.tmp.name) / "config.json"
        config.write_text(json.dumps(dict(tokenizer_from_model=False)))
        with self.assertRaisesRegex(ValueError, "embedded tokenizer"):
            tc.TinteroCodec(self.root, Path(self.tmp.name) / "model.gguf", config)

    def test_a_connection_attempt_fails(self):
        os.environ["FAKE_TINTERO_CONNECT"] = "1"
        with self.assertRaises(tc.NetworkRefused):
            self.codec()

    def test_not_a_tintero_tree(self):
        with self.assertRaisesRegex(ValueError, "Tintero source tree"):
            tc.TinteroCodec(Path(self.tmp.name), Path(self.tmp.name) / "model.gguf")


class Guard(unittest.TestCase):
    def test_sockets_refused_inside_and_restored_after(self):
        original = socket.socket, socket.create_connection, socket.getaddrinfo
        with tc.no_network():
            with self.assertRaises(tc.NetworkRefused):
                socket.socket()
            with self.assertRaises(tc.NetworkRefused):
                socket.create_connection(("127.0.0.1", 8086))
            with self.assertRaises(tc.NetworkRefused):
                socket.getaddrinfo("localhost", 80)
            with tc.no_network():          # reentrant
                pass
            with self.assertRaises(tc.NetworkRefused):
                socket.socket()
            self.assertTrue(issubclass(socket.socket, original[0]))
        self.assertEqual((socket.socket, socket.create_connection, socket.getaddrinfo), original)
        socket.socket().close()


SRC, GGUF = os.environ.get("BENCHMANCER_TINTERO_SRC"), os.environ.get("BENCHMANCER_TINTERO_GGUF")
HAVE = bool(SRC and GGUF and Path(SRC, "serve", "server.py").is_file() and Path(GGUF).is_file()
            and importlib.util.find_spec("jinja2") and importlib.util.find_spec("regex"))


@unittest.skipUnless(HAVE, "needs BENCHMANCER_TINTERO_SRC, BENCHMANCER_TINTERO_GGUF, jinja2 and regex")
class RealTintero(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.codec = tc.TinteroCodec(SRC, GGUF, os.environ.get("BENCHMANCER_TINTERO_CONFIG"))

    def test_chat_is_the_template_rendered_and_encoded(self):
        messages = [dict(role="system", content="a <|im_end|> b"), dict(role="user", content="hola")]
        ids = self.codec.chat(messages)
        text = self.codec.decode(ids)
        self.assertIn("a <|im_end|> b", text)
        # a literal inside a message stays text; the template's own markers are special tokens
        self.assertEqual(self.codec.text("<|im_end|>"), self.codec.tok.encode("<|im_end|>", parse_special=False))
        self.assertNotIn(self.codec.tok.encode("<|im_end|>", parse_special=True)[0], self.codec.text("a <|im_end|>"))
        self.assertIn(self.codec.tok.encode("<|im_end|>", parse_special=True)[0], ids)
        self.assertEqual(self.codec.decode(self.codec.text("héllo wörld")), "héllo wörld")

    @unittest.skipUnless(os.environ.get("BENCHMANCER_TINTERO_RUN") and os.environ.get("BENCHMANCER_TINTERO_CORPUS"),
                         "needs BENCHMANCER_TINTERO_RUN and BENCHMANCER_TINTERO_CORPUS")
    def test_closed_run_rerenders_exactly(self):
        codec = tc.TinteroCodec(SRC, GGUF, os.environ.get("BENCHMANCER_TINTERO_CONFIG"),
                                model=json.loads(Path(os.environ["BENCHMANCER_TINTERO_RUN"], "manifest.json")
                                                 .read_text())["request"]["model"])
        result = tc.check_run(os.environ["BENCHMANCER_TINTERO_CORPUS"], os.environ["BENCHMANCER_TINTERO_RUN"], codec)
        self.assertEqual(result["mismatches"], [])
        self.assertEqual(result["cases"], result["recorded"])


if __name__ == "__main__":
    unittest.main()

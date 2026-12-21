import json
import shutil
import tempfile
import unittest
from pathlib import Path

from benchmancer.pages import build
from tests.test_results import MODELS


class PagesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "results"
        self.out = self.root.parent / "public"
        self.first = self.root / "2026-12-21" / "qwen4"
        shutil.copytree(MODELS[0], self.first)

    def test_new_model_and_multiple_dates(self):
        second = self.root / "2026-12-22" / "arbitrary-folder"
        second.mkdir(parents=True)
        for file in ("scores.jsonl", "protocol.json"):
            (second / file).write_text(
                (self.first / file).read_text().replace('"qwen4"', '"model-3"')
            )
        (second / "private.txt").write_text("never publish")
        build(self.root, self.out)
        self.assertEqual(list(self.out.iterdir()), [self.out / "index.html"])
        html = (self.out / "index.html").read_text()
        self.assertIn('"model": "model-3"', html)
        self.assertIn('"model": "qwen4"', html)
        self.assertIn('"date": "2026-12-22"', html)
        self.assertNotIn("never publish", html)

    def test_incompatible_inputs_have_separate_pages(self):
        second = self.root / "2026-12-22" / "another"
        shutil.copytree(MODELS[1], second)
        # Sidecars are bound to the exact scores, so an edited export drops them.
        (second / "telemetry.json").unlink()
        (second / "scoring.json").unlink()
        file = second / "scores.jsonl"
        rows = file.read_text().splitlines()
        rows[0] = json.dumps(dict(json.loads(rows[0]), fixture_sha256="b" * 64))
        file.write_text("\n".join(rows))
        build(self.root, self.out)
        current = (self.out / "index.html").read_text()
        self.assertIn("grupo-2.html", current)
        self.assertNotIn('"model": "qwen4"', current)
        self.assertIn('"model": "qwen4"', (self.out / "grupo-2.html").read_text())

    def test_raw_or_incomplete_runs_block_publication(self):
        scores = self.first / "scores.jsonl"
        rows = scores.read_text().splitlines()
        scores.write_text("\n".join(rows[:-1]))
        with self.assertRaisesRegex(ValueError, "incomplete"):
            build(self.root, self.out)
        rows[0] = json.dumps(dict(json.loads(rows[0]), diagnostics="private"))
        scores.write_text("\n".join(rows))
        with self.assertRaisesRegex(ValueError, "benchmancer.export"):
            build(self.root, self.out)
        scores.unlink()
        with self.assertRaisesRegex(ValueError, "expected protocol"):
            build(self.root, self.out)
        self.assertFalse(self.out.exists())

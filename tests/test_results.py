"""Release checks for the public dataset and its privacy boundary."""

import contextlib
import io
import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from benchmancer.export import export, score
from benchmancer.matrix import read_rows, run
from benchmancer.matrix_report import load_runs, report

ROOT = Path(__file__).resolve().parents[1] / "results" / "2026-12-21"
MODELS = [ROOT / "qwen4", ROOT / "nemochonk-nano"]


class PublicResults(unittest.TestCase):
    def test_published_report(self):
        runs = load_runs(MODELS)
        self.assertEqual([len(rows) for rows in runs.values()], [50] * 4)
        self.assertEqual([sum(r["passed"] for r in rows.values()) for rows in runs.values()], [41, 42, 39, 32])
        for rows in runs.values():
            for row in rows.values():
                self.assertEqual(row, score(row))
                self.assertRegex(row["fixture_sha256"], r"^[a-f0-9]{64}$")
        with contextlib.redirect_stdout(io.StringIO()) as output:
            report(runs)
        self.assertEqual(output.getvalue(), (ROOT / "final.md").read_text())

    def test_export_filters_private_data(self):
        row = next(iter(read_rows(MODELS[0]).values()))
        row.update(artifacts="private", diagnostics={"tool_results": ["private"]}, error="private")
        row["versions"]["path"] = "private"
        row["trace"] = [
            {"content": "private", "tools": ["private"], "usage": {"completion_tokens": 10, "raw": "private"}},
            {"finish": "length", "usage": None},
        ]
        public = score(row)
        self.assertNotIn("private", json.dumps(public))
        self.assertEqual(public["trace"][0]["usage"], {"completion_tokens": 10})
        self.assertEqual(public["trace"][1], {"finish": "length", "usage": {}})

    def test_export_roundtrip_and_guards(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "scores"
            export(MODELS[0], dest)
            self.assertEqual(load_runs([dest]), load_runs([MODELS[0]]))
            with self.assertRaises(FileExistsError):
                export(MODELS[0], dest)
            with self.assertRaisesRegex(ValueError, "read-only"):
                run(Namespace(out=dest))
            file = dest / "scores.jsonl"
            line = file.read_text().splitlines()[0] + "\n"
            file.write_text(line * 2)
            with self.assertRaisesRegex(ValueError, "duplicate"):
                read_rows(dest)
            file.write_text(line)
            with self.assertRaisesRegex(ValueError, "complete matrix"):
                export(dest, Path(tmp) / "incomplete")

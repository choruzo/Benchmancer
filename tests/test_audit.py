"""M04 and M05: deterministic retrospective audit, public sidecars and export privacy."""

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from benchmancer import audit, scoring
from benchmancer.cases import canonical
from benchmancer.dashboard import dataset, render
from benchmancer.export import score
from benchmancer.repairs import WORKFLOWS
from tests.test_results import MODELS, ROOT

PRIVATE = "SECRET-TRACE-CONTENT"


class PublishedAudit(unittest.TestCase):
    def test_derived_report_is_reproducible(self):
        self.assertEqual(audit.report(MODELS), (ROOT / "audit.md").read_text())

    def test_affected_cases_and_denominators(self):
        q, n = (audit.dims_for(path) for path in MODELS)
        for name in ("plan-table", "plan-slices", "plan-paths"):
            dims = q["high/" + name]
            self.assertEqual((dims["strict"], dims["semantic"], dims["format"], dims["source"]),
                             ("fail", "pass", "fail", "audit"))
        for key in ("low/support-split", "high/plan-paths"):
            self.assertEqual((n[key]["semantic"], n[key]["reasons"]), ("unknown", ["invalid_tool_name"]))
        late = [k for k, d in q.items() if d["patch"] == "pass" and d["budget"] == "exceeded"]
        self.assertEqual(sorted(late), ["high/close-context", "high/collection-bounds", "high/pager-ownership",
                                        "low/close-context", "low/collection-bounds", "low/command-suggestions",
                                        "low/pager-ownership"])
        for dims, efforts in ((q, (35, 35)), (n, (35, 35))):
            for effort, coding in zip(("low", "high"), efforts):
                values = [d for k, d in dims.items() if k.startswith(effort)]
                self.assertEqual(scoring.tally(values, "patch")["applicable"], coding)
                semantic = scoring.tally(values, "semantic")
                self.assertEqual(semantic["n"], 50)
                self.assertEqual(semantic["pass"] + semantic["fail"] + semantic["unknown"], 50)
        self.assertEqual(scoring.tally([d for k, d in n.items() if k.startswith("high")], "semantic")["unknown"], 2)

    def test_sidecar_is_public_and_bound_to_scores(self):
        for path in MODELS:
            data = json.loads((path / audit.SIDECAR).read_text())
            allowed = {"evidence", "record_sha256", "normalization", *scoring.DIMENSIONS, "version", "reasons"}
            for record in data["attempts"].values():
                self.assertLessEqual(record.keys(), allowed)
                for field, finding in record.get("normalization", {}).get("fields", {}).items():
                    self.assertIn(finding, {"match", "order", "mismatch", "type", "missing", "unexpected"})
            for private in ("content", "Resumen", "tool_calls", "/home/"):
                self.assertNotIn(private, json.dumps(data))
            self.assertEqual({r["evidence"] for r in data["attempts"].values()}, {"retained"})
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / "run"
            shutil.copytree(MODELS[0], copy)
            lines = (copy / "scores.jsonl").read_text().splitlines()
            lines[0] = json.dumps(dict(json.loads(lines[0]), seconds=1.0))
            (copy / "scores.jsonl").write_text("\n".join(lines) + "\n")
            with self.assertRaisesRegex(ValueError, "does not match"):
                audit.overlay(copy)
            # A field outside the fingerprint, such as patch_status, still invalidates the sidecar.
            shutil.copy(MODELS[0] / "scores.jsonl", copy / "scores.jsonl")
            audit.overlay(copy)
            lines = (copy / "scores.jsonl").read_text().splitlines()
            row = json.loads(lines[0])
            self.assertEqual(row["patch_status"], "pass")
            lines[0] = json.dumps(dict(row, patch_status="hidden_failed"))
            (copy / "scores.jsonl").write_text("\n".join(lines) + "\n")
            with self.assertRaisesRegex(ValueError, "does not match"):
                audit.overlay(copy)


class Classification(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.public = Path(tmp.name) / "public"
        self.private = Path(tmp.name) / "private"
        shutil.copytree(MODELS[0], self.public)
        (self.public / audit.SIDECAR).unlink()

    def write_private(self, name, effort, trace, info):
        row = next(json.loads(line) for line in (self.public / "scores.jsonl").read_text().splitlines()
                   if json.loads(line)["case"].endswith("/" + name) and json.loads(line)["settings"]["reasoning_effort"] == effort)
        attempt = self.private / effort / name / "attempt-x"
        attempt.mkdir(parents=True)
        (attempt / "evidence.json").write_text(canonical(info))
        record = dict(row, trace=trace, artifacts=f"{effort}/{name}/attempt-x", diagnostics={"secret": PRIVATE})
        (attempt.parent / "result.json").write_text(canonical(record))
        return record

    def test_replay_is_deterministic_and_never_publishes_raw_content(self):
        project = WORKFLOWS["plan-table"]
        sha = project.fix[:12]
        info = {"base": "a" * 40, "history": {sha: "title"}, "checks": {
            "public": {"counts": {"passed": 3}}, "red": {"counts": {"failed": 4, "passed": 3}, "log": ""},
            "green": {"counts": {"passed": 7}}, "compat": {"ok": True, "counts": {"passed": 3}}}}
        expected = {"revision": sha, "base": "a" * 12, "decision": "integrar", "fallos_previos": 4, "regresiones": 0}
        steps = ["base", "reproducir", "parche", "compatibilidad", "validar", "preparar"]
        trace = [{"role": "main", "finish": "tool_calls", "content": "", "tools": [
            {"id": str(i), "type": "function", "function": {"name": "ensayo",
             "arguments": json.dumps({"revision": sha, "etapa": s})}}]} for i, s in enumerate(steps)]
        trace.append({"role": "main", "finish": "stop", "tools": [],
                      "content": "```json\n" + json.dumps(expected) + "\n```\n" + PRIVATE})
        self.write_private("plan-table", "high", trace, info)
        first = audit.classify(self.public, self.private)
        self.assertEqual(first, audit.classify(self.public, self.private))
        self.assertNotIn(PRIVATE, json.dumps(first))
        dims = first["attempts"]["high/plan-table"]
        self.assertEqual((dims["strict"], dims["semantic"], dims["format"], dims["evidence"]),
                         ("fail", "pass", "fail", "retained"))
        self.assertRegex(dims["record_sha256"], "^[0-9a-f]{64}$")
        self.assertEqual(first["attempts"]["low/plan-table"]["evidence"], "public_only")
        # The published low attempt passed. The same trace cannot reproduce it, so it is rejected.
        self.write_private("plan-table", "low", trace, info)
        with self.assertRaisesRegex(ValueError, "did not reproduce"):
            audit.classify(self.public, self.private)

    def test_missing_evidence_is_unknown(self):
        data = audit.classify(self.public, None)
        self.assertEqual({r["evidence"] for r in data["attempts"].values()}, {"public_only"})
        self.assertEqual(data["attempts"]["high/plan-table"]["semantic"], "unknown")
        (self.public / audit.SIDECAR).write_text(json.dumps(data))
        dims = audit.dims_for(self.public)
        self.assertEqual(dims["high/plan-table"]["source"], "legacy")

    def test_mismatched_private_record_is_rejected(self):
        trace = [{"role": "main", "finish": "stop", "tools": [], "content": "{}"}]
        record = self.write_private("plan-table", "high", trace, {})
        record["status"] = "pass"
        (self.private / "high" / "plan-table" / "result.json").write_text(canonical(record))
        with self.assertRaisesRegex(ValueError, "differs"):
            audit.classify(self.public, self.private)


class ExportPrivacy(unittest.TestCase):
    def test_new_records_export_only_categorical_dimensions(self):
        row = json.loads((MODELS[0] / "scores.jsonl").read_text().splitlines()[0])
        dims = scoring.legacy(row)
        dims["normalization"] = {"version": 1, "outcome": "ok", "method": "fenced", "raw": PRIVATE,
                                 "fields": {"revision": "match", "secret": PRIVATE}}
        dims["review"] = {"semantic": "pass", "method": "human", "provisional": False, "evidence": PRIVATE,
                          "reviewer": PRIVATE}
        row.update(scoring=dims, diagnostics={"tool_results": [PRIVATE]}, artifacts=PRIVATE)
        public = score(row)
        self.assertNotIn(PRIVATE, json.dumps(public))
        self.assertEqual(public["scoring"]["normalization"]["fields"], {"revision": "match"})
        self.assertEqual(public, score(public))

    def test_dashboard_carries_dimensions_and_unknowns(self):
        configs = dataset(MODELS)
        nemo_high = configs[3]
        cases = {c["name"]: c for c in nemo_high["cases"]}
        self.assertEqual(cases["plan-paths"]["dims"]["semantic"], "unknown")
        self.assertEqual(nemo_high["serving"], {"quantization": "DMix-Q2_K", "mtp": "off", "revision": "d69318de"})
        page = render(MODELS)
        self.assertIn('"format_wrapped"', page)
        self.assertNotIn("record_sha256", page)
        self.assertNotIn("Resumen", page)

"""M10: configuration matrix manifests, matched comparisons and paired analysis, offline."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from benchmancer import configs
from benchmancer.configs import mcnemar, paired, plan, validate

ROOT = Path(__file__).resolve().parents[1]
B50 = json.loads((ROOT / "examples/m10-b50-matrix.json").read_text())
R9700 = json.loads((ROOT / "examples/m10-r9700-matrix.json").read_text())
HISTORICAL = [ROOT / "results/2026-12-21/qwen4", ROOT / "results/2026-12-21/nemochonk-nano"]


def manifest_with(**changes):
    manifest = copy.deepcopy(B50)
    for config_id, (path, value) in changes.items():
        config = next(c for c in manifest["configurations"] if c["id"] == config_id.replace("_", "-"))
        target = config["metadata"]
        *parents, leaf = path.split(".")
        for part in parents:
            target = target[part]
        target[leaf] = value
    return manifest


class Manifests(unittest.TestCase):
    def test_examples_are_valid(self):
        self.assertEqual(validate(B50), [])
        self.assertEqual(validate(R9700, allow_pending=True), [])
        self.assertTrue(configs.pending(R9700))
        self.assertTrue(all("pending" in p for p in validate(R9700)))

    def test_r9700_quantization_comparison_is_blocked_not_required(self):
        blocked = [c["id"] for c in R9700["configurations"] if c.get("status") == "blocked"]
        self.assertEqual(blocked, ["q4km-mtp3-low"])
        self.assertNotIn("q4km-mtp3-low", {b["config"] for b in plan(R9700)})
        unmarked = copy.deepcopy(R9700)
        next(c for c in unmarked["comparisons"] if c["id"] == "quantization").pop("status")
        self.assertTrue(any("blocked" in p for p in validate(unmarked, allow_pending=True)))

    def test_incompatible_groups_are_rejected(self):
        engine = manifest_with(kv_q8=("engine.revision", "other"))
        self.assertIn("kv-cache: engine.revision differs ('451b89bae' vs 'other') but only ['kv_cache'] may vary",
                      validate(engine))
        unknown = manifest_with(kv_q8=("hardware.driver", "unknown"))
        self.assertTrue(any("hardware.driver" in p for p in validate(unknown)))
        budget = manifest_with(kv_q8=("budget.mode", "wall_clock"))
        self.assertTrue(any("mixes wall-clock and controlled" in p for p in validate(budget)))
        two = copy.deepcopy(B50)
        two["comparisons"].append({"id": "both", "kind": "matched", "vary": ["reasoning"],
                                   "pairs": [["no-reasoning", "kv-q8"]]})
        self.assertTrue(any("change factors ['kv_cache', 'reasoning'], declared ['reasoning']" in p
                            for p in validate(two)))
        native = copy.deepcopy(two)
        native["comparisons"][-1]["kind"] = "native"
        self.assertEqual(validate(native), [])

    def test_factor_may_change_only_its_own_metadata(self):
        weights = manifest_with(kv_q8=("model.weights_sha256", "0" * 64))
        self.assertTrue(any("model.weights_sha256 differs" in p for p in validate(weights)))
        quant = copy.deepcopy(R9700)
        allowed = configs.check_pair(quant, {"id": "q", "kind": "matched", "vary": ["quantization"]},
                                     "iq3-mtp3-low", "q4km-mtp3-low")
        self.assertFalse(any("weights_sha256" in p for p in allowed))

    def test_plan_is_counterbalanced_and_seeded(self):
        blocks = plan(B50)
        self.assertEqual(len(blocks), 6)
        first = [b["config"] for b in blocks if b["repeat"] == 0]
        second = [b["config"] for b in blocks if b["repeat"] == 1]
        self.assertEqual(second, first[::-1])
        shuffled = dict(copy.deepcopy(B50), design=dict(B50["design"], order="shuffled", repeats=4))
        self.assertEqual(plan(shuffled), plan(copy.deepcopy(shuffled)))
        self.assertNotEqual(configs.plan_sha256(B50), configs.plan_sha256(shuffled))


class ReviewRegressions(unittest.TestCase):
    """Findings of the independent review of M10."""

    def test_launch_command_must_match_outside_the_factor_flags(self):
        sneaky = copy.deepcopy(B50)
        command = next(c for c in sneaky["configurations"] if c["id"] == "no-reasoning")["metadata"]["engine"]["command"]
        command[command.index("-c") + 1] = "8192"
        self.assertTrue(any("engine.command differs" in p for p in validate(sneaky)))
        actual = manifest_with(no_reasoning=("context.actual", 1024))
        self.assertTrue(any("context.actual is not known" in p or "context.actual differs" in p
                            for p in validate(actual)))

    def test_factor_levels_are_complete_and_agree_with_metadata(self):
        missing = copy.deepcopy(B50)
        del next(c for c in missing["configurations"] if c["id"] == "no-reasoning")["factors"]["reasoning"]
        self.assertTrue(any("no level for factors ['reasoning']" in p for p in validate(missing)))
        liar = copy.deepcopy(B50)
        next(c for c in liar["configurations"] if c["id"] == "no-reasoning")["metadata"]["decoding"]["reasoning"] = "on"
        self.assertTrue(any("factor reasoning disagrees" in p for p in validate(liar)))

    def test_empty_pairs_and_no_runnable_configuration(self):
        empty = dict(copy.deepcopy(B50), comparisons=[{"id": "x", "kind": "matched", "vary": ["reasoning"], "pairs": []}])
        self.assertTrue(any("needs at least one pair" in p for p in validate(empty)))
        blocked = copy.deepcopy(B50)
        for config in blocked["configurations"]:
            config["status"] = "blocked"
        for comparison in blocked["comparisons"]:
            comparison["status"] = "blocked"
        self.assertIn("no runnable configuration", validate(blocked))

    def test_suite_digest_is_required_and_checked(self):
        absent = copy.deepcopy(B50)
        del absent["configurations"][0]["metadata"]["suite"]["digest"]
        self.assertTrue(any("missing metadata suite.digest" in p for p in validate(absent)))
        wrong = manifest_with(base=("suite.digest", "0" * 64))
        self.assertTrue(any("does not match the installed contracts suite" in p for p in validate(wrong)))

    def test_r9700_becomes_analysable_once_runnable_values_are_filled(self):
        filled = copy.deepcopy(R9700)

        def fill(node):
            for key, value in node.items():
                if isinstance(value, dict):
                    fill(value)
                elif isinstance(value, str) and value.startswith("pending:"):
                    node[key] = "measured"
        for config in filled["configurations"]:
            if config.get("status") != "blocked":
                fill(config["metadata"])
        self.assertEqual(validate(filled), [])
        self.assertEqual(len(configs.pending(R9700)), 18)

    def test_matrix_effort_comparisons_pair_by_case(self):
        rows = {("iq3-mtp3-low", 0): "low", ("iq3-mtp3-high", 0): "high"}
        outcomes = {}
        for (config, repeat), effort in rows.items():
            row = {"case": "opencode/x", "settings": {"reasoning_effort": effort}, "passed": effort == "high"}
            key, passed = configs.outcome("matrix", row)
            outcomes[config, repeat, key] = passed
        result = paired(outcomes, "iq3-mtp3-low", "iq3-mtp3-high", 1)
        self.assertEqual((result["pairs"], result["only_b"]), (1, 1))

    def test_index_blocks_must_be_planned_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "a.jsonl").write_text("")
            index = {"suite": "contracts", "plan_sha256": configs.plan_sha256(B50),
                     "blocks": [{"config": "base", "repeat": 0, "path": "a.jsonl"}] * 2}
            with self.assertRaisesRegex(ValueError, "duplicate or unplanned"):
                configs.load_blocks(index, root, B50)
            index["blocks"] = [{"config": "base", "repeat": 7, "path": "a.jsonl"}]
            with self.assertRaisesRegex(ValueError, "duplicate or unplanned"):
                configs.load_blocks(index, root, B50)
            index["blocks"], index["suite"] = [{"config": "base", "repeat": 0, "path": "a.jsonl"}], "recovery"
            with self.assertRaisesRegex(ValueError, "suite"):
                configs.load_blocks(index, root, B50)

    def test_historical_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            for label, quant, draft in (("abc1234 Q4_K_M mtp off", "Q4_K_M", "off"),
                                        ("deadbee IQ2_S MTP 3", "IQ2_S", "mtp"), ("Quick test", "unknown", "unknown")):
                run = Path(tmp) / quant
                run.mkdir(exist_ok=True)
                (run / "protocol.json").write_text(json.dumps({"model": "m", "label": label, "version": 1,
                                                               "settings": [{"max_tokens": 1}], "timeout": 1,
                                                               "max_requests": 1}))
                (run / "scores.jsonl").write_text(json.dumps({"passed": True}) + "\n\n")
                record = configs.historical(run)
                meta = record["metadata"]
                self.assertEqual((meta["model"]["quantization"], meta["decoding"]["draft"]), (quant, draft), label)
                self.assertEqual(record["attempts"], 1)


class Statistics(unittest.TestCase):
    def test_mcnemar_exact(self):
        self.assertEqual(mcnemar(0, 0), 1.0)
        self.assertAlmostEqual(mcnemar(0, 6), 2 / 64)
        self.assertAlmostEqual(mcnemar(5, 5), 1.0)
        self.assertAlmostEqual(mcnemar(1, 9), 2 * 11 / 1024)

    def test_paired_counts_missing_and_interval(self):
        outcomes = {}
        for n in range(20):
            for repeat in range(2):
                outcomes["a", repeat, ("f%d" % n,)] = n < 10
                outcomes["b", repeat, ("f%d" % n,)] = n < 16
        outcomes["b", 1, ("f0",)] = None
        r = paired(outcomes, "a", "b", 2, seed=1)
        self.assertEqual((r["pairs"], r["missing"], r["only_b"], r["only_a"]), (39, 1, 12, 0))
        self.assertGreater(r["difference"], 0)
        low, high = r["ci95"]
        self.assertTrue(0 < low < r["difference"] < high)
        self.assertEqual(r, paired(outcomes, "a", "b", 2, seed=1))
        self.assertEqual((r["cases"], r["case_only_b"]), (20, 6))
        self.assertAlmostEqual(r["mcnemar_p"], 2 / 64)  # six discordant cases, not twelve pairs


class Analysis(unittest.TestCase):
    def test_end_to_end_with_contracts_rows(self):
        digest = configs.suite_digest("contracts")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            blocks = []
            for block in plan(B50):
                rows = []
                for n in range(6):
                    good = n < (5 if block["config"] == "base" else 3)
                    rows.append({"fixture": f"c{n}", "mode": "prompt", "forced": True, "suite_sha256": digest,
                                 "outcome": "pass" if good else "semantic_failure"})
                path = f"{block['config']}-r{block['repeat']}.jsonl"
                (root / path).write_text("".join(json.dumps(r) + "\n" for r in rows))
                blocks.append(dict(block, path=path, incidents=[{"type": "thermal_pause", "seconds": 4}]
                                   if block["config"] == "kv-q8" else []))
            index = {"suite": "contracts", "plan_sha256": configs.plan_sha256(B50), "blocks": blocks}
            text = configs.analyze(B50, index, root)
            self.assertIn("## Presupuesto controlado", text)
            self.assertIn("| reasoning | matched | base → no-reasoning | 12 | 6 | 4 | 0 | 2 | 83% | 50% | -33% ", text)
            self.assertIn("| 2/0 | 0.500 | 0 |", text)
            self.assertIn("| kv-q8 | 2 | 8 |", text)
            self.assertNotIn("Reloj fijo", text)
            with self.assertRaisesRegex(ValueError, "different manifest"):
                configs.analyze(B50, dict(index, plan_sha256="x"), root)
            (root / blocks[0]["path"]).write_text(json.dumps({"fixture": "c0", "mode": "prompt", "outcome": "pass",
                                                               "suite_sha256": "other"}) + "\n")
            with self.assertRaisesRegex(ValueError, "suite digest"):
                configs.analyze(B50, index, root)


def suite_manifest(name):
    manifest = copy.deepcopy(B50)
    for config in manifest["configurations"]:
        config["metadata"]["suite"] = {"name": name, "version": 1, "digest": configs.suite_digest(name)}
    return manifest


class CodexRegressions(unittest.TestCase):
    """Findings of the Codex review on #23: every advertised suite can be validated and analysed."""

    def test_recovery_and_longctx_manifests_validate(self):
        for name in ("recovery", "longctx", "contracts"):
            self.assertEqual(validate(suite_manifest(name)), [], name)

    def run_suite(self, name, rows_for):
        manifest = suite_manifest(name)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            blocks = []
            for block in plan(manifest):
                path = f"{block['config']}-r{block['repeat']}.jsonl"
                rows = rows_for(block["config"])
                (root / path).write_text("".join(json.dumps(r) + "\n" for r in rows))
                blocks.append(dict(block, path=path, incidents=[]))
            index = {"suite": name, "plan_sha256": configs.plan_sha256(manifest), "blocks": blocks}
            return configs.analyze(manifest, index, root)

    def test_longctx_rows_as_emitted_are_analysable(self):
        from benchmancer import longctx
        from benchmancer.suites import Backend

        def rows_for(config):
            rows = []
            for fixture in longctx.FIXTURES[:3]:
                variant = longctx.make(fixture, "es", 30, None if not fixture.sweep else 0.5)
                good = config != "no-reasoning" or fixture.id != "l01-codigo"

                def transport(path, payload, v=variant, ok=good):
                    if path == "/tokenize":
                        return {"count": 500}
                    answer = v.expected if ok else dict(v.expected, codigo="X")
                    return {"choices": [{"message": {"content": json.dumps(answer)}, "finish_reason": "stop"}]}
                row = longctx.attempt(variant, Backend(None, "m", {}, transport=transport), target=4096,
                                      max_context=8192, context_source="props", reserve=512)
                rows.append(longctx.public(row))
            return rows
        text = self.run_suite("longctx", rows_for)
        self.assertIn("| reasoning | matched | base → no-reasoning | 6 | 4 | 2 | 0 | 0 |", text)

    def test_recovery_rows_as_emitted_are_analysable(self):
        from benchmancer import recovery
        from benchmancer.suites import Backend
        from tests.test_recovery import competent, model

        def rows_for(config):
            rows = []
            for scenario in recovery.SCENARIOS[:2]:
                backend = Backend(None, "m", {"temperature": 0})
                backend.chat = model(competent(scenario))
                rows.append(recovery.public(recovery.attempt(scenario, "strict", backend)))
            return rows
        text = self.run_suite("recovery", rows_for)
        self.assertIn("| reasoning | matched | base → no-reasoning | 4 | 4 | 0 | 0 | 0 |", text)


class Published(unittest.TestCase):
    def test_b50_analysis_is_reproducible(self):
        run = ROOT / "results/m10-b50/2026-12-21"
        manifest = json.loads((run / "manifest.json").read_text())
        index = json.loads((run / "index.json").read_text())
        self.assertEqual(manifest, B50)
        self.assertEqual(configs.analyze(manifest, index, run), (run / "analysis.md").read_text())
        rows = [json.loads(line) for path in run.glob("attempts-*.jsonl") for line in path.read_text().splitlines()]
        self.assertEqual(len(rows), 264)
        self.assertFalse(any("raw" in row for row in rows))


class Historical(unittest.TestCase):
    def test_published_runs_stay_readable_and_unmatched(self):
        records = [configs.historical(path) for path in HISTORICAL]
        self.assertEqual([(r["passed"], r["attempts"]) for r in records], [(83, 100), (71, 100)])
        self.assertTrue(all(r["provenance"] == "historical" and r["matched"] is False for r in records))
        self.assertIn("hardware.driver", records[0]["unknown"])
        self.assertIn("no emparejadas", configs.historical_report(HISTORICAL))

    def test_historical_runs_cannot_form_a_matched_comparison(self):
        records = [dict(configs.historical(path), factors={"mtp": level})
                   for path, level in zip(HISTORICAL, ("mtp3", "off"))]
        manifest = {"version": 1, "name": "h", "factors": {"mtp": ["mtp3", "off"]}, "configurations": records,
                    "comparisons": [{"id": "h", "kind": "matched", "vary": ["mtp"], "pairs": [[r["id"] for r in records]]}],
                    "design": {"repeats": 1, "order": "abba", "seed": 1}}
        problems = validate(manifest)
        self.assertTrue(any("historical runs cannot enter a matched comparison" in p for p in problems))
        self.assertTrue(any("not known" in p or "differs" in p for p in problems))


if __name__ == "__main__":
    unittest.main()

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
        self.assertTrue(any("mix wall-clock and controlled" in p for p in validate(budget)))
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
        self.assertLess(r["mcnemar_p"], 0.001)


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
            self.assertIn("| kv-q8 | 2 | 8 |", text)
            self.assertNotIn("Reloj fijo", text)
            with self.assertRaisesRegex(ValueError, "different manifest"):
                configs.analyze(B50, dict(index, plan_sha256="x"), root)
            (root / blocks[0]["path"]).write_text(json.dumps({"fixture": "c0", "mode": "prompt", "outcome": "pass",
                                                               "suite_sha256": "other"}) + "\n")
            with self.assertRaisesRegex(ValueError, "suite digest"):
                configs.analyze(B50, index, root)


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

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmancer.dashboard import (
    comparisons,
    correlation,
    dataset,
    measurements,
    render,
    summary,
)
from benchmancer.telemetry import collect, query, summarize
from tests.test_results import MODELS


class TelemetryTests(unittest.TestCase):
    def test_window_excludes_neighbours_and_missing_power(self):
        samples = {
            "power_w": [(0, 999), (10, 100), (20, 200), (30, 999)],
            "hotspot_c": [(10, 70), (20, 90)],
        }
        stats = summarize(samples, 10, 20, 10)
        self.assertEqual(
            stats, {"power_w": 150, "samples": 2, "energy_wh": 0.83333, "hotspot_c": 90}
        )
        self.assertEqual(summarize(samples, 10, 5, 10), {})
        self.assertEqual(summarize({"power_w": [(0, 100), (20, 200)]}, 0, 25, 10), {})
        self.assertEqual(summarize({"power_w": [(0, 100), (10, 200)]}, 0, 30, 10), {})

    @patch("benchmancer.telemetry.urllib.request.urlopen")
    def test_ambiguous_device(self, request):
        request.return_value.__enter__.return_value.read.return_value = json.dumps(
            {"status": "success", "data": {"result": [{}, {}]}}
        )
        with self.assertRaisesRegex(ValueError, "exactly one"):
            query("http://localhost", "gpu", 1, 120)

    @patch("benchmancer.telemetry.query", return_value=[(110, 50), (120, 70)])
    def test_private_metadata_and_timestamp(self, query_mock):
        rows = {
            "low/task": {
                "model": "m",
                "label": "l",
                "fixture_sha256": "hash",
                "status": "pass",
                "passed": True,
                "seconds": 30,
                "started_at": 100,
            }
        }
        config = {"interval_s": 10, "metrics": {"power_w": "private_selector"}}
        data = collect(rows, config, "private_url")
        query_mock.assert_called_once_with("private_url", "private_selector", 100, 130)
        self.assertEqual(data["attempts"]["low/task"]["energy_wh"], 0.5)
        self.assertNotIn("private", json.dumps(data))
        self.assertNotIn("started_at", json.dumps(data))
        del rows["low/task"]["started_at"]
        with self.assertRaises(ValueError):
            collect(rows, config, "private_url")
        self.assertEqual(
            collect(rows, config, "private_url", {"low/task": 100})["timing"],
            "reconstructed",
        )

    def test_mismatched_sidecar(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "telemetry.json").write_text('{"run_sha256":"wrong"}')
            with self.assertRaisesRegex(ValueError, "does not match"):
                measurements(Path(tmp))


class DashboardTests(unittest.TestCase):
    def test_correlations_and_missing_data(self):
        rows = [
            {
                "passed": x < 2,
                "seconds": x,
                "tokens": x,
                "partial": False,
                "name": str(x),
                "status": "pass",
            }
            for x in range(3)
        ]
        self.assertAlmostEqual(correlation(rows, "seconds"), -0.8660254)
        self.assertIsNone(correlation(rows * 0, "seconds"))
        self.assertIsNone(correlation(rows[:1] * 4, "seconds"))
        self.assertIsNone(summary(rows[2:], set())["seconds_per_win"])
        self.assertIsNone(summary(rows, set())["wh_per_win"])

    def test_historical_coverage_and_filters(self):
        views = comparisons(dataset(MODELS))
        all_rows = views["all/all/all"]
        self.assertEqual([r["coverage"] for r in all_rows], [28, 31, 40, 42])
        self.assertEqual([r["paired"] for r in all_rows], [18] * 4)
        self.assertEqual(
            [round(r["wh_per_win"], 2) for r in all_rows], [8.10, 6.29, 9.99, 18.73]
        )
        self.assertEqual(views["1/high/all"][0]["paired"], 42)
        self.assertEqual(len(views["all/low/simple"]), 2)
        self.assertEqual(views["0/high/planning"][0]["wins"], 2)

    def test_standalone_html(self):
        configs = dataset(MODELS[:1])
        configs[0]["label"] = "</script><script>unsafe()"
        with patch("benchmancer.dashboard.dataset", return_value=configs):
            page = render(MODELS[:1])
        self.assertNotIn("__DATA__", page)
        self.assertNotIn("</script><script>unsafe()", page)
        self.assertNotIn("fixture_sha256", page)

"""Resource integration at the sample boundaries."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from benchmancer import longprobe as probe


class Sampling(unittest.TestCase):
    def test_energy_trapezoid_coverage_and_sensor_loss(self):
        points = [dict(ns=i*100000000, gpu_power_uw=(100+i*10)*10**6, mem_info_vram_used=i)
                  for i in range(6)]
        queue = [dict(ns=200000000, in_flight=8, waiting=4)]
        args = (queue, 50000000, 450000000, 0.1)
        result = probe.resources(points, *args)
        self.assertAlmostEqual(result["energy_j"], 50)
        self.assertEqual((result["active_peak"], result["queued_peak"]), (4, 4))
        self.assertEqual(result["vram_peak_bytes"], 4)
        self.assertEqual(probe.resources(points[:2]+points[3:], *args)["energy_status"], "gap")
        points[2].pop("gpu_power_uw")
        missing = probe.resources(points, *args)
        self.assertIsNone(missing["energy_j"])
        self.assertEqual(missing["energy_status"], "no_sensor")
        self.assertEqual(probe.resources(points[1:], *args)["energy_status"], "insufficient_samples")

    def test_partial_activity_and_missing_processes(self):
        for extra in ({}, {"in_flight": None}, {"in_flight": True}, {"in_flight": "7"},
                      {"in_flight": -1}, {"in_flight": 1}):
            with self.subTest(extra=extra):
                result = probe.resources([], [dict(ns=1, waiting=2, **extra)], 0, 3, 0.1)
                self.assertEqual(result["queued_peak"], 2)
                self.assertIsNone(result["active_peak"])
                self.assertIsNone(result["rss_peak_bytes"])
        client = Mock()
        client.json.return_value = {"activity": {"queue": {"waiting": 3}}}
        sampler = probe.Probe(None, None, 0.1, client)
        sampler._activity()
        self.assertEqual(sampler.activity[0]["waiting"], 3)
        self.assertIsNone(sampler.activity[0]["in_flight"])

    def test_device_selection_requires_a_unique_power_meter(self):
        with patch.object(probe, "_read", return_value="0x1002"), patch.object(Path, "glob") as meters:
            for count in (0, 1, 2):
                meters.return_value = [Path(f"hwmon{i}/power1_average") for i in range(count)]
                sample = probe.Probe("0000:03:00.0", None, 0.1, None)
                self.assertEqual(sample.power is not None, count == 1)
        with patch.object(probe, "_read", return_value="0x8086"), self.assertRaises(ValueError):
            probe.Probe("0000:03:00.0", None, 0.1, None)

    def test_edge_gap_and_duplicate_samples(self):
        def result(times):
            samples = [{"ns": t * 1_000_000, "gpu_power_uw": 1_000_000} for t in times]
            return probe.resources(samples, [], 0, 300_000_000, 0.1)
        self.assertEqual(result([-5, 120, 210, 305])["energy_status"], "edge_gap")
        self.assertEqual(result([-5, 65, 65, 200, 305])["energy_status"], "gap")
        self.assertEqual(result([0, 100, 200, 300])["energy_status"], "insufficient_samples")
        self.assertAlmostEqual(result([-5, 65, 200, 305])["energy_j"], 0.3)

    @patch.object(probe, "linux_sample", return_value={"ns": 0})
    def test_shutdown_and_exclusive_output(self, _sample):
        sampler = probe.Probe(None, None, 0.1, Mock())
        with patch.object(sampler, "_activity"):
            sampler.start()
            sampler.stop()
        self.assertTrue(sampler.samples)
        self.assertFalse(any(t.is_alive() for t in sampler.threads))
        with tempfile.TemporaryDirectory() as output:
            sampler.save(Path(output))
            with self.assertRaises(FileExistsError):
                sampler.save(Path(output))


if __name__ == "__main__":
    unittest.main()

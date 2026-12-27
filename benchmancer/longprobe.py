"""Optional Linux/AMDGPU sampling on the inference host, without elevated access."""
from __future__ import annotations

import http.client
import itertools
import json
import re
import threading
import time
from pathlib import Path


def _read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def _integer(path):
    try:
        return int(_read(path))
    except (ValueError, TypeError):
        return None


def _mem(path):
    return {k: int(v) * 1024 for k, v in re.findall(r"^(\w+):\s+(\d+) kB", _read(path) or "", re.M)}


def _count(value):
    return type(value) is int and value >= 0


def processes(pid):
    """Include engine descendants even if the server created them on another thread."""
    found = set()
    todo = [pid] if pid else []
    while todo:
        current = todo.pop()
        if current not in found:
            found.add(current)
            for path in Path(f"/proc/{current}/task").glob("*/children"):
                todo.extend(map(int, (_read(path) or "").split()))
    return sorted(found)


def linux_sample(device, power, pids):
    mem = _mem(Path("/proc/meminfo"))
    rss = [_mem(Path(f"/proc/{pid}/status")) for pid in pids]
    row = {k: mem.get(k) for k in ("MemAvailable", "SwapFree")}
    for key in ("VmRSS", "VmLck", "VmSwap"):
        row[key] = sum(m[key] for m in rss) if rss and all(key in m for m in rss) else None
    if device:
        for field in ("mem_info_vram_used", "mem_info_gtt_used", "gpu_busy_percent"):
            row[field] = _integer(device / field)
        if power:
            row["gpu_power_uw"] = _integer(power)
    row["ns"] = time.monotonic_ns()
    return row


class Probe:
    def __init__(self, bdf, server_pid, interval, client):
        if not 0.02 <= interval <= 5:
            raise ValueError("sampling interval outside 0.02..5 s")
        self.device = None
        self.power = None
        if bdf:
            if not re.fullmatch(r"[a-f0-9]{4}:[a-f0-9]{2}:[a-f0-9]{2}\.[0-7]", bdf):
                raise ValueError("use a PCI domain:bus:device.function")
            self.device = Path("/sys/bus/pci/devices") / bdf
            if _read(self.device / "vendor") != "0x1002":
                raise ValueError("requested AMD GPU not found")
            meters = list(self.device.glob("hwmon/hwmon*/power1_average"))
            self.power = meters[0] if len(meters) == 1 else None
        self.pids = processes(server_pid)
        self.server_pid = server_pid
        self.interval = interval
        self.client = client
        self.samples, self.activity = [], []
        self.end = threading.Event()
        self.threads = []

    def info(self):
        result = dict(interval_s=self.interval, processes=len(self.pids), pcie_bytes=None,
                      pcie_reason="No validated link-byte counter. Expert uploads and DMA are separate.")
        if self.device:
            result.update(bdf=self.device.name, power="power1_average" if self.power else None,
                          **{k: _read(self.device / k) for k in
                             ("device", "current_link_speed", "current_link_width", "mem_info_vram_total")})
            if self.power:
                result["power_cap_uw"] = _integer(self.power.parent / "power1_cap")
        return result

    def _run(self, callback, interval):
        due = time.monotonic()
        while not self.end.is_set():
            callback()
            due += interval
            delay = due - time.monotonic()
            if delay < 0:
                due = time.monotonic()
            self.end.wait(max(delay, 0))

    def _sample(self):
        if len(self.samples) % 50 == 0:
            self.pids = processes(self.server_pid)
        self.samples.append(linux_sample(self.device, self.power, self.pids))

    def _activity(self):
        flight = waiting = None
        try:
            a = self.client.json("/v1/status", timeout=1)["activity"]
            if isinstance(a, dict):
                flight = a.get("in_flight")
                if isinstance(a.get("queue"), dict):
                    waiting = a["queue"].get("waiting")
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException):
            pass
        self.activity.append(dict(in_flight=flight if _count(flight) else None,
                                  waiting=waiting if _count(waiting) else None, ns=time.monotonic_ns()))

    def start(self):
        for callback, period in ((self._sample, self.interval), (self._activity, max(self.interval, 0.25))):
            thread = threading.Thread(target=self._run, args=(callback, period), daemon=True)
            self.threads.append(thread)
            thread.start()

    def stop(self):
        self.end.set()
        for thread in self.threads:
            thread.join()
        self._sample()

    def save(self, output):
        for name, rows in (("resource-samples", self.samples), ("activity", self.activity)):
            with (output / (name + ".jsonl")).open("x", encoding="utf-8") as f:
                for row in rows:
                    print(json.dumps(row, separators=(",", ":")), file=f)


def _maximum(rows, key):
    return max((r[key] for r in rows if r.get(key) is not None), default=None)


def resources(samples, activity, start, end, interval):
    """Integrate only bracketed windows. Interpolate boundary power, never fill gaps."""
    observed = [r for r in samples if start <= r["ns"] <= end]
    queues = [r for r in activity if start <= r["ns"] <= end and _count(r.get("waiting"))]
    active = [r["in_flight"] - r["waiting"] for r in queues
              if _count(r.get("in_flight")) and r["in_flight"] >= r["waiting"]]
    result = dict(samples=len(observed), activity_samples=len(queues), energy_j=None,
                  vram_peak_bytes=_maximum(observed, "mem_info_vram_used"),
                  gtt_peak_bytes=_maximum(observed, "mem_info_gtt_used"),
                  rss_peak_bytes=_maximum(observed, "VmRSS"), queued_peak=_maximum(queues, "waiting"),
                  available_min_bytes=min((r["MemAvailable"] for r in observed if r.get("MemAvailable") is not None),
                                          default=None),
                  active_peak=max(active, default=None))
    left = next((r for r in reversed(samples) if r["ns"] < start), None)
    right = next((r for r in samples if r["ns"] > end), None)
    if left is None or right is None or len(observed) < 2:
        return dict(result, energy_status="insufficient_samples")
    rows = [left, *observed, right]
    if any(r.get("gpu_power_uw") is None for r in rows):
        return dict(result, energy_status="no_sensor")
    if observed[0]["ns"] - start > interval * 1e9 or end - observed[-1]["ns"] > interval * 1e9:
        return dict(result, energy_status="edge_gap")
    joules = 0.0
    for a, b in itertools.pairwise(rows):
        dt = b["ns"] - a["ns"]
        if not 0 < dt <= 1.5 * interval * 1e9:
            return dict(result, energy_status="gap")
        lo, hi = max(start, a["ns"]), min(end, b["ns"])
        fraction = ((lo - a["ns"]) + (hi - a["ns"])) / (2 * dt)
        watts = (a["gpu_power_uw"] + fraction * (b["gpu_power_uw"] - a["gpu_power_uw"])) / 1e6
        joules += watts * (hi - lo) / 1e9
    return dict(result, energy_j=joules, energy_status="ok")

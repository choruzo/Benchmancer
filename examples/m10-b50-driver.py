"""Execute the M10 B50 plan: one llama.cpp server configuration per block on the Intel Arc Pro B50.

Host-specific example used for the published functional validation. It never touches the R9700: Vulkan sees
only the Intel ICD, the server listens on its own loopback port and runs as a transient user unit with low
priority. Run it from the repository root on the PC that holds the SSH key and an SSH tunnel to port 18190.

    python3 examples/m10-b50-driver.py examples/m10-b50-matrix.json build-quality/m10-b50
"""

import json
import shlex
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # run from a checkout without installing
from benchmancer import configs  # noqa: E402

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "IdentitiesOnly=yes", "-o", "StrictHostKeyChecking=yes",
       "-o", "ConnectTimeout=8", "-i", str(Path.home() / ".ssh/tintero_r9700"), "javi@192.168.1.121"]
UNIT = "benchmancer-b50"
BIN = "$HOME/Documentos/llama.cpp/build-vulkan/bin"
LIBS = "/mnt/ai/tintero/tintero-intel/0e08db23/llama-vk-2200g/bin"
MODELS = "/mnt/ai/tintero/models/tintero-b50"
TEMPS = "cat /sys/bus/pci/devices/0000:07:00.0/hwmon/hwmon*/temp*_input"
URL = "http://127.0.0.1:18190"


def remote(command):
    return subprocess.run(SSH + [command], capture_output=True, text=True, timeout=120)


def start(config):
    args = list(config["metadata"]["engine"]["command"])
    args[0] = f"{BIN}/llama-server"
    args[args.index("-m") + 1] = f"{MODELS}/{args[args.index('-m') + 1]}"
    args += ["--host", "127.0.0.1", "--port", "18190", "--alias", "gemma-4-e4b-b50", "--no-webui"]
    command = " ".join(shlex.quote(a) if not a.startswith("$HOME") else a for a in args)
    remote(f"systemctl --user stop {UNIT} 2>/dev/null; sleep 2; systemd-run --user --unit={UNIT} --collect "
           "-p Nice=10 -p CPUQuota=400% -p MemoryMax=10G -p IOSchedulingClass=idle "
           "--setenv=VK_DRIVER_FILES=/usr/share/vulkan/icd.d/intel_icd.json "
           f"--setenv=LD_LIBRARY_PATH={LIBS}:{BIN} {command}")
    for _ in range(90):
        try:
            with urllib.request.urlopen(URL + "/health", timeout=5) as reply:
                if json.load(reply).get("status") == "ok":
                    return
        except (OSError, ValueError):
            pass
        time.sleep(2)
    raise RuntimeError("server did not become healthy")


def temperature():
    values = [int(v) / 1000 for v in remote(TEMPS).stdout.split() if v.isdigit()]
    return max(values) if values else None


def main(manifest_path, out_dir):
    manifest = json.loads(Path(manifest_path).read_text())
    problems = configs.validate(manifest)
    if problems:
        raise SystemExit("\n".join(problems))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    index_path = out / "index.json"
    index = json.loads(index_path.read_text()) if index_path.exists() else {
        "suite": "contracts", "manifest": manifest["name"], "plan_sha256": configs.plan_sha256(manifest), "blocks": []}
    if index["plan_sha256"] != configs.plan_sha256(manifest):
        raise SystemExit("index from another plan")
    done = {(b["config"], b["repeat"]) for b in index["blocks"]}
    index.setdefault("failed", [])
    by_id = configs.config_map(manifest)
    for block in configs.plan(manifest):
        if (block["config"], block["repeat"]) in done:
            continue
        config = by_id[block["config"]]
        subset = config["metadata"]["suite"]["subset"]
        attempt = sum(f["config"] == block["config"] and f["repeat"] == block["repeat"] for f in index["failed"])
        path = f"{block['config']}-r{block['repeat']}" + (f"-a{attempt}" if attempt else "") + ".jsonl"
        started = time.time()
        incidents = []
        try:
            start(config)
        except RuntimeError as exc:
            # The block never ran: recorded as an infrastructure failure and retried on the next invocation.
            index["failed"].append(dict(block, path=None, incidents=[{"type": "infrastructure", "detail": str(exc)}]))
            index_path.write_text(json.dumps(index, indent=2) + "\n")
            raise SystemExit(f"server failed to start for {block}")
        before = temperature()
        run = subprocess.run(
            ["nice", sys.executable, "-m", "benchmancer.contracts", "run", "--url", URL, "--model", "gemma-4-e4b-b50",
             "--label", block["config"], "--max-tokens", str(config["metadata"]["decoding"]["max_tokens"]),
             "--modes", *subset["modes"], "--capabilities", *subset["capabilities"], "--out", str(out / path)],
            capture_output=True, text=True)
        after = temperature()
        rows = [json.loads(line) for line in (out / path).read_text().splitlines()] if (out / path).exists() else []
        broken = sum(r.get("outcome") == "infrastructure" for r in rows)
        entry = dict(block, path=path, started=round(started), seconds=round(time.time() - started),
                     temperature_c={"before": before, "after": after})
        if run.returncode:
            # Stopped by repeated infrastructure errors: keep the partial file, record the failure, retry later.
            entry["incidents"] = [{"type": "infrastructure", "detail": run.stderr[-300:], "rows": len(rows)}]
            index["failed"].append(entry)
            index_path.write_text(json.dumps(index, indent=2) + "\n")
            raise SystemExit(f"block {block} failed; rerun to retry it")
        if broken:
            # Isolated infrastructure rows stay unscored and are counted as missing pairs, never rerun selectively.
            incidents.append({"type": "infrastructure", "rows": broken})
        index["blocks"].append(dict(entry, incidents=incidents))
        index_path.write_text(json.dumps(index, indent=2) + "\n")
        print(block, round(time.time() - started), before, after, flush=True)


if __name__ == "__main__":
    main(*sys.argv[1:])

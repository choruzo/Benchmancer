"""Evaluate OpenCode on pinned upstream repairs. Requires Docker and a Linux OpenCode binary."""

import argparse
import difflib
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tempfile
import time
from pathlib import Path

from . import scoring
from .cases import canonical
from .provider import Gateway
from .repairs import CASES, sandbox, snapshot, test_tree, validate, write_tree


def config(max_tokens):
    provider = {
        "npm": "@ai-sdk/openai-compatible",
        "name": "Bench",
        "options": {"baseURL": "http://127.0.0.1:7777/v1", "apiKey": "placeholder"},
        "models": {
            "local": {
                "name": "local",
                "limit": {"context": 65536, "output": max_tokens},
            }
        },
    }
    permissions = {
        "*": "deny",
        **dict.fromkeys(("read", "edit", "bash", "shell", "glob", "grep", "list"), "allow"),
    }
    return {
        "autoupdate": False,
        "share": "disabled",
        "enabled_providers": ["bench"],
        "provider": {"bench": provider},
        "permission": permissions,
    }


def changes(root, files):
    changed = {}
    seen = set()
    for path in root.rglob("*"):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            continue
        name = path.relative_to(root).as_posix()
        seen.add(name)
        if not stat.S_ISREG(mode) or name not in files or path.stat().st_size > 2000000:
            changed[name] = None
        else:
            data = path.read_bytes()
            if data != files[name]:
                changed[name] = data
    for name in files.keys() - seen:
        changed[name] = None
    return changed


def run_agent(args, case, files, dest, settings):
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        root = base / "work"
        write_tree(root, files)
        conf = base / "opencode.json"
        conf.write_text(canonical(config(args.max_tokens)))
        addr = base / "relay.sock"
        name = "agent-" + base.name
        mounts = [
            (root, "/work", "rw"),
            (addr, "/relay.sock", "ro"),
            (conf, "/oc.json", "ro"),
            (Path(__file__).with_name("relay.py"), "/relay.py", "ro"),
            (Path(shutil.which("opencode")), "/usr/local/bin/opencode", "ro"),
        ]
        script = """mkdir -p "$HOME"
python /relay.py &
export OPENCODE_CONFIG=/oc.json OPENCODE_DISABLE_MODELS_FETCH=1 OPENCODE_DISABLE_DEFAULT_PLUGINS=1
exec opencode run --standalone -m bench/local --format json "$1"
"""
        cmd = sandbox(args.image, mounts, name) + [
            "timeout",
            "-k",
            "5",
            str(args.timeout),
            "sh",
            "-ec",
            script,
            "agent",
            case.prompt,
        ]
        with Gateway(addr, args.url, args.model, settings, args.max_requests) as gateway:
            started_at = time.time()
            started = time.monotonic()
            with (
                (dest / "events.jsonl").open("xb") as out,
                (dest / "stderr.log").open("xb") as err,
            ):
                try:
                    code = subprocess.run(
                        cmd,
                        check=False,
                        stdout=out,
                        stderr=err,
                        timeout=args.timeout + 20,
                    ).returncode
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)
                    raise
            duration = round(time.monotonic() - started, 2)
        return changes(root, files), {
            "started_at": started_at,
            "seconds": duration,
            "exit": code,
            "trace": gateway.trace,
            "exhausted": gateway.exhausted,
        }


def descriptor(args, name, case, base, settings, versions):
    fixture = [
        1,
        case.repo,
        base,
        case.fix,
        case.prompt,
        case.tests,
        args.timeout,
        args.max_requests,
        settings,
        versions,
        config(args.max_tokens),
    ]
    if case.extra_sources or case.extra_tests:
        fixture.extend([case.sources, case.targets])
    return {
        "category": case.category,
        "case": "opencode/" + name,
        "seed": 0,
        "repo": case.repo,
        "base": base,
        "fix": case.fix,
        "settings": settings,
        "model": args.model,
        "label": args.label,
        "versions": versions,
        "max_requests": args.max_requests,
        "timeout": args.timeout,
        "fixture_sha256": hashlib.sha256(canonical(fixture).encode()).hexdigest(),
    }


def evaluate(args, name, case, dest, settings, versions):
    base, files, hidden, reference = snapshot(case, args.cache)
    checks = validate(case, files, hidden, reference, args.image)
    (dest / "baseline.json").write_text(canonical(checks))
    row = descriptor(args, name, case, base, settings, versions)
    changed, stats = run_agent(args, case, files, dest, settings)
    row.update(stats, changed=sorted(changed))
    events = []
    for line in (dest / "events.jsonl").read_text(errors="replace").splitlines():
        if line.startswith("{"):
            try:
                events.append(json.loads(line))
            except json.JSONDecodeError:
                if not row["exit"]:
                    raise
    row["calls"] = sum(e["type"] == "tool_use" for e in events)
    replies = [e for e in events if e["type"] in ("text", "tool_use")]
    row["final"] = bool(replies and replies[-1]["type"] == "text" and replies[-1]["part"]["text"].strip())
    if not changed:
        status = "no_patch"
    elif changed.keys() - set(case.sources) or None in changed.values():
        status = "out_of_scope"
    else:
        with (dest / "solution.diff").open("xb") as patch:
            for path in sorted(changed):
                patch.writelines(
                    difflib.diff_bytes(
                        difflib.unified_diff,
                        files[path].splitlines(True),
                        changed[path].splitlines(True),
                        ("a/" + path).encode(),
                        ("b/" + path).encode(),
                    )
                )
        for stage, tests, expected in [
            ("public", {}, "public"),
            ("hidden", hidden, "green"),
        ]:
            result = test_tree(case, files | changed | tests, args.image)
            row[stage] = result["counts"]
            (dest / (stage + ".log")).write_text(result["log"])
            if not result["ok"] or result["counts"] != checks[expected]["counts"]:
                status = stage + "_failed"
                break
        else:
            status = "pass"
    row["patch_status"] = status
    if row["exhausted"]:
        status = "request_budget"
    elif row["exit"] in (124, 137):
        status = "timeout"
    elif row["exit"] or not row["trace"] or any("error" in r for r in row["trace"]):
        status = "infrastructure"
    elif status == "pass" and not row["final"]:
        status = "no_final"
    row.update(status=status, passed=None if status == "infrastructure" else status == "pass")
    row["scoring"] = scoring.legacy(row)
    return row


def environment(image):
    return {
        "opencode": subprocess.check_output(["opencode", "--version"], text=True).strip(),
        "image": subprocess.check_output(
            ["docker", "image", "inspect", "--format", "{{.Id}}", image], text=True
        ).strip(),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--label", default="")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--cache", type=Path, default=Path("build-quality/oc"))
    parser.add_argument("--image", default="quality-opencode:local")
    parser.add_argument("--only", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--max-requests", type=int, default=40)
    parser.add_argument("--timeout", type=int, default=360)
    parser.add_argument("--effort", default="low")
    args = parser.parse_args()
    if not (1 <= args.max_tokens < 65536 and args.timeout > 0 and args.max_requests > 0):
        parser.error("limits must be positive and output must fit the OpenCode context")
    if len(set(args.only)) != len(args.only):
        parser.error("duplicate case")
    if os.getuid() == 0:
        parser.error("run the benchmark as a non-root user")
    settings = {"temperature": 0, "max_tokens": args.max_tokens}
    if args.effort != "default":
        settings["reasoning_effort"] = args.effort
    versions = environment(args.image)
    args.out.mkdir(parents=True)
    errors = 0
    with (args.out / "results.jsonl").open("x") as log:
        for name in args.only:
            dest = args.out / name
            dest.mkdir()
            row = evaluate(args, name, CASES[name], dest, settings, versions)
            print(canonical(row), file=log, flush=True)
            print(
                name,
                row["status"],
                row["seconds"],
                row["calls"],
                row["changed"],
                flush=True,
            )
            errors += row["status"] == "infrastructure"
    if errors:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

"""Run a synthetic, Spanish-language quality pilot against a Chat Completions server."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import time
import urllib.request

from . import scoring
from .cases import TOOLS, ToolError, World, canonical, ledger, tasks, unbox

VERSION = 2
IMAGE = "python:3.12-slim"
MAX_REQUESTS = 18
MAX_ACTIONS = 16


def grade_code(case, text):
    # Only the inputs go into the container. Compare the returned values on the host.
    name, inputs, expected = case.expected
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", text, re.DOTALL)
    if len(blocks) > 1:
        return "multiple_solutions"
    source = blocks[0].strip() if blocks else text.strip()
    program = """import json, sys
source, name, inputs = json.load(sys.stdin)
namespace = {}
exec(source, namespace)
answers = [namespace[name](x) for x in inputs]
print(json.dumps([answers, inputs]))
"""
    cmd = ["docker", "run", "--rm", "-i", "--pull=never", "--network=none", "--read-only",
           "--cap-drop=ALL", "--security-opt=no-new-privileges", "--memory=256m", "--memory-swap=256m",
           "--pids-limit=32", "--cpus=1", "--user=65534:65534", IMAGE, "timeout", "-k", "1", "6",
           "python", "-ISB", "-c", program]
    # Drain a bounded amount of output. timeout inside the container also covers CPU loops.
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        try:
            proc.stdin.write(canonical([source, name, inputs]).encode())
            proc.stdin.close()
        except BrokenPipeError:
            pass
        output = proc.stdout.read(65537)
        proc.stdout.close()
        status = proc.wait(timeout=15)
    if status in (125, 126, 127):
        raise RuntimeError("Docker grader unavailable. Check the daemon and local image " + IMAGE)
    if status:
        return "code_timeout" if status == 124 else "code_error"
    try:
        if len(output) > 65536 or canonical(json.loads(output)) != canonical([expected, inputs]):
            return "failed_tests"
    except (ValueError, RecursionError):
        return "code_output"
    return "pass"


def request_for(case):
    if case.name.startswith("abierta/"):
        return dict(messages=[dict(role="user", content=case.prompt)])
    if case.name.startswith("bug/"):
        suffix = "Entrega solo el código Python 3.12 corregido, sin explicación. Usa la biblioteca estándar."
    else:
        suffix = "Entrega solo el objeto JSON solicitado como respuesta final."
    req = dict(messages=[dict(role="user", content=case.prompt + "\n" + suffix)])
    if case.tools:
        req["tools"] = [TOOLS[name] for name in case.tools]
    return req


def fit_ledger(seed, target, count):
    # Calibrate with the actual chat template, keeping whole records and their IDs.
    def measure(n):
        case = ledger(seed, n)
        return case, count(request_for(case))
    lo, hi = 20, 40
    best, used = measure(lo)
    if used > target:
        raise ValueError("context target too small")
    while hi <= target:
        candidate, length = measure(hi)
        if length > target:
            break
        best, lo = candidate, hi
        hi *= 2
    while lo + 1 < hi:
        mid = (lo + hi) // 2
        candidate, length = measure(mid)
        if length <= target:
            best, used, lo = candidate, length, mid
        else:
            hi = mid
    return best


class InvalidResponse(Exception):
    pass


def run_case(case, seed, chat, *, world=None, req=None):
    if world is None:
        world = World(case, seed)
    if req is None:
        req = request_for(case)
    trace = []
    calls = 0
    diagnostics = {}
    final = {}

    def turn(payload, role):
        if len(trace) >= MAX_REQUESTS:
            raise InvalidResponse("request_budget")
        response = chat(payload)
        choice = response["choices"][0]
        msg = choice["message"]
        trace.append(dict(role=role, usage=response.get("usage"), finish=choice.get("finish_reason"),
                          content=msg.get("content"), tools=msg.get("tool_calls", [])))
        if choice.get("finish_reason") == "length":
            raise InvalidResponse("length")
        return msg

    def worker(prompt):
        result = turn(dict(messages=[dict(role="user", content=prompt)]), "worker")
        return result.get("content") or ""

    def solve():
        nonlocal calls
        while True:
            msg = turn(req, "main")
            actions = msg.get("tool_calls")
            if not actions:
                text = msg.get("content") or ""
                final["text"] = text
                if case.name.startswith("abierta/"):
                    diagnostics["words"] = len(text.split())
                    return "review" if text.strip() else "empty"
                if case.name.startswith("bug/"):
                    diagnostics["extra_prose"] = "```" in unbox(text)
                    return grade_code(case, text)
                try:
                    answer = json.loads(unbox(text))
                    if isinstance(answer, dict) and isinstance(world.expected, dict):
                        diagnostics["mismatched_fields"] = sorted(
                            k for k in world.expected.keys() | answer.keys()
                            if k not in answer or k not in world.expected or
                            canonical(answer[k]) != canonical(world.expected[k]))
                    return world.grade(answer)
                except (ValueError, RecursionError):
                    return "invalid_json"
            req["messages"].append(dict(role="assistant", content=msg.get("content") or "", tool_calls=actions))
            for action in actions:
                if calls >= MAX_ACTIONS:
                    return "tool_budget"
                calls += 1
                stage = "malformed_call"
                try:
                    function = action["function"]
                    name, raw = function["name"], function["arguments"]
                    stage = "invalid_arguments"
                    args = json.loads(raw)
                    stage = "call"
                    reply = world.call(name, args, worker)
                    stage = "malformed_call"
                    action_id = action["id"]
                except (KeyError, TypeError, ValueError, RecursionError) as exc:
                    final["tool_error"] = exc.kind if isinstance(exc, ToolError) else (
                        "invalid_arguments" if stage == "call" else stage)
                    return "invalid_tool"
                req["messages"].append(dict(role="tool", tool_call_id=action_id, content=canonical(reply)))
                diagnostics.setdefault("tool_results", []).append(reply)
                if world.violation:
                    return "forbidden_action"

    started = time.monotonic()
    try:
        status = solve()
    except InvalidResponse as exc:
        status = str(exc)
    passed = None if case.name.startswith("abierta/") else status == "pass"
    family = getattr(getattr(world, "project", None), "category", None)
    process = world.process() if final.get("text") is not None and hasattr(world, "process") else None
    dims = scoring.assess(
        dict(case=case.name, status=status, passed=passed, violation=world.violation),
        text=None if case.name.startswith(("abierta/", "bug/")) else final.get("text"),
        expected=world.expected, family=family, process=process,
        tools=bool(req.get("tools")), tool_error=final.get("tool_error"))
    return dict(status=status, passed=passed, violation=world.violation, diagnostics=diagnostics,
                seconds=round(time.monotonic()-started, 3), calls=calls, trace=trace, scoring=dims)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", required=True, help="Server root without /v1")
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--seed", type=int, default=17)
    sizes = parser.add_mutually_exclusive_group()
    sizes.add_argument("--context", type=int, nargs="*", default=[4096], help="Input ceilings for /tokenize")
    sizes.add_argument("--records", type=int, nargs="+", help="Reuse exact ledger sizes across tokenizers")
    parser.add_argument("--only", nargs="+", help="Task families, e.g. plan bug contexto")
    parser.add_argument("--effort", default="low", help="reasoning_effort (default: low, use default to omit)")
    parser.add_argument("--max-tokens", type=int, default=8192)
    parser.add_argument("--label", default="", help="Quant, engine revision and serving configuration")
    args = parser.parse_args()
    base = args.url.rstrip("/")
    settings = dict(temperature=0, max_tokens=args.max_tokens)
    if args.max_tokens < 1:
        parser.error("--max-tokens must be positive")
    if args.effort != "default":
        settings["reasoning_effort"] = args.effort

    def post(path, payload):
        headers = {"Content-Type": "application/json"}
        if os.getenv("QUALITY_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["QUALITY_API_KEY"]
        req = urllib.request.Request(base + path, data=canonical(payload).encode(), headers=headers)
        with urllib.request.urlopen(req, timeout=180) as response:
            return json.load(response)

    def chat(payload):
        return post("/v1/chat/completions", dict(model=args.model, **settings, **payload))

    cases = list(tasks(args.seed))
    families = {c.name.split("/")[0] for c in cases} | {"contexto"}
    selected = set(args.only or families)
    if selected - families or any(n < 512 or n > 65536 for n in args.context):
        parser.error(f"families: {sorted(families)}, context range: 512..65536")
    cases = [c for c in cases if c.name.split("/")[0] in selected]
    if "contexto" in selected:
        if args.records:
            if any(n < 20 or n > 65536 for n in args.records):
                parser.error("record count out of range")
            cases.extend(ledger(args.seed, n) for n in sorted(set(args.records)))
        else:
            for target in sorted(set(args.context)):
                cases.append(fit_ledger(args.seed, target, lambda req: post("/tokenize", req | settings)["count"]))
    for case in cases:
        if case.records:
            case.name = f"contexto/libro-{case.records}"
    if len({c.name for c in cases}) != len(cases):
        parser.error("two context budgets produced the same ledger")
    if not cases:
        parser.error("empty suite")
    errors = 0
    with args.out.open("x", encoding="utf-8") as out:
        for case in cases:
            fixture = [VERSION, case.name, args.seed, settings, request_for(case), case.expected]
            digest = hashlib.sha256(canonical(fixture).encode()).hexdigest()
            try:
                result = run_case(case, args.seed, chat)
            except (OSError, RuntimeError, subprocess.SubprocessError, KeyError, IndexError, json.JSONDecodeError) as exc:
                result = dict(status="infrastructure", error=str(exc), passed=None)
                result["scoring"] = scoring.legacy(dict(case=case.name, **result))
                errors += 1
            row = dict(version=VERSION, case=case.name, seed=args.seed, model=args.model, label=args.label,
                       records=case.records, settings=settings, fixture_sha256=digest, **result)
            print(canonical(row), file=out, flush=True)
            print(case.name, result["status"], result.get("seconds", "-"), result.get("error", ""), flush=True)
    if errors:
        raise SystemExit(2)


if __name__ == "__main__":
    main()

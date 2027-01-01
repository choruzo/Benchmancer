"""Opt-in long-context serving suite for a dedicated local Tintero API."""
from __future__ import annotations

import argparse
import concurrent.futures
import http.client
import json
import math
import platform
import threading
import time
from contextlib import ExitStack
from urllib.parse import urlsplit
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from .longcases import (BENCHMANCER, VERSION, Case, Corpus, Renderer, canonical, common_tokens,
                        freeze, grade, sha)
from .longhttp import Client
from .longprobe import Probe


@dataclass(frozen=True)
class Wave:
    id: str
    window: int
    family: str
    seed: int
    depth: int
    lang: str = "en"
    sessions: int = 1
    split: str = "eval"
    shared: bool = False
    turn: int = 0
    cache: str = "cold"
    block: str = "baseline"
    reserve: int = 512
    boundary: int | None = None
    cancel: str | None = None
    stagger_ms: int = 0

    def cases(self):
        if (not isinstance(self.id, str) or not self.id.strip() or "/" in self.id
                or not isinstance(self.block, str) or not self.block.strip()
                or any(type(n) is not int for n in (self.sessions, self.window, self.reserve, self.stagger_ms))
                or self.sessions not in (1, 2, 4, 8) or self.cancel not in (None, "prefill", "decode")
                or (self.cancel and self.sessions < 2) or not 0 <= self.stagger_ms <= 60000
                or self.cache not in ("cold", "warm", "observe") or self.reserve < 1
                or self.window - self.reserve < 4096):
            raise ValueError(f"invalid wave {self.id}")
        return [Case(self.family, self.seed, self.depth, self.lang, i, self.turn, self.split, self.shared)
                for i in range(self.sessions)]


# Production Tintero endpoint. A collection may never target it, whatever the plan.
DENIED_PORTS = (8086,)


def endpoint(url):
    """(host, port) of a URL, with the scheme's default port."""
    parts = urlsplit(url)
    return (parts.hostname or "").lower(), parts.port or (443 if parts.scheme == "https" else 80)


def denied(url, extra=()):
    """True for the production port on any host, or for an endpoint listed with --deny-url."""
    host, port = endpoint(url)
    return port in DENIED_PORTS or (host, port) in {endpoint(u) for u in extra}


def read_plan(path):
    def unique(pairs):
        if len(pairs) != len(dict(pairs)):
            raise ValueError("duplicate key in wave")
        return dict(pairs)

    raw = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=unique)
    if not isinstance(raw, list):
        raise ValueError("expected a list of waves")
    try:
        plan = [Wave(**row) for row in raw]
    except TypeError as exc:
        raise ValueError("invalid wave fields") from exc
    for wave in plan:
        wave.cases()
    if not plan or len({w.id for w in plan}) != len(plan):
        raise ValueError("use a non-empty list of uniquely identified waves")
    pair = ("family", "seed", "lang", "depth", "sessions", "shared", "split", "window", "reserve", "boundary")
    for i, w in enumerate(plan):
        if w.boundary is not None:
            if (w.sessions != 1 or w.family != "edit" or w.turn not in (0, 1) or type(w.boundary) is not int
                    or abs(w.depth - 100 * w.boundary / (w.window - w.reserve)) > 1):
                raise ValueError("boundary cases require a single edit pair")
            if not w.turn and (i+1 == len(plan) or plan[i+1].turn != 1 or plan[i+1].family != "edit"):
                raise ValueError("boundary edit needs both turns")
        if w.turn and (not i or w.family not in ("edit", "agents", "handoff")
                       or plan[i-1].turn + 1 != w.turn
                       or any(getattr(w, k) != getattr(plan[i-1], k) for k in pair)):
            raise ValueError("a later turn needs the matching original immediately before it")
    return plan


def _utc():
    return datetime.now(timezone.utc).isoformat()


def _write(handle, obj):
    print(canonical(obj), file=handle, flush=True)


def _safe_info(data, fields):
    return {f: data[f] for f in fields.split() if f in data}


def _server_stats(before, after, sessions):
    # /metrics holds a newest-first history (12 by default). Never attribute a
    # row to a particular concurrent session by completion order.
    if after["totals"]["requests"] - before["totals"]["requests"] != sessions:
        return {"history": "contaminated"}
    rows = after["requests"][:sessions]
    if len(rows) != sessions:
        return {"history": "incomplete"}
    fields = ("expert_upload_mib", "expert_disk_mib", "doorbell_stalls", "engine_generated")
    totals = {k: sum(r[k] for r in rows) if all(r.get(k) is not None for r in rows) else None for k in fields}
    # Qwen's expert counters cover all slots that ran during one request.
    # Adding overlapping deltas would overcount bytes and stalls.
    if sessions > 1:
        for field in ("expert_upload_mib", "expert_disk_mib", "doorbell_stalls"):
            totals[field] = None
    return dict(totals, history="ok", guard_events=sum(bool(r.get("loop_guard")) for r in rows))


@dataclass
class RunState:
    model: str
    limit: int
    serving: int
    requests: int
    previous: list | None = None
    offset: int | None = None
    transcript: str | None = None
    receipts: set[str] = field(default_factory=set)


def _snapshot(client, model):
    health, status, metrics = (client.json(path) for path in ("/health", "/v1/status", "/metrics"))
    serving, limit = status["concurrency"]["serving"], health["max_context"]
    count = metrics["totals"]["requests"]
    if (health["ready"] is not True or health["model"] != model or status["activity"]["in_flight"] != 0
            or any(type(n) is not int for n in (serving, limit, count)) or min(serving, limit) < 1 or count < 0):
        raise ValueError("expected an idle dedicated server with the selected model")
    return RunState(model, limit, serving, count), health, metrics


def _before_wave(client, state):
    current, _, metrics = _snapshot(client, state.model)
    if (current.limit, current.serving) != (state.limit, state.serving):
        raise ValueError("server capacity changed")
    if current.requests != state.requests:
        raise ValueError("unaccounted requests between waves")
    return metrics


def _drain(client, timeout=60):
    until = time.monotonic() + timeout
    while (remaining := until - time.monotonic()) > 0:
        if client.json("/v1/status", timeout=remaining)["activity"]["in_flight"] == 0:
            return
        time.sleep(min(remaining, 0.1))
    raise TimeoutError("drain timeout")


def execute(wave, client, renderer, files, run_id, state):
    group = dict(run_id=run_id, **vars(wave), serving=state.serving,
                 load="burst" if wave.sessions > state.serving else "within_capacity")
    if wave.window > state.limit:
        _write(files["groups"], dict(group, status="context_limit", limit=state.limit))
        return
    cases = wave.cases()
    try:
        prepared = [renderer.prepare(case, wave.window, wave.reserve, wave.boundary) for case in cases]
        first = prepared[0]
        previous = common_tokens(state.previous or [], first.tokens)
        offset = first.meta.get("alignment_offset")
        if wave.boundary is not None and wave.turn and (previous != wave.boundary or state.offset != offset):
            raise ValueError("first difference or source offset does not match the requested edit")
        shared = min((common_tokens(first.tokens, item.tokens) for item in prepared[1:]), default=None)
        transcript = sha(canonical(first.messages[:-1])) if wave.shared else None
        if wave.shared and (any(item.messages[:-1] != first.messages[:-1] for item in prepared[1:])
                            or (wave.turn and transcript != state.transcript)
                            or (shared is not None and shared < 0.9 * len(first.tokens))):
            raise ValueError("inconsistent shared agent history")
        before = _before_wave(client, state)
    except (ValueError, KeyError, TypeError, OSError, http.client.HTTPException) as exc:
        _write(files["groups"], dict(group, status="preparation_failed", error=type(exc).__name__))
        raise
    rids = [f"{run_id}/{wave.id}/{i}" for i in range(wave.sessions)]
    for rid, item in zip(rids, prepared):
        _write(files["cases"], dict(item.meta, rid=rid, group=wave.id))
    group.update(common_prefix=shared, previous_prefix=previous, utc=_utc())
    state.previous, state.offset, state.transcript = first.tokens, offset, transcript
    barrier = threading.Barrier(wave.sessions)
    with concurrent.futures.ThreadPoolExecutor(max_workers=wave.sessions) as pool:
        futures = [pool.submit(client.stream, item, rid, barrier, wave.cancel if i == 0 else None,
                               i * wave.stagger_ms) for i, (rid, item) in enumerate(zip(rids, prepared))]
        results = [f.result() for f in futures]
    state.receipts.update(item.meta["expected"]["receipt"] for item in prepared
                          if "receipt" in item.meta["expected"])
    failed = []
    for case, item, (row, events) in zip(cases, prepared, results):
        _write(files["events"], dict(rid=row["rid"], events=events))
        cached = row["timings"].get("cache_n")
        ok = wave.cache == "observe" or (type(cached) is int and (
            (wave.cache == "cold" and cached == 0) or (wave.cache == "warm" and cached >= 0.8 * item.meta["prompt_n"])))
        expected = item.meta["expected"]
        score = grade(row["text"], expected, state.receipts - {expected.get("receipt")},
                      explain=case.family == "diagnose")
        score.update(passed=bool(score["strict"] and row["status"] == "ok" and ok))
        row.update(group=wave.id, session=case.session, cache_expected=ok, score=score,
                   truncated=row.get("finish") == "length")
        _write(files["requests"], row)
        if score["foreign_canary"]:
            failed.append("foreign_canary")
        elif wave.cancel and case.session == 0 and row["status"] == "client_cancel":
            continue
        elif row["status"] not in ("ok", "truncated", "empty", "unexpected_tool"):
            failed.append(row["status"])
    if wave.cancel:
        # A disconnect is not proof of a native STOP. Keep this cohort
        # separate and verify the terminal reason in the native trace.
        try:
            _drain(client)
        except TimeoutError:
            failed.append("drain_timeout")
        except (KeyError, TypeError, OSError, ValueError, http.client.HTTPException):
            failed.append("drain_unavailable")
        group["drain_end_ns"] = time.monotonic_ns()
    try:
        after = client.json("/metrics")
        history = _server_stats(before, after, wave.sessions)
        state.requests = after["totals"]["requests"]
    except (KeyError, TypeError, OSError, ValueError, http.client.HTTPException):
        history = {"history": "unavailable"}
    if history["history"] != "ok" or history.get("guard_events"):
        failed.append("history_" + history["history"] if history["history"] != "ok" else "guard")
    status = failed[0] if failed else "complete"
    if not failed and not all(r["cache_expected"] for r, _ in results):
        status = "cache_mismatch"
    if not failed and wave.cancel:
        status = "client_cancel" if results[0][0]["status"] == "client_cancel" else "cancel_not_triggered"
    group.update(start_ns=min(r["start_ns"] for r, _ in results), end_ns=max(r["end_ns"] for r, _ in results))
    _write(files["groups"], dict(group, **history, status=status))
    print(wave.id, status, [(r["status"], r["usage"].get("prompt_tokens"),
                            r["usage"].get("completion_tokens"), r["timings"].get("cache_n"),
                            r["score"]["passed"]) for r, _ in results], flush=True)
    if failed:
        raise RuntimeError(f"unsafe to continue after {status}")


def run(args):
    plan = read_plan(args.plan)
    corpus = Corpus(args.corpus)
    client = Client(args.url, args.model, args.effort, args.timeout)
    state, health, metrics = _snapshot(client, args.model)
    client.configure(metrics["engine"])
    renderer = Renderer(corpus, client)
    path = args.out
    probe = None if args.no_probe else Probe(args.bdf, args.server_pid, args.interval, client)
    path.mkdir(parents=True, exist_ok=False)
    manifest = dict(version=VERSION, benchmancer_base=BENCHMANCER, run_id=path.name, utc=_utc(),
                    python=platform.python_version(), system=platform.platform(), profile=args.profile,
                    corpus_sha256=corpus.digest, inventory=corpus.inventory, request=client.options,
                    rendered_suffix_ids=client.suffix,
                    plan=[vars(w) for w in plan], timeout_s=args.timeout, serving=state.serving,
                    sensors=probe.info() if probe else None, padding_s=args.padding if probe else 0,
                    health=_safe_info(health, "ready model max_context active_slots cache_slots images version"),
                    engine=_safe_info(metrics["engine"], "engine_kind model version ctx mtp dflash experts_vram "
                                      "experts_ram experts_disk experts_total cache_slots active_slots kv "
                                      "slot_disk_mib slot_park_mib adaptive_rdna4 expert_cache_mib system_prefix"),
                    modules={p.name: sha(p.read_bytes()) for p in Path(__file__).parent.glob("long*.py")})
    with (path / "manifest.json").open("x", encoding="utf-8") as file:
        _write(file, manifest)
    with ExitStack() as stack:
        files = {name: stack.enter_context((path / (name + ".jsonl")).open("x", encoding="utf-8"))
                 for name in ("cases", "groups", "requests", "events")}
        if probe:
            probe.start()
        try:
            if probe:
                time.sleep(args.padding)
            for wave in plan:
                execute(wave, client, renderer, files, path.name, state)
        finally:
            if probe:
                time.sleep(args.padding)
                probe.stop()
                probe.save(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    corpus = sub.add_parser("corpus", help="freeze public source excerpts from two local Git repositories")
    corpus.add_argument("--tintero", required=True, type=Path)
    corpus.add_argument("--benchmancer", type=Path, default=Path("."))
    corpus.add_argument("--out", type=Path, required=True)
    report = sub.add_parser("report", help="validate raw records and derive per-session and group metrics")
    report.add_argument("directory", type=Path)
    report.add_argument("--out", type=Path)
    collect = sub.add_parser("run", help="execute a plan on an isolated local server")
    for name in ("plan", "corpus", "out"):
        collect.add_argument("--" + name, type=Path, required=True)
    for name in ("url", "model", "profile"):
        collect.add_argument("--" + name, required=True)
    collect.add_argument("--effort", default="none", choices=("none", "low"))
    collect.add_argument("--timeout", type=float, default=900)
    collect.add_argument("--interval", type=float, default=0.1)
    collect.add_argument("--padding", type=float, default=5)
    collect.add_argument("--bdf", help="AMDGPU PCI address, e.g. 0000:03:00.0")
    collect.add_argument("--server-pid", type=int)
    collect.add_argument("--no-probe", action="store_true")
    collect.add_argument("--approved-plan", metavar="SHA256",
                         help="refuse to start unless the plan file has this SHA-256 (optional)")
    collect.add_argument("--deny-url", action="append", default=[], metavar="URL",
                         help="also refuse this endpoint (repeatable). Port 8086 is always refused")
    args = parser.parse_args(argv)
    if args.cmd == "corpus":
        print(canonical(freeze(args.tintero, args.benchmancer, args.out)))
    elif args.cmd == "report":
        from .longreport import summarize
        summary = summarize(args.directory)
        if args.out:
            with args.out.open("x", encoding="utf-8") as file:
                _write(file, summary)
        else:
            print(canonical(summary))
    else:
        if not math.isfinite(args.padding) or args.padding < 0:
            parser.error("padding must be finite and nonnegative")
        if args.server_pid is not None and args.server_pid < 1:
            parser.error("use a positive server PID")
        if denied(args.url, args.deny_url):
            parser.error("refusing a denied endpoint (production port 8086 or --deny-url)")
        # Optional operator gate, checked before any connection. Off by default.
        if args.approved_plan is not None and sha(args.plan.read_bytes()) != args.approved_plan.lower():
            parser.error("plan does not match --approved-plan")
        run(args)


if __name__ == "__main__":
    main()

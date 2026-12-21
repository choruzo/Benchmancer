"""Optional differential checks on the saved OpenCode patches, independent of the primary score."""

import argparse
import subprocess
import tempfile
from dataclasses import replace
from pathlib import Path

from .repairs import CASES, sandbox, snapshot, test_tree, write_tree

PROBES = {
    "indexed-set": """from boltons.setutils import IndexedSet


def test_update():
    for k in range(1, 21):
        for factory in (list, tuple, iter):
            s = IndexedSet([(0, 0)])
            groups = [[(i % 4, j % 5) for i in range(k)] for j in range(k)]
            assert s.update(*(factory(g) for g in groups)) is None
            expected = list(
                dict.fromkeys([(0, 0)] + [v for group in groups for v in group])
            )
            assert list(s) == expected
""",
    "numeric-range": """from more_itertools import numeric_range


def test_ranges():
    for stop in (10**25, 10**50, 10**90):
        for step in (1, 2, 3, 5, 11, 49, 103):
            for direction in (1, -1):
                for shift in (-2, -1, 0, 1, 2):
                    a, b = (
                        (0, direction * stop, step * direction),
                        (0, direction * (stop + shift), step * direction),
                    )
                    x, y = numeric_range(*a), numeric_range(*b)
                    assert (x == y) == (range(*a) == range(*b))
                    assert hash(y) == hash(range(*b))
""",
    "barrel-list": """from boltons.listutils import BarrelList


def test_deletions():
    for width in (2, 3, 4, 7, 10):
        for start in range(24):
            for end in [None, 35, *range(start + 1, 25)]:
                reference = list(range(24))
                x = BarrelList()
                x.lists = [reference[i : i + width] for i in range(0, 24, width)]
                del reference[start:end]
                del x[start:end]
                assert list(x) == reference and len(x) == len(reference), (
                    start,
                    end,
                    width,
                )
""",
}


def apply_patch(files, source, path):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_tree(root, {source: files[source]})
        subprocess.run(
            ["git", "apply", "--include=" + source, str(path.resolve())], cwd=tmp, check=True, timeout=10
        )
        result = root / source
        if result.is_symlink() or not result.is_file():
            raise ValueError(f"invalid patch for {source}")
        return {source: result.read_bytes()}


MEMORY = """from boltons.listutils import BarrelList
import tracemalloc, statistics

for n in [100000, 1000000]:
    blocks = [list(range(i, i + 1000)) for i in range(0, n, 1000)]
    samples = []
    for _ in range(5):
        seq = BarrelList()
        seq.lists = [b[:] for b in blocks]
        tracemalloc.start()
        del seq[950:3150]
        samples.append(tracemalloc.get_traced_memory()[1])
        tracemalloc.stop()
        assert len(seq) == n - 2200 and seq[949] == 949 and seq[950] == 3150
    print(n, statistics.median(samples))
"""


def measure_memory(image, files, label):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_tree(root, files)
        cmd = sandbox(image, [(root, "/work", "ro")], "probe-" + root.name)
        print(f"{label} (elements, median peak Python bytes)", flush=True)
        subprocess.run(cmd + ["timeout", "20", "python", "-c", MEMORY], check=True, timeout=25)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runs", type=Path, nargs="+")
    parser.add_argument("--cache", type=Path, default=Path("build-quality/oc"))
    parser.add_argument("--image", default="quality-opencode:local")
    parser.add_argument("--only", nargs="+", choices=PROBES, default=list(PROBES))
    parser.add_argument("--memory", action="store_true", help="Measure peak Python allocations for barrel-list")
    args = parser.parse_args()
    failed = False
    for name in args.only:
        case = CASES[name]
        _, files, _, reference = snapshot(case, args.cache)
        files["test_oracle.py"] = PROBES[name].encode()
        suite = replace(case, tests="test_oracle.py")
        red = test_tree(suite, files, args.image)
        green = test_tree(suite, files | reference, args.image)
        if not red["counts"].get("failed") or not green["ok"]:
            raise RuntimeError(f"invalid probe controls for {name}: {red}, {green}")
        profile = args.memory and name == "barrel-list"
        if profile:
            measure_memory(args.image, files | reference, "upstream")
        for run in args.runs:
            path = run / name / "solution.diff"
            if not path.exists():
                print(name, run, "missing patch")
                failed = True
                continue
            change = apply_patch(files, case.source, path)
            result = test_tree(suite, files | change, args.image)
            print(name, run, "pass" if result["ok"] else result["log"], flush=True)
            failed |= not result["ok"]
            if profile and result["ok"]:
                measure_memory(args.image, files | change, run)
    if failed:
        raise SystemExit(1)


if __name__ == "__main__":
    main()

"""Build the public site from complete, filtered matrix exports."""

import argparse
import hashlib
import json
from datetime import date
from pathlib import Path

from .cases import canonical
from .dashboard import dataset, render_configs
from .export import score
from .matrix import EFFORTS, PROJECTS, read_rows


def discover(root):
    paths = {
        p.parent
        for pattern in ("*/*/protocol.json", "*/*/scores.jsonl")
        for p in root.glob(pattern)
    }
    if not paths:
        raise ValueError(f"{root}: no published results")
    groups = {}
    for path in sorted(paths, reverse=True):
        day = date.fromisoformat(path.parent.name).isoformat()
        protocol = path / "protocol.json"
        if not protocol.is_file() or not (path / "scores.jsonl").is_file():
            raise ValueError(f"{path}: expected protocol.json and scores.jsonl")
        manifest = json.loads(protocol.read_text())
        model, label = manifest.pop("model"), manifest.pop("label")
        if (
            not isinstance(model, str)
            or not model.strip()
            or not isinstance(label, str)
        ):
            raise ValueError(f"{path}: invalid model or label")
        rows = read_rows(path)
        if len(rows) != len(PROJECTS) * len(EFFORTS):
            raise ValueError(f"{path}: incomplete matrix")
        digests = []
        for key, row in sorted(rows.items()):
            if type(row["passed"]) is not bool or row != score(row):
                raise ValueError(
                    f"{path}: expected scored rows from benchmancer.export"
                )
            digests.append((key, row["fixture_sha256"]))
        # A different environment or task input requires a separate comparison.
        signature = hashlib.sha256(canonical([manifest, digests]).encode()).hexdigest()
        group = groups.setdefault(signature, [])
        configs = dataset([path])
        for config in configs:
            config["date"] = day
        group.extend(configs)
    return list(groups.values())


def build(root, out):
    groups = discover(root)
    links = []
    for i, configs in enumerate(groups):
        filename = f"grupo-{i + 1}.html" if i else "index.html"
        title = f"{configs[0]['date']} · {configs[0]['model']}"
        if len(configs) > 2:
            title += f" + {len(configs) // 2 - 1}"
        links.append((filename, title))
    out.mkdir(parents=True, exist_ok=False)
    for i, configs in enumerate(groups):
        html = render_configs(configs, links, i)
        (out / links[i][0]).write_text(html, encoding="utf-8")
        print(links[i][0], len(configs) // 2, "model runs")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    build(args.root, args.out)


if __name__ == "__main__":
    main()

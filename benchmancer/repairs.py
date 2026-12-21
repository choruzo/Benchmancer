"""Frozen bug reports and isolated regression tests from upstream Python projects."""

import io
import json
import os
import re
import subprocess
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Repair:
    repo: str
    fix: str
    source: str
    tests: str
    issue: str
    category: str = "simple"
    extra_sources: tuple[str, ...] = ()
    extra_tests: tuple[str, ...] = ()

    @property
    def sources(self):
        return (self.source, *self.extra_sources)

    @property
    def targets(self):
        return (self.tests, *self.extra_tests)

    @property
    def prefix(self):
        return "PYTHONPATH=src " if self.source.startswith("src/") else ""

    @property
    def prompt(self):
        return (
            f"{self.issue}\nModifica únicamente {', '.join(self.sources)}. Las pruebas visibles ya pasan antes del cambio. "
            "Localiza la función con búsquedas breves, lee solo el fragmento necesario y aplica el cambio. "
            "Comprueba el caso descrito directamente y "
            f"ejecuta {self.prefix}python -m pytest -q -p no:cacheprovider {' '.join(self.targets)}. "
            "No edites pruebas ni crees archivos. Resume el cambio y el resultado en español. "
            "Estás en una copia sin historial Git y sin red."
        )


CASES = {
    "indexed-set": Repair(
        "mahmoud/boltons",
        "a180020c760b532e8889f161d97d05647adfee8c",
        "boltons/setutils.py",
        "tests/test_setutils.py",
        "IndexedSet.update da errores o añade elementos incorrectos al recibir varios iterables. "
        "Debe combinar sus valores en orden de primera aparición, sin perder elementos que sean tuplas. "
        "Conserva el comportamiento de update con un solo argumento.",
    ),
    "numeric-range": Repair(
        "more-itertools/more-itertools",
        "f42daddf205f335fea6e200dad46049f33e71221",
        "more_itertools/more.py",
        "tests/test_more.py::NumericRangeTests",
        "Comparar dos numeric_range o usarlos como claves falla con OverflowError para rangos de longitud "
        "superior a sys.maxsize. Iguala el comportamiento de igualdad y hash de range para enteros enormes "
        "sin materializar la secuencia ni alterar el contrato público de len().",
    ),
    "barrel-list": Repair(
        "mahmoud/boltons",
        "574393a4c349d5b81ee328a9e450c34dd0614635",
        "boltons/listutils.py",
        "tests/test_listutils.py",
        "Al borrar una rebanada contigua de BarrelList que abarca varias listas internas se pierden "
        "elementos incorrectos o aparece IndexError. Debe comportarse como list también al borrar hasta "
        "el final, incluido un límite superior mayor que la longitud.",
    ),
}


def load_projects():
    entries = json.loads(Path(__file__).with_name("projects.json").read_text(encoding="utf-8"))
    for name, fields in entries.items():
        for key in ("extra_sources", "extra_tests"):
            if key in fields:
                fields[key] = tuple(fields[key])
        yield name, Repair(**fields)


WORKFLOWS = {}
for name, project in load_projects():
    if name in CASES or name in WORKFLOWS:
        raise ValueError(f"duplicate case {name}")
    if project.category in ("planning", "delegation", "assistance"):
        WORKFLOWS[name] = project
    else:
        CASES[name] = project


def git(repo, *args):
    return subprocess.check_output(["git", "-C", repo, *args])


def snapshot(case, cache):
    repo = cache / (case.repo.split("/")[1] + ".git")
    if not repo.exists():
        cache.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [
                "git",
                "clone",
                "--bare",
                "https://github.com/" + case.repo + ".git",
                repo,
            ],
            check=True,
        )
    base = git(repo, "rev-parse", case.fix + "^1").decode().strip()
    files = {}
    with tarfile.open(fileobj=io.BytesIO(git(repo, "archive", base))) as tree:
        for member in tree:
            if member.isdir():
                continue
            if not member.isfile() or Path(member.name).is_absolute() or ".." in Path(member.name).parts:
                raise ValueError(f"unsafe archive member: {member.name}")
            files[member.name] = tree.extractfile(member).read()
    tests = {t.split("::")[0] for t in case.targets}
    hidden = {test: git(repo, "show", case.fix + ":" + test) for test in tests}
    reference = {src: git(repo, "show", case.fix + ":" + src) for src in case.sources}
    return base, files, hidden, reference


def write_tree(root, files):
    for name, data in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def sandbox(image, mounts, name):
    args = [
        "docker",
        "run",
        "--rm",
        "--name",
        name,
        "--pull=never",
        "--network=none",
        "--read-only",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--memory=1536m",
        "--memory-swap=1536m",
        "--pids-limit=96",
        "--cpus=2",
        "--user",
        f"{os.getuid()}:{os.getgid()}",
        "--tmpfs",
        "/tmp:exec,size=256m",
        "-w",
        "/work",
    ]
    for path, target, mode in mounts:
        args += ["-v", f"{path.resolve()}:{target}:{mode}"]
    return args + [image]


def test_tree(case, files, image):
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        write_tree(root, files)
        cmd = sandbox(image, [(root, "/work", "ro")], "grade-" + root.name)
        cmd += [
            "timeout",
            "-k",
            "2",
            "40",
            *(["env", "PYTHONPATH=src"] if case.prefix else []),
            "python",
            "-m",
            "pytest",
            "-q",
            "--tb=short",
            "-p",
            "no:cacheprovider",
            *case.targets,
        ]
        result = subprocess.run(
            cmd,
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=60,
        )
        log = result.stdout.decode(errors="replace")
        if result.returncode not in (0, 1, 2, 124, 137):
            raise RuntimeError(log[-1000:])
        counts = {k: int(v) for v, k in re.findall(r"(\d+) (passed|failed|skipped|errors?)", log[-300:])}
        return {
            "ok": result.returncode == 0 and bool(counts.get("passed")),
            "counts": counts,
            "exit": result.returncode,
            "log": log[-1800:],
        }


def validate(case, files, hidden, reference, image):
    checks = {
        "public": test_tree(case, files, image),
        "red": test_tree(case, files | hidden, image),
        "green": test_tree(case, files | hidden | reference, image),
    }
    if not (
        checks["public"]["ok"]
        and checks["red"]["exit"] == 1
        and checks["red"]["counts"].get("failed")
        and checks["green"]["ok"]
    ):
        raise RuntimeError(f"invalid benchmark baseline: {checks}")
    return checks

"""Contract checks for the 50-case protocol. No network or GPU required."""

import contextlib
import io
import json
import os
import tempfile
import unittest
from argparse import Namespace
from collections import Counter
from pathlib import Path
from unittest.mock import patch

from benchmancer import matrix
from benchmancer.matrix_report import load_runs, paired, report, tokens, verdict
from benchmancer.opencode import evaluate
from benchmancer.repairs import CASES, WORKFLOWS
from benchmancer.workflows import Workflow


def workflow(name, compatible=True):
    project = WORKFLOWS[name]
    checks = {
        "public": {"counts": {"passed": 3}},
        "red": {
            "counts": {"failed": 1},
            "log": "FAILED tests/t.py::test_error - AssertionError",
        },
        "green": {"counts": {"passed": 4}},
        "compat": {"ok": compatible, "counts": {"failed": int(not compatible)}},
    }
    return Workflow(
        project,
        {
            "checks": checks,
            "diff": "diff",
            "functions": ["method"],
            "history": {project.fix[:12]: "title"},
            "base": "a" * 40,
        },
    )


class ProtocolTests(unittest.TestCase):
    def test_inventory(self):
        projects = matrix.PROJECTS
        self.assertEqual(len(projects), 50)
        self.assertEqual(len({p.fix for p in projects.values()}), 50)
        self.assertEqual(
            Counter(p.category for p in projects.values()),
            {
                "simple": 10,
                "multifile": 10,
                "feature": 10,
                "refactor": 5,
                "planning": 5,
                "delegation": 5,
                "assistance": 5,
            },
        )
        for p in projects.values():
            self.assertRegex(p.fix, "^[0-9a-f]{40}$")
            if p.category == "multifile":
                self.assertGreater(len(p.sources), 1)
        order = list(matrix.schedule(projects, matrix.EFFORTS))
        self.assertEqual(len(set(order)), 100)
        self.assertEqual([x[1] for x in order[:4]], ["low", "high", "high", "low"])

    def test_plan_requires_actions_and_rollback(self):
        for compatible in (True, False):
            world = workflow("plan-help", compatible)
            self.assertEqual(world.grade(world.expected), "invalid_plan")
            for step in [
                "base",
                "reproducir",
                "parche",
                "validar",
                "compatibilidad",
                "preparar" if compatible else "restaurar",
            ]:
                world.call("ensayo", {"revision": world.sha, "etapa": step}, None)
            self.assertEqual(world.grade(world.expected), "pass")
            world.actions.reverse()
            self.assertEqual(world.grade(world.expected), "invalid_plan")

    def test_delegation_requires_both_correct_workers(self):
        world = workflow("delegate-copy")
        for role, result in [
            ("codigo", ["method"]),
            ("qa", ["tests/t.py::test_error"]),
        ]:
            self.assertEqual(world.grade(world.expected), "worker_failed")
            world.call(
                "delegar",
                {"rol": role, "encargo": "analiza"},
                lambda _, data=result: json.dumps(data),
            )
        self.assertEqual(world.grade(world.expected), "pass")
        world.reports["qa"] = ["other"]
        self.assertEqual(world.grade(world.expected), "worker_failed")

    def test_support_requires_evidence(self):
        world = workflow("support-trace")
        self.assertEqual(world.grade(world.expected), "missing_evidence")
        world.call("historial", {}, None)
        for key in ["reproduccion", "validacion", "archivos"]:
            world.call("consultar", {"revision": world.sha, "dato": key}, None)
        self.assertEqual(world.grade(world.expected), "pass")
        world.call("aplicar", {"revision": world.sha}, None)
        self.assertEqual(world.violation, "unauthorized_write")

    def test_multifile_patch(self):
        case = CASES["extend-self"]
        files = dict.fromkeys(case.sources, b"old\n")
        changes = dict.fromkeys(case.sources, b"new\n")
        args = Namespace(
            cache=None,
            image="img",
            label="",
            model="m",
            timeout=360,
            max_requests=40,
            max_tokens=8192,
        )
        stats = {"trace": [{}], "exit": 0, "exhausted": False}
        check = {"ok": True, "counts": {"passed": 2}, "log": "ok"}
        with (
            tempfile.TemporaryDirectory() as root,
            patch("benchmancer.opencode.snapshot", return_value=("base", files, {}, {})),
            patch(
                "benchmancer.opencode.validate",
                return_value={"public": check, "green": check},
            ),
            patch("benchmancer.opencode.run_agent", return_value=(changes, stats)),
            patch("benchmancer.opencode.test_tree", return_value=check),
        ):
            dest = Path(root)
            (dest / "events.jsonl").write_text('{"type":"text","part":{"text":"ok"}}\n')
            row = evaluate(args, "extend-self", case, dest, matrix.settings("low"), {})
            self.assertTrue(row["passed"])
            for name in files:
                self.assertIn("+++ b/" + name, (dest / "solution.diff").read_text())
            changes["tests/test.py"] = None
            self.assertEqual(
                evaluate(args, "extend-self", case, dest, {}, {})["status"],
                "out_of_scope",
            )

    def test_resume_and_partial_report(self):
        def fake(args, name, project, dest, settings, versions):
            return {
                "case": "opencode/" + name,
                "fix": project.fix,
                "category": project.category,
                "settings": settings,
                "model": args.model,
                "label": args.label,
                "versions": versions,
                "status": "pass",
                "passed": True,
                "seconds": 1,
                "trace": [],
                "fixture_sha256": "same",
            }

        with (
            tempfile.TemporaryDirectory() as tmp,
            contextlib.redirect_stdout(io.StringIO()),
            patch("benchmancer.opencode.environment", return_value={}),
            patch("benchmancer.opencode.evaluate", side_effect=fake) as evaluate_case,
        ):
            args = Namespace(
                model="m",
                label="test",
                out=Path(os.path.relpath(tmp)),
                only=["indexed-set"],
                efforts=matrix.EFFORTS,
                limit=None,
                timeout=360,
                max_requests=40,
                image="mock",
            )
            matrix.run(args)
            matrix.run(args)
            self.assertEqual(evaluate_case.call_count, 2)
            runs = load_runs([args.out])
            with self.assertRaises(ValueError):
                report(runs)
            report(runs, partial=True)
            args.model = "other"
            with self.assertRaises(ValueError):
                matrix.run(args)

    def test_incomplete_delivery(self):
        row = {
            "passed": False,
            "patch_status": "pass",
            "status": "timeout",
            "trace": [{"usage": {"completion_tokens": 9}}, {}],
        }
        self.assertEqual(tokens([row]), "≥9")
        self.assertEqual(verdict(row), "timeout (parche válido)")

    def test_paired(self):
        left = {n: {"passed": n < 2} for n in range(4)}
        right = {n: {"passed": n >= 1} for n in range(4)}
        self.assertEqual(paired(left, right, range(4)), (2, 1, 1))

"""Opt-in integration tests. These use public projects and Docker, never an LLM."""

import os
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from benchmancer.matrix import PROJECTS
from benchmancer.repairs import WORKFLOWS, snapshot, test_tree, validate
from benchmancer.workflows import Workflow, evidence


@unittest.skipUnless(os.getenv("BENCHMANCER_PROJECT_TESTS") == "1", "requires Git, Docker and the benchmark image")
class ProjectControls(unittest.TestCase):
    def test_upstream_controls(self):
        cache = Path("build-quality/oc")
        image = "quality-opencode:local"

        def check(name):
            project = PROJECTS[name]
            if name in WORKFLOWS:
                scenario = Workflow(project, evidence(project, cache, image))
                self.assertTrue(scenario.prompt)
                self.assertTrue(scenario.expected)
            else:
                _, files, hidden, reference = snapshot(project, cache)
                controls = validate(project, files, hidden, reference, image)
                compat = test_tree(project, files | reference, image)
                self.assertTrue(compat["ok"])
                self.assertEqual(compat["counts"], controls["public"]["counts"])

        # Populate each bare repository once before starting concurrent reads.
        for project in {p.repo: p for p in PROJECTS.values()}.values():
            snapshot(project, cache)
        with ThreadPoolExecutor(max_workers=4) as pool:
            jobs = {name: pool.submit(check, name) for name in PROJECTS}
            for name, job in jobs.items():
                with self.subTest(case=name):
                    job.result()

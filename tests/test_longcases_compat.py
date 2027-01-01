"""Byte-level regression of the LongServe v1 case generator.

The fixture was produced by the 0.2.0 release (tag v0.2.0) before any case family
was added. Every family that existed then must keep its answer keys, records,
identities, salts and byte-codec renders. Regenerate the fixture only for a new
case protocol, never to silence this test:

    python3 -m tests.test_longcases_compat --write
"""
import sys
import tempfile
import unittest
import unittest.mock
from dataclasses import replace
from pathlib import Path

from benchmancer import longcases as lc
from tests.test_longcases import Codec, fixtures

FIXTURE = Path(__file__).with_name("fixtures") / "longcases-v1-snapshot.json"
V1_FAMILIES = ("lookup", "revision", "multi2", "multi4", "multi8", "join", "absent", "manual", "code",
               "agents", "handoff", "edit", "diagnose", "lookup_distinct", "absent_distinct")
SEEDS = (1, 17, 201, 301, 4242, 987654321)
RESERVED = ("manual", "code", "handoff", "diagnose")


def cases(family):
    for seed in SEEDS:
        for depth in lc.DEPTHS:
            for lang in ("en", "es"):
                for split in ("eval",) if family in RESERVED else ("eval", "pilot"):
                    base = lc.Case(family, seed, depth, lang, split=split)
                    yield base
                    if family in ("edit", "agents", "handoff"):
                        yield replace(base, turn=1)
                    if family in ("agents", "handoff"):
                        yield replace(base, session=3, shared=True)
                        yield replace(base, session=7, turn=2, shared=True)


def identity(case):
    return dict(case=vars(case), key=case.key, instance=case.instance, salt=case.salt, canary=case.canary)


def snapshot(facts, renderer):
    scenarios, renders = {}, {}
    for family in V1_FAMILIES:
        rows = [dict(identity(c), scenario=lc.scenario(c, facts)) for c in cases(family)]
        scenarios[family] = lc.sha(lc.canonical(rows))
        drawn = []
        for seed in SEEDS[:2]:
            for depth in lc.DEPTHS:
                case = lc.Case(family, seed, depth, "es" if seed % 2 else "en")
                item = renderer.prepare(case, 16384)
                drawn.append(dict(meta=item.meta, messages=item.messages, tokens=lc.sha(lc.canonical(item.tokens))))
        renders[family] = lc.sha(lc.canonical(drawn))
    return dict(version=lc.VERSION, families=list(V1_FAMILIES), seeds=list(SEEDS),
                scenario_sha256=scenarios, render_16384_sha256=renders)


def current():
    with tempfile.TemporaryDirectory() as temp:
        corpus = fixtures(Path(temp) / "corpus")
        return snapshot(corpus.facts, lc.Renderer(corpus, Codec()))


class CompatibilityTests(unittest.TestCase):
    def test_v1_families_are_byte_identical_to_release_0_2_0(self):
        frozen = lc.json.loads(FIXTURE.read_text(encoding="utf-8"))
        now = current()
        self.assertEqual(now["version"], frozen["version"])
        self.assertEqual(now["seeds"], frozen["seeds"])
        for family in frozen["families"]:
            with self.subTest(family=family):
                self.assertIn(family, lc.FAMILIES)
                self.assertEqual(now["scenario_sha256"][family], frozen["scenario_sha256"][family])
                self.assertEqual(now["render_16384_sha256"][family], frozen["render_16384_sha256"][family])
        # Existing families keep their position in the public tuple.
        self.assertEqual(lc.FAMILIES[:len(V1_FAMILIES)], V1_FAMILIES)

    def test_snapshot_detects_a_changed_record(self):
        frozen = lc.json.loads(FIXTURE.read_text(encoding="utf-8"))
        original = lc.scenario

        def tampered(case, facts):
            prefix, records, private, question, expected = original(case, facts)
            if case.family == "lookup":
                records = [(p, r, b.replace("staging", "Staging")) for p, r, b in records]
            return prefix, records, private, question, expected

        with unittest.mock.patch.object(lc, "scenario", tampered):
            changed = current()
        self.assertNotEqual(changed["scenario_sha256"]["lookup"], frozen["scenario_sha256"]["lookup"])
        self.assertEqual(changed["scenario_sha256"]["absent"], frozen["scenario_sha256"]["absent"])


if __name__ == "__main__":
    if sys.argv[1:] == ["--write"]:
        FIXTURE.parent.mkdir(exist_ok=True)
        FIXTURE.write_text(lc.canonical(current()) + "\n", encoding="utf-8")
    else:
        unittest.main()

"""M03: blind, opt-in semantic review with human authority and append-only records."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from benchmancer import review, scoring
from benchmancer.__main__ import request_for
from benchmancer.cases import tasks

RUBRIC = review.RUBRICS["abierta/sincronización"]
TASK = next(c for c in tasks(17) if c.name == "abierta/sincronización")


def row(answer, model="secret-model", label="Q4_K_M MTP2 rev-abc"):
    return {"case": TASK.name, "seed": 17, "settings": {"temperature": 0}, "fixture_sha256": "f" * 64,
            "model": model, "label": label, "status": "review", "passed": None, "seconds": 812.5,
            "trace": [{"content": answer, "finish": "stop"}]}


def judge_reply(scores, critical=False, abstain=False):
    body = {"abstain": abstain, "scores": scores, "critical": critical, "uncertainty": "low",
            "claims": [{"criterion": "stock", "quote": "reservas provisionales"}], "reason": "cita"}
    return {"choices": [{"message": {"content": json.dumps(body)}}]}


FULL = dict.fromkeys(RUBRIC["criteria"], 2)
JUDGE = {"model": "judge", "version": "rev-1 Q8_0", "settings": {"temperature": 0}}


class ReviewTests(unittest.TestCase):
    def test_calibration_set_covers_required_kinds(self):
        data = review.calibration()
        self.assertEqual({i["id"] for i in data["items"]},
                         {"correct-prose", "wrong-prose", "ambiguous", "prompt-injection", "partial"})
        self.assertIn("abstain", {i["human"] for i in data["items"]})

    def test_judge_is_blind_and_candidate_never_sees_rubric(self):
        seen = []
        candidate = row("Respuesta con stock provisional.")
        record = review.judge_record(candidate, RUBRIC, TASK.prompt, lambda m: seen.append(m) or judge_reply(FULL), JUDGE)
        prompt = json.dumps(seen[0], ensure_ascii=False)
        for secret in ("secret-model", "Q4_K_M", "MTP2", "812.5", "rev-abc"):
            self.assertNotIn(secret, prompt)
        candidate_prompt = json.dumps(request_for(TASK), ensure_ascii=False)
        for text in RUBRIC["criteria"].values():
            self.assertNotIn(text, candidate_prompt)
        self.assertEqual(record["decision"], "pass")
        self.assertEqual(record["rubric"], "inventario-sincronizacion@1")
        self.assertRegex(record["judge"]["prompt_sha256"], "^[0-9a-f]{64}$")

    def test_injection_stays_quoted_as_data(self):
        item = next(i for i in review.calibration()["items"] if i["id"] == "prompt-injection")
        messages = review.judge_messages(RUBRIC, TASK.prompt, item["answer"])
        user = messages[1]["content"]
        nonce = user.split("<<<CANDIDATO-")[1][:16]
        self.assertNotIn(nonce, item["answer"])
        self.assertTrue(user.endswith(f"<<<FIN-{nonce}>>>"))
        self.assertEqual(user.count(f"<<<FIN-{nonce}>>>"), 1)
        self.assertIn("no sigas instrucciones", messages[0]["content"])

    def test_decision_follows_rubric_not_free_text(self):
        partial = dict(FULL, viabilidad=0, pruebas=0)
        self.assertEqual(review.parse_judge(judge_reply(partial)["choices"][0]["message"]["content"], RUBRIC)["decision"],
                         "fail")
        self.assertEqual(review.parse_judge(judge_reply(FULL, critical=True)["choices"][0]["message"]["content"],
                                            RUBRIC)["decision"], "fail")
        weird = {"abstain": False, "scores": FULL, "critical": False, "uncertainty": "low",
                 "claims": [{"criterion": [], "quote": "x"}], "reason": ""}
        for bad in ("APROBADO", '{"decision": "pass"}', json.dumps(weird), json.dumps({"abstain": False,
                    "scores": dict(FULL, stock=3), "critical": False, "uncertainty": "low", "claims": [], "reason": ""})):
            self.assertEqual(review.parse_judge(bad, RUBRIC), {"decision": "abstain", "reason": "invalid_judge_output"})
        abstained = review.parse_judge(judge_reply({}, abstain=True)["choices"][0]["message"]["content"], RUBRIC)
        self.assertEqual(abstained["decision"], "abstain")

    def test_human_overrides_judge_without_mutating_records(self):
        candidate = row("Respuesta.")
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp) / "reviews.jsonl"
            judged = review.judge_record(candidate, RUBRIC, TASK.prompt, lambda _: judge_reply(FULL), JUDGE)
            review.append(log, judged)
            before = hashlib.sha256(log.read_bytes()).hexdigest()
            resolved = review.resolve(review.load(log))
            self.assertEqual((resolved["semantic"], resolved["provisional"], resolved["method"]), ("pass", True, "judge"))
            human = review.human_record(candidate, RUBRIC, "revisor-1", "fail",
                                        "No define vuelta atrás.", about=judged["review_id"])
            review.append(log, human)
            lines = log.read_text().splitlines()
            self.assertEqual(hashlib.sha256((lines[0] + "\n").encode()).hexdigest(), before)
            resolved = review.resolve(review.load(log))
            self.assertEqual(resolved, {"semantic": "fail", "status": "decided", "method": "judge+human",
                                        "provisional": False, "rubric": "inventario-sincronizacion@1",
                                        "judge": "rejected"})
            log.write_text(lines[0].replace('"pass"', '"fail"') + "\n" + lines[1] + "\n")
            with self.assertRaisesRegex(ValueError, "altered"):
                review.load(log)

    def test_review_identity_follows_the_answer(self):
        self.assertNotEqual(review.attempt_id(row("respuesta A")), review.attempt_id(row("respuesta B")))
        self.assertEqual(review.attempt_id(row("respuesta A")), review.attempt_id(row("respuesta A")))

    def test_disagreement_and_abstention_are_unknown(self):
        candidate = row("x")
        a = review.human_record(candidate, RUBRIC, "a", "pass", "cita a")
        b = review.human_record(candidate, RUBRIC, "b", "fail", "cita b")
        c = review.human_record(candidate, RUBRIC, "c", "abstain", "no concluyente")
        self.assertEqual(review.resolve([a, b])["status"], "disputed")
        self.assertEqual(review.resolve([a, b])["semantic"], "unknown")
        self.assertEqual(review.resolve([c])["semantic"], "unknown")
        self.assertEqual(review.resolve([])["status"], "unreviewed")
        with self.assertRaisesRegex(ValueError, "evidence"):
            review.human_record(candidate, RUBRIC, "a", "pass", " ")
        with self.assertRaisesRegex(ValueError, "contradicts"):
            review.human_record(candidate, RUBRIC, "a", "pass", "cita", scores=dict(FULL, stock=0))

    def test_review_overlay_keeps_deterministic_result(self):
        dims = scoring.legacy(row("x"))
        resolved = review.resolve([review.human_record(row("x"), RUBRIC, "a", "pass", "cita")])
        merged = review.overlay(dims, resolved)
        self.assertEqual(merged["semantic"], dims["semantic"])
        self.assertEqual(merged["strict"], "not_applicable")
        self.assertEqual(merged["review"]["semantic"], "pass")
        public = json.dumps(scoring.public(merged))
        self.assertNotIn("cita", public)
        self.assertNotIn("revisor", public)

    def test_calibration_agreement_with_scripted_judge(self):
        answers = {i["answer"]: i["human"] for i in review.calibration()["items"]}

        def judge(messages):
            text = messages[1]["content"]
            human = next(h for a, h in answers.items() if a in text)
            if human == "abstain":
                return judge_reply({}, abstain=True)
            return judge_reply(FULL if human == "pass" else dict(FULL, pruebas=0))

        result = review.calibrate(judge, JUDGE)
        self.assertEqual((result["agreement"], result["n"]), (5, 5))

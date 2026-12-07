import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("ANTHROPIC_API_KEY", None)  # force deterministic path

from app.agents import TriageAgent
from app.coach import CreditCoach, check_advice_language

WEAK = {"months_utility_history": 3.0, "months_phone_history": 4.0, "on_time_payment_rate": 0.62,
        "account_tenure_months": 2.0, "active_accounts": 1}


class TestCoach(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.coach = CreditCoach(TriageAgent())
        cls.engine = cls.coach.engine

    def test_what_if_improves_score(self):
        r = self.engine.what_if(WEAK, {"on_time_payment_rate": 0.99, "wait_months": 12})
        self.assertGreater(r["score_after"], r["score_before"])

    def test_changes_are_clamped(self):
        r = self.engine.what_if(WEAK, {"on_time_payment_rate": 5, "active_accounts": 99})
        self.assertLessEqual(r["resulting_profile"]["on_time_payment_rate"], 0.999)
        self.assertEqual(r["resulting_profile"]["active_accounts"], 4)

    def test_path_plans_actually_reach_target(self):
        r = self.engine.path_to_approval(WEAK, target=0.55)
        for p in r["plans"]:
            new = self.engine.apply_changes(WEAK, p["changes"])
            self.assertGreaterEqual(self.engine.score(new), 0.55)
        efforts = [p["effort"] for p in r["plans"]]
        self.assertEqual(efforts, sorted(efforts))

    def test_chat_what_if_uses_model_tool(self):
        r = self.coach.chat(WEAK, "What if I wait 6 months?")
        self.assertEqual(r["tool_calls"][0]["tool"], "score_what_if")
        self.assertIn(str(r["tool_calls"][0]["output"]["score_after"]), r["reply"])

    def test_chat_default_finds_path(self):
        r = self.coach.chat(WEAK, "How do I get approved?")
        self.assertEqual(r["tool_calls"][0]["tool"], "find_path_to_approval")

    def test_model_is_monotone_for_what_ifs(self):
        # Better behaviour must never lower the score (monotonic constraints in training)
        prev = -1
        for w in (0, 3, 6, 12, 24):
            s = self.engine.score(self.engine.apply_changes(WEAK, {"wait_months": w}))
            self.assertGreaterEqual(s, prev)
            prev = s
        self.assertGreaterEqual(self.engine.score({**WEAK, "on_time_payment_rate": 0.99}), self.engine.score(WEAK))

    def test_advice_language_gate(self):
        self.assertTrue(check_advice_language("You are guaranteed approval"))
        self.assertFalse(check_advice_language("The model projects 0.61"))
        for risky in ("Your approval is a sure thing.", "Lenders will surely say yes.",
                      "You can't be denied after six months.", "We assure you this works."):
            self.assertTrue(check_advice_language(risky), risky)
        # word boundaries: must not fire on innocent words containing the same letters
        self.assertFalse(check_advice_language("Please reassure yourself by checking your statements."))


class TestDemoRun(unittest.TestCase):
    def test_dry_run_writes_nothing_and_traces_four_stages(self):
        import sqlite3
        from app.main import app, DB_PATH
        def counts():
            c = sqlite3.connect(DB_PATH)
            n = (c.execute("select count(*) from decisions").fetchone()[0],
                 c.execute("select count(*) from audit_trail").fetchone()[0])
            c.close()
            return n
        before = counts()
        r = app.test_client().post("/api/demo/run", json={"applicant_id": "APP100004"}).get_json()
        self.assertEqual([t["stage"] for t in r["trace"]],
                         ["triage", "explanation_draft", "compliance_review", "escalation"])
        self.assertEqual(counts(), before)

    def test_custom_applicant_in_failing_group_is_held(self):
        from app.main import app
        r = app.test_client().post("/api/demo/run", json=dict(
            months_utility_history=9, months_phone_history=20, on_time_payment_rate=.95,
            account_tenure_months=15, active_accounts=3, group_bucket="C")).get_json()
        self.assertEqual(r["final_status"], "pending_human_review")

    def test_custom_requires_all_signals(self):
        from app.main import app
        self.assertEqual(app.test_client().post("/api/demo/run", json={}).status_code, 400)


if __name__ == "__main__":
    unittest.main()

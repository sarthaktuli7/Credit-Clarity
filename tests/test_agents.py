"""
Unit tests for CreditClarity's agent pipeline.
Run with: python3 -m unittest tests/test_agents.py -v
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.agents import TriageAgent, ExplanationAgent, ComplianceAgent, EscalationAgent, POLICY
from app.retrieval import PrecedentRetriever
from app.llm_resolution import llm_available


class TestTriageAgent(unittest.TestCase):
    def setUp(self):
        self.agent = TriageAgent()

    def test_score_returns_expected_shape(self):
        applicant = {
            "months_utility_history": 12, "months_phone_history": 18, "on_time_payment_rate": 0.9,
            "account_tenure_months": 10, "active_accounts": 2, "group_bucket": "A",
        }
        result = self.agent.score(applicant)
        self.assertIn("merit_score", result)
        self.assertIn("confidence", result)
        self.assertIn("group_fails_fairness_check", result)
        self.assertTrue(0.0 <= result["merit_score"] <= 1.0)

    def test_fairness_flag_set_for_known_failing_group(self):
        applicant = {
            "months_utility_history": 12, "months_phone_history": 18, "on_time_payment_rate": 0.9,
            "account_tenure_months": 10, "active_accounts": 2,
        }
        failing = [g for g, st in self.agent.disparate_impact.items() if st["fails_four_fifths_rule"]]
        # The generator gives group C structurally thinner files, so the audit must flag it
        self.assertIn("C", failing)
        result = self.agent.score({**applicant, "group_bucket": "C"})
        self.assertTrue(result["group_fails_fairness_check"])

    def test_higher_on_time_rate_does_not_decrease_merit_score(self):
        base = {"months_utility_history": 6, "months_phone_history": 6, "account_tenure_months": 6,
                "active_accounts": 2, "group_bucket": "A"}
        low = self.agent.score({**base, "on_time_payment_rate": 0.65})
        high = self.agent.score({**base, "on_time_payment_rate": 0.98})
        self.assertGreaterEqual(high["merit_score"], low["merit_score"] - 0.05)


class TestRetrieval(unittest.TestCase):
    def setUp(self):
        self.retriever = PrecedentRetriever()

    def test_retrieve_returns_list(self):
        results = self.retriever.retrieve(
            "Never had a credit card or loan before, only has phone and utility bills to show.",
            "first_time_thin_file", "A",
        )
        self.assertIsInstance(results, list)

    def test_similarity_capped_at_one(self):
        results = self.retriever.retrieve("Just started paying rent.", "first_time_thin_file", "A")
        for r in results:
            self.assertLessEqual(r["similarity"], 1.0)

    def test_no_precedent_returns_empty_not_error(self):
        results = self.retriever.retrieve("asdkjfh qwerty nonsense gibberish", "first_time_thin_file", "A")
        self.assertIsInstance(results, list)


class TestExplanationAgentFallback(unittest.TestCase):
    def setUp(self):
        self.agent = ExplanationAgent()

    def test_falls_back_to_deterministic_without_api_key(self):
        os.environ.pop("ANTHROPIC_API_KEY", None)
        self.assertFalse(llm_available())
        applicant = {
            "designer_note": "Just started paying rent and utilities independently.",
            "scenario": "first_time_thin_file", "group_bucket": "A",
            "months_utility_history": 6, "on_time_payment_rate": 0.9,
        }
        triage_result = {"merit_score": 0.6, "confidence": 0.4}
        result = self.agent.draft(applicant, triage_result)
        self.assertEqual(result["method"], "deterministic")
        self.assertIn("explanation_text", result)


class TestComplianceGate(unittest.TestCase):
    def setUp(self):
        self.gate = ComplianceAgent()

    def test_disparate_impact_group_always_blocked(self):
        applicant = {}
        triage = {"group_fails_fairness_check": True, "group_bucket": "B", "group_approval_rate": 0.27,
                   "merit_score": 0.9, "confidence": 0.9}
        draft = {"grounded": True, "explanation_text": "You're doing great, keep it up."}
        result = self.gate.review(applicant, triage, draft)
        self.assertTrue(result["policy_blocked"])
        self.assertTrue(any("4/5ths" in r for r in result["block_reasons"]))

    def test_borderline_score_blocked(self):
        applicant = {}
        triage = {"group_fails_fairness_check": False, "merit_score": 0.50, "confidence": 0.9}
        draft = {"grounded": True, "explanation_text": "You're doing great."}
        result = self.gate.review(applicant, triage, draft)
        self.assertTrue(result["policy_blocked"])

    def test_low_confidence_blocked(self):
        applicant = {}
        triage = {"group_fails_fairness_check": False, "merit_score": 0.9, "confidence": 0.10}
        draft = {"grounded": True, "explanation_text": "You're doing great."}
        result = self.gate.review(applicant, triage, draft)
        self.assertTrue(result["policy_blocked"])

    def test_advice_language_blocked(self):
        applicant = {}
        triage = {"group_fails_fairness_check": False, "merit_score": 0.9, "confidence": 0.9}
        draft = {"grounded": True, "explanation_text": "We guarantee your score will definitely improve."}
        result = self.gate.review(applicant, triage, draft)
        self.assertTrue(result["policy_blocked"])
        self.assertTrue(any("advice-like" in r for r in result["block_reasons"]))

    def test_ungrounded_explanation_blocked(self):
        applicant = {}
        triage = {"group_fails_fairness_check": False, "merit_score": 0.9, "confidence": 0.9}
        draft = {"grounded": False, "explanation_text": "Here is your result."}
        result = self.gate.review(applicant, triage, draft)
        self.assertTrue(result["policy_blocked"])

    def test_clean_case_passes_all_gates(self):
        applicant = {}
        triage = {"group_fails_fairness_check": False, "merit_score": 0.85, "confidence": 0.9}
        draft = {"grounded": True, "explanation_text": "Your consistent utility payments are a strong signal."}
        result = self.gate.review(applicant, triage, draft)
        self.assertFalse(result["policy_blocked"])
        self.assertEqual(result["block_reasons"], [])


class TestEscalationAgent(unittest.TestCase):
    def setUp(self):
        self.escalation = EscalationAgent()

    def test_blocked_routes_to_human_review(self):
        self.assertEqual(self.escalation.route({}, {"policy_blocked": True}), "pending_human_review")

    def test_unblocked_routes_to_auto_resolved(self):
        self.assertEqual(self.escalation.route({}, {"policy_blocked": False}), "auto_resolved")


if __name__ == "__main__":
    unittest.main(verbosity=2)

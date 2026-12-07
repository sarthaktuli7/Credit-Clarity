import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import wallet, decisions

TODAY = date(2026, 12, 6)


class TestDecisions(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self):
        os.remove(self.db)

    def add(self, **kw):
        base = {"nickname": "C", "credit_limit": 1000, "balance": 0, "apr": 25, "statement_day": 5, "due_day": 1}
        base.update(kw)
        return wallet.upsert_card(base, self.db)

    def snap(self):
        return wallet.snapshot(self.db, TODAY)

    # ---- which card --------------------------------------------------------
    def test_prefers_card_without_interest_bearing_balance(self):
        self.add(nickname="Carrying", credit_limit=5000, balance=1000)
        self.add(nickname="Clean", credit_limit=1000, balance=0)
        r = decisions.which_card(self.snap(), 100, TODAY)
        self.assertEqual(r["numbers"]["best_card"], "Clean")

    def test_prefers_lower_post_purchase_utilization(self):
        self.add(nickname="Small", credit_limit=500, balance=0)
        self.add(nickname="Big", credit_limit=5000, balance=0)
        r = decisions.which_card(self.snap(), 200, TODAY)
        self.assertEqual(r["numbers"]["best_card"], "Big")

    def test_over_limit_card_is_never_best_and_all_over_is_reported(self):
        self.add(nickname="Tiny", credit_limit=100)
        self.assertIn("No single card", decisions.which_card(self.snap(), 500, TODAY)["headline"])
        self.add(nickname="Roomy", credit_limit=2000)
        self.assertEqual(decisions.which_card(self.snap(), 500, TODAY)["numbers"]["best_card"], "Roomy")

    def test_float_days_accounts_for_statement_cycle(self):
        # statement on the 20th, due on the 15th of the next month: ~40 days of float from Dec 6
        self.add(statement_day=20, due_day=15)
        c = self.snap()["cards"][0]
        self.assertEqual(decisions._float_days(c, TODAY), (date(2027, 1, 15) - TODAY).days)

    # ---- spare cash --------------------------------------------------------
    def test_cash_goes_to_expiring_promo_then_highest_apr(self):
        self.add(nickname="Promo", balance=600, apr=20, promo_end="2027-02-20", due_day=14)
        self.add(nickname="Cheap", balance=400, apr=15)
        self.add(nickname="Pricey", balance=400, apr=30)
        r = decisions.allocate_cash(self.snap(), 1000, TODAY)
        titles = [o["title"] for o in r["options"]]
        self.assertTrue(titles[0].endswith("Promo"))
        self.assertTrue(titles[1].endswith("Pricey"))
        self.assertLessEqual(r["numbers"]["applied"], 1000)
        self.assertGreater(r["numbers"]["interest_saved_per_month"], 0)

    def test_cash_never_overpays_a_balance(self):
        self.add(nickname="Small", balance=50, apr=25)
        r = decisions.allocate_cash(self.snap(), 1000, TODAY)
        self.assertEqual(r["numbers"]["applied"], 50)
        self.assertEqual(r["numbers"]["left_over"], 950)

    def test_cash_warns_when_checking_would_drop_below_a_months_spending(self):
        self.add(balance=500)
        wallet.upsert_account({"nickname": "Chk", "balance": 700}, self.db)
        wallet.set_cashflow({"monthly_income": 1000, "monthly_spending": 900}, self.db)
        r = decisions.allocate_cash(self.snap(), 500, TODAY)
        self.assertIn("buffer", r["caveats"][0])

    def test_cash_with_no_balances_is_an_error(self):
        self.add(balance=0)
        with self.assertRaises(decisions.DecisionError):
            decisions.allocate_cash(self.snap(), 100, TODAY)

    # ---- promo plan --------------------------------------------------------
    def test_promo_payment_clears_balance_by_the_deadline(self):
        cid = self.add(nickname="P", balance=1200, apr=24, due_day=14, promo_end="2027-02-19", min_payment=35)
        r = decisions.promo_plan(self.snap(), cid, TODAY)
        n = r["numbers"]
        self.assertEqual(n["payments_remaining"], 3)  # Dec 14, Jan 14, Feb 14
        self.assertGreaterEqual(n["payment_each"] * n["payments_remaining"], 1200)

    def test_promo_minimum_scenario_leaves_balance_and_interest(self):
        cid = self.add(nickname="P", balance=1200, apr=24, due_day=14, promo_end="2027-02-19", min_payment=35)
        n = decisions.promo_plan(self.snap(), cid, TODAY)["numbers"]
        self.assertEqual(n["balance_at_end_if_minimums"], 1200 - 3 * 35)
        self.assertGreater(n["monthly_interest_if_minimums"], 0)

    def test_promo_requires_active_promo_and_balance(self):
        no_promo = self.add(nickname="N", balance=100)
        with self.assertRaises(decisions.DecisionError):
            decisions.promo_plan(self.snap(), no_promo, TODAY)
        empty = self.add(nickname="E", balance=0, promo_end="2027-02-19")
        with self.assertRaises(decisions.DecisionError):
            decisions.promo_plan(self.snap(), empty, TODAY)

    def test_consistent_promo_amount_between_wallet_and_plan(self):
        cid = self.add(balance=1200, due_day=14, promo_end="2027-02-19")
        snap = self.snap()
        self.assertEqual(snap["cards"][0]["promo_payoff_monthly"],
                         decisions.promo_plan(snap, cid, TODAY)["numbers"]["payment_each"])

    # ---- validation / API --------------------------------------------------
    def test_amount_validation(self):
        self.add(balance=100)
        for bad in (None, "abc", 0, -5, 10**7):
            with self.assertRaises(decisions.DecisionError):
                decisions.which_card(self.snap(), bad, TODAY)

    def test_empty_wallet_is_a_clear_error(self):
        with self.assertRaises(decisions.DecisionError):
            decisions.which_card(self.snap(), 10, TODAY)


if __name__ == "__main__":
    unittest.main()

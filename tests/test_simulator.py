import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import wallet, simulator
from app.decisions import DecisionError

TODAY = date(2026, 12, 6)


def months_ago(n):
    y, m = divmod(TODAY.year * 12 + TODAY.month - 1 - n, 12)
    return date(y, m + 1, 1).isoformat()


class TestSimulator(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self):
        os.remove(self.db)

    def add(self, **kw):
        base = {"nickname": "C", "credit_limit": 1000, "balance": 0, "apr": 25, "statement_day": 5,
                "due_day": 1, "opened_date": months_ago(36)}
        base.update(kw)
        return wallet.upsert_card(base, self.db)

    def snap(self):
        return wallet.snapshot(self.db, TODAY)

    # ---- new card ----------------------------------------------------------
    def test_new_card_lowers_utilization_and_average_age(self):
        self.add(credit_limit=1000, balance=500, opened_date=months_ago(48))
        n = simulator.new_card(self.snap(), 1000)["numbers"]
        self.assertEqual(n["utilization_before"], 0.5)
        self.assertEqual(n["utilization_after"], 0.25)
        self.assertEqual(n["avg_age_before"], 48)
        self.assertEqual(n["avg_age_after"], 24)

    def test_new_card_near_term_is_negative_due_to_inquiry(self):
        self.add(balance=0)
        lo, hi = simulator.new_card(self.snap(), 1000)["numbers"]["near_term_points"]
        self.assertLess(hi, 0)
        self.assertLessEqual(lo, hi)

    def test_high_utilization_gets_a_bigger_long_term_benefit_than_low(self):
        self.add(credit_limit=1000, balance=600)          # 60% used
        high = simulator.new_card(self.snap(), 3000)["numbers"]["six_to_twelve_month_points"]
        wallet.clear_all(self.db)
        self.add(credit_limit=1000, balance=0)            # 0% used
        low = simulator.new_card(self.snap(), 3000)["numbers"]["six_to_twelve_month_points"]
        self.assertGreater(high[1], low[1])

    def test_thin_file_gets_larger_inquiry_hit(self):
        self.add(opened_date=months_ago(6))
        thin = simulator.new_card(self.snap(), 1000)["numbers"]["near_term_points"][0]
        wallet.clear_all(self.db)
        self.add(opened_date=months_ago(60))
        thick = simulator.new_card(self.snap(), 1000)["numbers"]["near_term_points"][0]
        self.assertLess(thin, thick)

    def test_waits_when_big_loan_is_close(self):
        self.add()
        r = simulator.new_card(self.snap(), 1000, months_until_big_loan=3)
        self.assertEqual(r["numbers"]["verdict"], "wait")
        self.assertTrue(r["headline"].startswith("Probably wait"))
        # a distant loan doesn't force a wait (0% utilization means little to gain, hence "neutral")
        self.assertNotEqual(simulator.new_card(self.snap(), 1000, months_until_big_loan=18)["numbers"]["verdict"], "wait")

    def test_waits_after_many_recent_accounts(self):
        for i in range(3):
            self.add(nickname=f"N{i}", opened_date=months_ago(4))
        self.assertEqual(simulator.new_card(self.snap(), 1000)["numbers"]["accounts_opened_last_12_months"], 3)
        self.assertEqual(simulator.new_card(self.snap(), 1000)["numbers"]["verdict"], "wait")

    def test_new_card_validation(self):
        self.add()
        for bad in (None, "x", 50, 10**6):
            with self.assertRaises(DecisionError):
                simulator.new_card(self.snap(), bad)
        with self.assertRaises(DecisionError):
            simulator.new_card(wallet.snapshot(tempfile.mktemp(suffix=".db"), TODAY), 1000)

    # ---- close card --------------------------------------------------------
    def test_closing_a_card_raises_utilization_when_others_carry_balance(self):
        self.add(nickname="Keep", credit_limit=1000, balance=400)
        gone = self.add(nickname="Close", credit_limit=3000, balance=0)
        n = simulator.close_card(self.snap(), gone)["numbers"]
        self.assertEqual(n["utilization_before"], 0.1)
        self.assertEqual(n["utilization_after"], 0.4)
        self.assertLess(n["immediate_points"][1], 0)

    def test_closing_oldest_card_is_flagged(self):
        old = self.add(nickname="Old", opened_date=months_ago(60))
        self.add(nickname="New", opened_date=months_ago(6))
        r = simulator.close_card(self.snap(), old)
        self.assertTrue(r["numbers"]["is_oldest"])
        self.assertTrue(r["headline"].startswith("Think twice"))

    def test_closing_assumes_payoff_of_that_cards_balance(self):
        self.add(nickname="Other", credit_limit=1000, balance=0)
        c = self.add(nickname="Owed", credit_limit=1000, balance=300)
        n = simulator.close_card(self.snap(), c)["numbers"]
        self.assertEqual(n["balance_to_pay_first"], 300)
        self.assertEqual(n["utilization_after"], 0.0)

    def test_cannot_close_only_card_or_unknown_card(self):
        only = self.add()
        with self.assertRaises(DecisionError):
            simulator.close_card(self.snap(), only)
        self.add(nickname="Second")
        with self.assertRaises(DecisionError):
            simulator.close_card(self.snap(), 9999)

    def test_zero_effect_wording(self):
        self.assertEqual(simulator._rng(0, 0), "about 0")
        self.assertEqual(simulator._rng(-8, -2), "-8 to -2")


if __name__ == "__main__":
    unittest.main()

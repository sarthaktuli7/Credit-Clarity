import os
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import wallet

TODAY = date(2026, 12, 6)


class TestWallet(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)

    def tearDown(self):
        os.remove(self.db)

    def card(self, **kw):
        base = {"nickname": "T", "credit_limit": 1000, "balance": 0, "apr": 25, "statement_day": 5, "due_day": 1}
        base.update(kw)
        return wallet.upsert_card(base, self.db)

    def snap(self):
        return wallet.snapshot(self.db, TODAY)

    def test_utilization_per_card_and_overall(self):
        self.card(nickname="A", credit_limit=1000, balance=500)
        self.card(nickname="B", credit_limit=3000, balance=0)
        s = self.snap()
        self.assertEqual(s["cards"][0]["utilization"], 0.5)
        self.assertEqual(s["summary"]["overall_utilization"], 0.125)
        self.assertEqual(s["summary"]["total_limit"], 4000)

    def test_paydown_target_reaches_nine_percent(self):
        self.card(credit_limit=1000, balance=500)
        self.assertEqual(self.snap()["cards"][0]["paydown_to_target"], 410.0)  # 500 - 9% of 1000

    def test_next_dates_roll_over_month_and_clamp(self):
        self.assertEqual(wallet.next_occurrence(1, TODAY), date(2027, 1, 1))   # already passed this month
        self.assertEqual(wallet.next_occurrence(6, TODAY), date(2026, 12, 6))  # today counts
        self.assertEqual(wallet.next_occurrence(31, date(2027, 2, 10)), date(2027, 2, 28))

    def test_promo_zero_interest_then_interest(self):
        self.card(nickname="P", balance=1200, apr=24, promo_end="2027-02-15")
        c = self.snap()["cards"][0]
        self.assertTrue(c["promo_active"])
        self.assertEqual(c["monthly_interest"], 0.0)
        self.assertEqual(c["promo_days_left"], 71)
        self.card(nickname="Expired", balance=1200, apr=24, promo_end="2026-11-01")
        self.assertEqual(self.snap()["cards"][1]["monthly_interest"], 24.0)  # 1200 * 24% / 12

    def test_promo_warning_surfaces(self):
        self.card(nickname="P", balance=900, promo_end="2027-01-20")
        titles = " ".join(i["title"] for i in self.snap()["insights"])
        self.assertIn("0% promo", titles)

    def test_account_age_and_checking_cover(self):
        self.card(balance=300, opened_date="2025-12-01")
        wallet.upsert_account({"nickname": "Chk", "balance": 1000}, self.db)
        s = self.snap()["summary"]
        self.assertEqual(s["avg_age_months"], 12)
        self.assertTrue(s["can_pay_all_now"])

    def test_cashflow_surplus(self):
        wallet.set_cashflow({"monthly_income": 1400, "monthly_spending": 1500}, self.db)
        self.assertEqual(self.snap()["summary"]["monthly_surplus"], -100)

    def test_validation_rejects_bad_input(self):
        for bad in ({"nickname": "", "credit_limit": 100}, {"nickname": "x", "credit_limit": -5},
                    {"nickname": "x", "credit_limit": "abc"}, {"nickname": "x", "credit_limit": 100, "statement_day": 40},
                    {"nickname": "x", "credit_limit": 100, "promo_end": "not-a-date"}):
            with self.assertRaises(wallet.ValidationError):
                wallet.upsert_card(bad, self.db)

    def test_update_and_delete(self):
        cid = self.card(balance=10)
        self.card(id=cid, balance=99)
        self.assertEqual(wallet.list_cards(self.db)[0]["balance"], 99)
        self.assertTrue(wallet.delete_card(cid, self.db))
        self.assertEqual(wallet.list_cards(self.db), [])

    def test_sample_loads_and_empty_state(self):
        self.assertEqual(self.snap()["insights"][0]["title"], "No cards yet")
        wallet.load_sample(self.db, TODAY)
        s = self.snap()
        self.assertEqual(s["summary"]["n_cards"], 4)
        self.assertTrue(any(c["promo_active"] for c in s["cards"]))


if __name__ == "__main__":
    unittest.main()

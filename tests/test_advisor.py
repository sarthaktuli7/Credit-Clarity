import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ.pop("ANTHROPIC_API_KEY", None)  # force the local router

from app import advisor, decisions, wallet

TODAY = date(2026, 12, 6)


class AdvisorBase(unittest.TestCase):
    def setUp(self):
        fd, self.db = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        wallet.load_sample(self.db, TODAY)

    def tearDown(self):
        os.remove(self.db)

    def snap(self):
        return wallet.snapshot(self.db, TODAY)


class TestRewardsAndContext(AdvisorBase):
    def test_parse_rewards(self):
        self.assertEqual(wallet.parse_rewards("groceries=3, dining=2%, other=1"),
                         {"groceries": 3.0, "dining": 2.0, "other": 1.0})
        self.assertEqual(wallet.parse_rewards(""), {})
        for bad in ("groceries", "pets=3", "dining=abc", "dining=50"):
            with self.assertRaises(wallet.ValidationError):
                wallet.parse_rewards(bad)

    def test_category_detection(self):
        self.assertEqual(decisions.category_for("Trader Joe's run"), "groceries")
        self.assertEqual(decisions.category_for("Uber to campus"), "transit")
        self.assertEqual(decisions.category_for("Amazon order"), "online")
        self.assertEqual(decisions.category_for("random thing"), "other")
        self.assertEqual(decisions.category_for("Amazon", explicit="dining"), "dining")  # explicit wins

    def test_rewards_break_ties_between_equal_cards(self):
        wallet.clear_all(self.db)
        base = dict(credit_limit=2000, balance=0, apr=20, statement_day=5, due_day=1)
        wallet.upsert_card({**base, "nickname": "Plain", "rewards": "other=1"}, self.db)
        wallet.upsert_card({**base, "nickname": "Grocer", "rewards": "groceries=5, other=1"}, self.db)
        r = decisions.which_card(self.snap(), 80, TODAY, merchant="Whole Foods")
        self.assertEqual(r["numbers"]["best_card"], "Grocer")
        self.assertEqual(r["numbers"]["category"], "groceries")
        r2 = decisions.which_card(self.snap(), 80, TODAY, merchant="random shop")
        self.assertEqual(r2["numbers"]["category"], "other")

    def test_interest_exposure_outranks_rewards_and_is_explained(self):
        wallet.clear_all(self.db)
        base = dict(credit_limit=2000, apr=20, statement_day=5, due_day=1)
        wallet.upsert_card({**base, "nickname": "Rich", "balance": 800, "rewards": "groceries=6"}, self.db)
        wallet.upsert_card({**base, "nickname": "Clean", "balance": 0, "rewards": "groceries=1"}, self.db)
        r = decisions.which_card(self.snap(), 80, TODAY, merchant="grocery")
        self.assertEqual(r["numbers"]["best_card"], "Clean")
        self.assertTrue(any("Rich" in c and "earns more" in c for c in r["caveats"]))

    def test_existing_database_is_migrated(self):
        fd, old = tempfile.mkstemp(suffix=".db")
        os.close(fd)
        c = sqlite3.connect(old)
        c.executescript("""CREATE TABLE cards (id INTEGER PRIMARY KEY AUTOINCREMENT, nickname TEXT NOT NULL,
            credit_limit REAL NOT NULL, balance REAL NOT NULL DEFAULT 0, apr REAL NOT NULL DEFAULT 0, promo_end TEXT,
            min_payment REAL NOT NULL DEFAULT 0, statement_day INTEGER NOT NULL DEFAULT 1,
            due_day INTEGER NOT NULL DEFAULT 1, opened_date TEXT, autopay INTEGER NOT NULL DEFAULT 0);
            INSERT INTO cards (nickname, credit_limit, balance) VALUES ('Legacy', 1000, 100);""")
        c.commit()
        c.close()
        try:
            cards = wallet.list_cards(old)
            self.assertEqual(cards[0]["nickname"], "Legacy")
            self.assertEqual(cards[0]["rewards"], "")
            self.assertEqual(cards[0]["annual_fee"], 0)
        finally:
            os.remove(old)


class TestAdvisorLocal(AdvisorBase):
    def chat(self, msg):
        return advisor.chat(self.snap(), msg, [], use_llm=True)

    def test_purchase_routes_to_which_card_with_merchant_and_amount(self):
        r = self.chat("Which card for $85 at Trader Joe's?")
        self.assertEqual(r["method"], "local")
        self.assertEqual(r["tool_calls"][0]["tool"], "which_card")
        self.assertEqual(r["tool_calls"][0]["input"]["amount"], 85.0)
        self.assertIn("groceries", r["reply"])

    def test_merchant_is_extracted_not_the_whole_sentence(self):
        r = self.chat("Which card for $85 at Trader Joe's?")
        inp = r["tool_calls"][0]["input"]
        self.assertEqual(inp["merchant"], "Trader Joe's")
        self.assertEqual(inp["category"], "groceries")
        self.assertNotIn("Which card", r["reply"].splitlines()[0])
        r = self.chat("I want to buy a $40 thing, which card should I use for dinner")
        self.assertEqual(r["tool_calls"][0]["input"]["category"], "dining")

    def test_spare_cash_routes_to_allocate(self):
        r = self.chat("I have $300 spare, where should it go?")
        self.assertEqual(r["tool_calls"][0]["tool"], "allocate_cash")
        self.assertEqual(r["tool_calls"][0]["input"]["amount"], 300.0)

    def test_new_card_with_timing(self):
        r = self.chat("Should I open a new card with a $3000 limit? I'm applying for an apartment in 4 months")
        call = r["tool_calls"][0]
        self.assertEqual(call["tool"], "new_card")
        self.assertEqual(call["input"]["credit_limit"], 3000.0)
        self.assertEqual(call["input"]["months_until_big_loan"], 4.0)
        self.assertIn("wait", r["reply"].lower())

    def test_close_and_promo_resolve_card_names(self):
        r = self.chat("What if I close the student card?")
        self.assertEqual(r["tool_calls"][0]["tool"], "close_card")
        self.assertIn("Student", r["reply"])
        r = self.chat("my promo is ending soon, what's the plan?")
        self.assertEqual(r["tool_calls"][0]["tool"], "promo_plan")
        self.assertIn("Travel", r["reply"])

    def test_default_is_wallet_summary(self):
        r = self.chat("How am I doing overall?")
        self.assertEqual(r["tool_calls"][0]["tool"], "wallet_summary")
        self.assertIn("utilization", r["reply"])

    def test_missing_amount_asks_instead_of_guessing(self):
        r = self.chat("which card should I use to buy something")
        self.assertEqual(r["tool_calls"], [])
        self.assertIn("How much", r["reply"])

    def test_unknown_card_lists_options(self):
        r = self.chat("close my platinum thing")
        self.assertIn("Which card", r["reply"])

    def test_empty_wallet_and_empty_message(self):
        wallet.clear_all(self.db)
        self.assertIn("empty", advisor.chat(self.snap(), "hello")["reply"])
        wallet.load_sample(self.db, TODAY)
        self.assertEqual(advisor.chat(self.snap(), "   ")["method"], "none")

    def test_tool_errors_become_replies_not_crashes(self):
        out = advisor.run_tool(self.snap(), "which_card", {"amount": -5})
        self.assertIn("error", out)
        self.assertIn("error", advisor.run_tool(self.snap(), "nonsense", {}))

    def test_advice_language_gate_blocks_promises(self):
        from unittest import mock
        with mock.patch.object(advisor, "_chat_fallback", return_value="You will definitely be approved."):
            r = advisor.chat(self.snap(), "anything")
        self.assertTrue(r["advice_flags"])
        self.assertNotIn("definitely be approved", r["reply"])

    def test_disclaimers_are_not_flagged_but_promises_are(self):
        from app.agents import find_advice_language as f
        for ok in ("Approval isn't assured.", "There is no guarantee of approval.", "I can't promise that.",
                   "This is not a promise.", "Approval is not guaranteed.", "That does not guarantee a higher score.",
                   "A reasonable compromise is to wait.", "It is not certain to help.",
                   "Approval and limit aren't assured, so check pre-qualification."):
            self.assertEqual(f(ok), [], ok)
        for bad in ("We guarantee approval.", "We can't be sure about much, but we guarantee approval.",
                    "You can't be denied.", "I promise your score will rise.", "Your approval is a sure thing.",
                    "You will definitely qualify.", "Approval is assured."):
            self.assertTrue(f(bad), bad)

    def _llm_patches(self, drafts):
        from unittest import mock
        return (mock.patch("app.llm_resolution.llm_available", return_value=True),
                mock.patch.object(advisor, "_chat_llm", side_effect=list(drafts)))

    def test_flagged_llm_reply_is_rewritten_once(self):
        a, b = self._llm_patches(["We guarantee approval.", "Approval is not certain; here are the numbers."])
        with a, b as llm:
            r = advisor.chat(self.snap(), "should I open a card?", [], use_llm=True)
        self.assertEqual(llm.call_count, 2)
        self.assertTrue(r["rewritten"])
        self.assertEqual(r["advice_flags"], [])
        self.assertEqual(r["first_draft_flags"], ["guarantee"])
        self.assertIn("not certain", r["reply"])

    def test_reply_is_replaced_only_if_the_rewrite_is_also_flagged(self):
        a, b = self._llm_patches(["We guarantee approval.", "You will definitely be approved."])
        with a, b:
            r = advisor.chat(self.snap(), "should I open a card?", [], use_llm=True)
        self.assertFalse(r["rewritten"])
        self.assertTrue(r["advice_flags"])
        self.assertIn("can't phrase that as a promise", r["reply"])

    def test_clean_llm_reply_is_not_retried(self):
        a, b = self._llm_patches(["Here are the numbers. Approval isn't assured."])
        with a, b as llm:
            r = advisor.chat(self.snap(), "should I open a card?", [], use_llm=True)
        self.assertEqual(llm.call_count, 1)
        self.assertFalse(r["rewritten"])
        self.assertIn("isn't assured", r["reply"])

    def test_find_card_matching(self):
        s = self.snap()
        self.assertEqual(advisor.find_card(s, "the travel one")["nickname"], "Travel 0% promo (sample)")
        self.assertIsNone(advisor.find_card(s, "platinum"))


if __name__ == "__main__":
    unittest.main()

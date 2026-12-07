import os
import sqlite3
import sys
import tempfile
import unittest
from datetime import date
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import catalog, cardlookup, wallet
from app.main import app


class TestCatalog(unittest.TestCase):
    def test_search(self):
        names = [c["name"] for c in catalog.search("discover student")]
        self.assertEqual(names, ["Discover it Student Cash Back"])
        self.assertGreater(len(catalog.search("")), 5)
        self.assertEqual(catalog.search("zzzz"), [])

    def test_add_months_clamps_day(self):
        self.assertEqual(catalog.add_months(date(2025, 1, 31), 1), date(2025, 2, 28))
        self.assertEqual(catalog.add_months(date(2024, 1, 31), 1), date(2024, 2, 29))
        self.assertEqual(catalog.add_months(date(2025, 11, 15), 3), date(2026, 2, 15))

    def test_card_body_estimates_promo_end(self):
        body, notes = catalog.card_body(catalog.get("discover_it_student"), "2026-06-01", 1500,
                                        today=date(2026, 12, 6))
        self.assertEqual(body["promo_end"], "2026-12-01")
        self.assertEqual((body["apr_estimated"], body["promo_estimated"]), (1, 1))
        self.assertTrue(any("already passed" in n for n in notes))

    def test_card_without_intro_has_no_promo(self):
        body, _ = catalog.card_body(catalog.get("citi_double_cash"), "2026-06-01", 5000)
        self.assertIsNone(body["promo_end"])
        self.assertEqual(body["promo_estimated"], 0)


class TestLookup(unittest.TestCase):
    def test_sanitize_drops_bad_values(self):
        out = cardlookup.sanitize({"card_name": "X", "annual_fee": -5, "intro_apr_months": 15.0, "apr_high": 999,
                                   "rewards": {"dining": 3, "bogus": 5, "gas": 500}, "notes": "a\n b"})
        self.assertIsNone(out["annual_fee"])
        self.assertEqual(out["intro_apr_months"], 15)
        self.assertIsNone(out["apr_high"])
        self.assertEqual(out["rewards"], "dining=3")
        self.assertEqual(out["notes"], "a b")

    def test_live_lookup_with_fake_client(self):
        text = '{"card_name":"Test Card","annual_fee":0,"rewards":{"other":2},"intro_apr_months":12,"apr_low":18,"apr_high":27}'
        resp = SimpleNamespace(content=[
            SimpleNamespace(type="web_search_tool_result", content=[SimpleNamespace(url="https://example.com/x")]),
            SimpleNamespace(type="text", text=text)])
        client = SimpleNamespace(messages=SimpleNamespace(create=lambda **kw: resp))
        r = cardlookup.live_lookup("Test Card", client=client)
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["intro_apr_months"], 12)
        self.assertEqual(r["sources"], ["https://example.com/x"])

    def test_live_lookup_errors_cleanly(self):
        self.assertFalse(cardlookup.live_lookup("x")["ok"])

        def boom(**kw):
            raise RuntimeError("web_search not enabled")
        r = cardlookup.live_lookup("Some Card", client=SimpleNamespace(messages=SimpleNamespace(create=boom)))
        self.assertFalse(r["ok"])
        self.assertIn("Live lookup failed", r["error"])


class TestEndpointsAndAuth(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "w.db")
        p = mock.patch.object(wallet, "WALLET_DB", self.path)
        p.start()
        self.addCleanup(p.stop)
        self.client = app.test_client()

    def test_from_catalog_adds_estimated_card_and_persists(self):
        r = self.client.post("/api/wallet/cards/from-catalog", json={
            "catalog_id": "discover_it_student", "opened_date": "2026-09-01", "credit_limit": 2000})
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["notes"])
        con = sqlite3.connect(self.path)
        row = con.execute("SELECT nickname, apr_estimated, promo_estimated, promo_end FROM cards").fetchone()
        con.close()
        self.assertEqual(row, ("Discover it Student Cash Back", 1, 1, "2027-03-01"))

    def test_from_catalog_requires_opened_date_and_name(self):
        self.assertEqual(self.client.post("/api/wallet/cards/from-catalog",
                                          json={"catalog_id": "apple_card", "credit_limit": 1000}).status_code, 400)
        self.assertEqual(self.client.post("/api/wallet/cards/from-catalog",
                                          json={"opened_date": "2026-01-01", "credit_limit": 1000}).status_code, 400)

    def test_password_protection(self):
        with mock.patch.dict(os.environ, {"APP_PASSWORD": "s3cret"}):
            self.assertEqual(self.client.get("/wallet").status_code, 401)
            import base64
            ok = {"Authorization": "Basic " + base64.b64encode(b"me:s3cret").decode()}
            bad = {"Authorization": "Basic " + base64.b64encode(b"me:nope").decode()}
            self.assertEqual(self.client.get("/wallet", headers=bad).status_code, 401)
            self.assertEqual(self.client.get("/wallet", headers=ok).status_code, 200)
        self.assertEqual(self.client.get("/wallet").status_code, 200)


if __name__ == "__main__":
    unittest.main()

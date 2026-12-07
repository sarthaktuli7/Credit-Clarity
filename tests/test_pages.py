import os
import re
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.main import app

PAGES = {  # path -> text that must appear (page identity)
    "/": "A private credit advisor",
    "/wallet": "My Wallet",
    "/decide": "Which card should I use",
    "/advisor": "Ask in plain English",
    "/console": "Review queue",
    "/trace": "Choose an applicant",
    "/coach": "What-if simulator",
}


class TestPages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = app.test_client()

    def test_every_page_renders_with_both_menu_groups(self):
        for path, marker in PAGES.items():
            html = self.client.get(path).get_data(as_text=True)
            self.assertIn(marker, html, path)
            self.assertIn("For me", html, path)
            self.assertIn("For compliance teams", html, path)
            self.assertIn("advisor_widget.js", html, path)
            self.assertNotIn("{%", html, path)  # no unrendered template syntax

    def test_current_page_is_highlighted_in_menu(self):
        for path in PAGES:
            if path == "/":
                continue
            html = self.client.get(path).get_data(as_text=True)
            on = re.findall(r'class="lnk on" href="([^"]+)"', html)
            self.assertEqual(on, [path], path)

    def test_landing_has_no_highlighted_link_and_console_moved(self):
        html = self.client.get("/").get_data(as_text=True)
        self.assertNotIn('class="lnk on"', html)
        self.assertEqual(self.client.get("/console").status_code, 200)

    def test_every_menu_target_exists(self):
        html = self.client.get("/").get_data(as_text=True)
        targets = set(re.findall(r'class="lnk[^"]*" href="([^"]+)"', html))
        self.assertEqual(targets, {"/wallet", "/decide", "/advisor", "/console", "/trace", "/coach"})
        for t in targets:
            self.assertEqual(self.client.get(t).status_code, 200, t)

    def test_static_widget_served(self):
        self.assertEqual(self.client.get("/static/advisor_widget.js").status_code, 200)


if __name__ == "__main__":
    unittest.main()

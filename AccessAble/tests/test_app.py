"""Automated tests for the AccessAble web app (pages, directory, reports, admin, security). Run from the project folder:  python -m unittest -v
Uses only the Python standard library and Flask's built-in test client."""
import os
import re
import sqlite3
import sys
import tempfile
import unittest

_tmp = tempfile.mkdtemp()
os.environ["ACCESSABLE_DB"] = os.path.join(_tmp, "test.db")
os.environ["ADMIN_PASSWORD"] = "test-password-123"
os.environ["SECRET_KEY"] = "test-secret-key"
for _name in ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL"):
    os.environ.pop(_name, None)          # tests always run the offline chatbot
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import app as accessable  # noqa: E402

VALID_REPORT = {"place_name": "Sample Library", "category": "Education",
                "report_type": "Accessibility barrier",
                "description": "The ramp is blocked by bicycles.", "contact": ""}


def token_from(html):
    return re.search(r'name="csrf_token" value="([^"]+)"', html).group(1)


class AccessAbleTests(unittest.TestCase):
    def setUp(self):
        accessable._events.clear()
        accessable.ADMIN_PASSWORD = "test-password-123"
        self.client = accessable.app.test_client()
        conn = sqlite3.connect(accessable.DB_PATH)
        conn.execute("DELETE FROM reports")
        conn.commit()
        conn.close()

    # -- helpers
    def chat(self, text):
        return self.client.post("/api/chat", json={"message": text}).get_json()["reply"]

    def login(self, client=None, password="test-password-123"):
        client = client or self.client
        token = token_from(client.get("/admin").get_data(as_text=True))
        return client.post("/admin", data={"password": password, "csrf_token": token})

    def report_count(self):
        conn = sqlite3.connect(accessable.DB_PATH)
        n = conn.execute("SELECT COUNT(*) FROM reports").fetchone()[0]
        conn.close()
        return n

    def last_report_id(self):
        conn = sqlite3.connect(accessable.DB_PATH)
        rid = conn.execute("SELECT MAX(id) FROM reports").fetchone()[0]
        conn.close()
        return rid

    def report_status(self, rid):
        conn = sqlite3.connect(accessable.DB_PATH)
        status = conn.execute("SELECT status FROM reports WHERE id=?", (rid,)).fetchone()[0]
        conn.close()
        return status

    # -- checklist tests 1-13
    def test_01_homepage_loads(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("Know before", r.get_data(as_text=True))

    def test_02_chat_wheelchair(self):
        self.assertIn("Accessible entrances", self.chat("What should I check for wheelchair access?"))

    def test_03_chat_restroom(self):
        self.assertIn("grab bar", self.chat("What makes a restroom accessible?"))

    def test_04_search_library(self):
        names = [p["name"] for p in self.client.get("/api/places?q=xavier").get_json()]
        self.assertEqual(names, ["Xavier University Libraries"])

    def test_05_filter_category(self):
        data = self.client.get("/api/places?category=Healthcare").get_json()
        self.assertEqual([p["category"] for p in data], ["Healthcare"])

    def test_06_filter_ramp(self):
        # No feature has been verified on site yet, so a feature filter returns nothing (never a guess).
        self.assertEqual(self.client.get("/api/places?feature=ramp").get_json(), [])
        self.assertEqual(len(self.client.get("/api/places").get_json()), 4)

    def test_07_incomplete_report_rejected(self):
        r = self.client.post("/api/report", json={"place_name": "X"})
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.get_json()["ok"])
        self.assertEqual(self.report_count(), 0)

    def test_08_complete_report_stored(self):
        r = self.client.post("/api/report", json=VALID_REPORT)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.get_json()["ok"])
        self.assertEqual(self.report_count(), 1)

    def test_09_admin_wrong_password(self):
        r = self.login(password="wrong")
        self.assertEqual(r.status_code, 401)
        self.assertIn("Incorrect password", r.get_data(as_text=True))
        self.assertNotIn("Community reports", self.client.get("/admin").get_data(as_text=True))

    def test_10_admin_correct_password(self):
        self.client.post("/api/report", json=VALID_REPORT)
        self.assertEqual(self.login().status_code, 302)
        page = self.client.get("/admin").get_data(as_text=True)
        self.assertIn("Community reports", page)
        self.assertIn("Sample Library", page)

    def test_11_mark_reviewed(self):
        self.client.post("/api/report", json=VALID_REPORT)
        rid = self.last_report_id()
        self.assertEqual(self.report_status(rid), "Pending")
        self.login()
        token = token_from(self.client.get("/admin").get_data(as_text=True))
        r = self.client.post(f"/admin/report/{rid}/Reviewed", data={"csrf_token": token})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.report_status(rid), "Reviewed")

    def test_13_health(self):
        self.assertEqual(self.client.get("/health").get_json(), {"status": "ok"})

    # -- tests added for the corrections
    def test_14_chat_ignores_unrelated_words(self):
        # Stray words that appear in the knowledge base ("room", "park", "weather") must not trigger answers.
        for text in ("Is there a trampoline room?", "something about hours", "Is there a park nearby?", "What's the weather?"):
            reply = self.chat(text)
            self.assertNotIn("Source:", reply, text)
            self.assertIn("AccessAble", reply, text)
        self.assertIn("Accessible parking", self.chat("How many accessible parking slots for 60 spaces?"))
        self.assertTrue(self.chat("Hello").startswith("Hello!"))

    def test_15_search_ignores_notes(self):
        # The notes repeat the same sentences in every record; they must not match searches.
        for word in ("verified", "contact", "reference"):
            self.assertEqual(self.client.get(f"/api/places?q={word}").get_json(), [], word)
        # Name, category and address are still searched.
        self.assertEqual(len(self.client.get("/api/places?q=corrales").get_json()), 1)
        self.assertEqual(len(self.client.get("/api/places?q=cagayan").get_json()), 4)

    def test_16_malformed_json_returns_400_not_500(self):
        r = self.client.post("/api/report", data="[1, 2]", content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.client.post("/api/chat", data="[1]", content_type="application/json").status_code, 200)

    def test_17_report_values_are_validated(self):
        bad = dict(VALID_REPORT, category="<script>")
        self.assertEqual(self.client.post("/api/report", json=bad).status_code, 400)
        bad = dict(VALID_REPORT, report_type="anything")
        self.assertEqual(self.client.post("/api/report", json=bad).status_code, 400)
        bad = dict(VALID_REPORT, description="x" * 1501)
        self.assertEqual(self.client.post("/api/report", json=bad).status_code, 400)
        bad = dict(VALID_REPORT, contact="not-an-email")
        self.assertEqual(self.client.post("/api/report", json=bad).status_code, 400)
        good = dict(VALID_REPORT, contact="user@example.com")
        self.assertEqual(self.client.post("/api/report", json=good).status_code, 200)
        self.assertEqual(self.report_count(), 1)

    def test_18_admin_posts_require_csrf_token(self):
        self.client.post("/api/report", json=VALID_REPORT)
        self.login()
        self.assertEqual(self.client.post(f"/admin/report/{self.last_report_id()}/Reviewed").status_code, 400)
        self.assertEqual(self.client.post("/admin/logout").status_code, 400)
        self.assertIn("Community reports", self.client.get("/admin").get_data(as_text=True))

    def test_19_admin_disabled_without_password(self):
        accessable.ADMIN_PASSWORD = ""
        page = self.client.get("/admin").get_data(as_text=True)
        self.assertIn("disabled", page)
        token = token_from(page)
        r = self.client.post("/admin", data={"password": "", "csrf_token": token})
        self.assertEqual(r.status_code, 503)
        self.assertNotIn("Community reports", self.client.get("/admin").get_data(as_text=True))

    def test_20_old_default_password_rejected(self):
        self.assertEqual(self.login(password="change-this-password").status_code, 401)

    def test_21_login_lockout(self):
        c = accessable.app.test_client()
        env = {"environ_overrides": {"REMOTE_ADDR": "10.9.9.9"}}
        token = token_from(c.get("/admin", **env).get_data(as_text=True))
        codes = [c.post("/admin", data={"password": "bad", "csrf_token": token}, **env).status_code
                 for _ in range(6)]
        self.assertEqual(codes, [401] * 5 + [429])
        right = c.post("/admin", data={"password": "test-password-123", "csrf_token": token}, **env)
        self.assertEqual(right.status_code, 429, "correct password is also refused while locked out")

    def test_22_report_rate_limit(self):
        codes = [self.client.post("/api/report", json=VALID_REPORT).status_code for _ in range(11)]
        self.assertEqual(codes, [200] * 10 + [429])

    def test_23_security_headers_and_cache(self):
        r = self.client.get("/")
        self.assertEqual(r.headers["X-Content-Type-Options"], "nosniff")
        self.assertEqual(r.headers["X-Frame-Options"], "DENY")
        self.assertIn("script-src 'self'", r.headers["Content-Security-Policy"])
        self.assertEqual(self.client.get("/admin").headers["Cache-Control"], "no-store")

    def test_24_api_errors_are_json(self):
        r = self.client.get("/api/report")           # wrong method
        self.assertEqual(r.status_code, 405)
        self.assertFalse(r.get_json()["ok"])
        big = self.client.post("/api/chat", data="x" * 40000, content_type="application/json")
        self.assertEqual(big.status_code, 413)
        self.assertFalse(big.get_json()["ok"])

    def test_25_admin_output_is_escaped(self):
        evil = dict(VALID_REPORT, place_name="<script>alert(1)</script>")
        self.client.post("/api/report", json=evil)
        self.login()
        page = self.client.get("/admin").get_data(as_text=True)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertIn("&lt;script&gt;", page)


if __name__ == "__main__":
    unittest.main(verbosity=2)

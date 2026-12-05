# tests/test_demo.py: prove that demo mode (the public app) never calls Claude.
#
# How to run (from the project folder, with the venv switched on):
#   python -m unittest tests.test_demo -v

import os
import tempfile
import unittest
from pathlib import Path

# Throwaway database, and force demo mode for these tests
os.environ["INVOICEFLOW_DB"] = str(Path(tempfile.mkdtemp(prefix="invoiceflow_demotest_")) / "test.db")
os.environ["INVOICEFLOW_DEMO"] = "1"

import src.extract  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from src import db, demo  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


# If anything tries to call Claude during these tests, fail loudly
def no_claude(*args, **kwargs):
    raise AssertionError("Claude was called in demo mode")


class DemoMode(unittest.TestCase):

    def setUp(self):
        db.reset_db()
        self.real_extract = src.extract.extract_invoice
        src.extract.extract_invoice = no_claude

    def tearDown(self):
        src.extract.extract_invoice = self.real_extract

    def test_demo_mode_is_on(self):
        self.assertFalse(demo.live_ai_available())

    def test_every_sample_has_a_saved_answer(self):
        files = demo.sample_files()
        self.assertEqual(len(files), 22)
        for path in files:
            self.assertIsNotNone(demo.saved_answer_for(path.read_bytes()), path.name)

    def test_other_pdfs_are_refused(self):
        self.assertIsNone(demo.saved_answer_for(b"%PDF-1.4 some other invoice"))

    def test_upload_page_highlights_own_key_and_samples_are_preloaded(self):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        at.button(key="signin_AP executive").click().run()
        self.assertFalse(at.exception)
        # The highlighted box is about bringing your own key; there is no sample picker
        self.assertTrue(any("own Anthropic API key" in i.value for i in at.info))
        self.assertEqual(len(at.selectbox), 0)
        self.assertEqual(len(at.get("file_uploader")), 0)   # upload box only after a key is entered
        # The 12 samples were loaded automatically (without calling Claude)
        statuses = [r["status"] for r in db.fetch_all("SELECT status FROM invoices")]
        self.assertEqual(len(statuses), 12)
        self.assertEqual(statuses.count("Pending approval"), 6)

    def sign_in_ap(self):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        at.button(key="signin_AP executive").click().run()
        return at

    def test_wrong_looking_key_is_caught(self):
        at = self.sign_in_ap()
        at.text_input(key="own_key").input("hello").run()
        self.assertTrue(any("sk-ant-" in w.value for w in at.warning))
        self.assertEqual(len(at.get("file_uploader")), 0)   # no upload box for a bad key

    def test_own_key_shows_upload_box_and_is_never_stored(self):
        at = self.sign_in_ap()
        at.text_input(key="own_key").input("sk-ant-test-not-a-real-key").run()
        self.assertFalse(at.exception)
        self.assertEqual(len(at.get("file_uploader")), 1)   # upload box appears
        # The key is not written anywhere in the database
        for table in ["invoices", "audit_log", "approvals"]:
            for row in db.fetch_all(f"SELECT * FROM {table}"):
                self.assertNotIn("sk-ant-test", str(row))
        # "Forget my key" clears it
        [b for b in at.button if b.label == "Forget my key"][0].click().run()
        self.assertEqual(at.text_input(key="own_key").value, "")


class OwnKeyIsUsed(unittest.TestCase):
    """extract_invoice must send the visitor's key, not the server's, to Claude."""

    def test_visitor_key_goes_to_claude(self):
        import anthropic
        used_keys = []

        class FakeClient:
            def __init__(self, api_key=None, **kwargs):
                used_keys.append(api_key)
                self.beta = self

            @property
            def messages(self):
                return self

            def create(self, **kwargs):
                raise anthropic.APIConnectionError(request=None)

        real = src.extract.anthropic.Anthropic
        src.extract.anthropic.Anthropic = FakeClient
        try:
            pdf = demo.sample_files()[0]
            result = src.extract.extract_invoice(pdf, api_key="sk-ant-visitor")
        finally:
            src.extract.anthropic.Anthropic = real
        self.assertEqual(used_keys, ["sk-ant-visitor"])
        self.assertFalse(result["ok"])


if __name__ == "__main__":
    unittest.main()

# tests/test_demo.py: prove that demo mode (the public app) never calls Claude.
#
# How to run (from the project folder, with the venv switched on):
#   python -m unittest tests.test_demo -v

import json
import os
import tempfile
import unittest
from pathlib import Path

# Throwaway database. Demo mode is switched on only while these tests run (see setUp),
# so the other test files keep testing the normal app.
os.environ.setdefault("INVOICEFLOW_DB", str(Path(tempfile.mkdtemp(prefix="invoiceflow_demotest_")) / "test.db"))

import src.extract  # noqa: E402
from streamlit.testing.v1 import AppTest  # noqa: E402

from src import checks, db, demo  # noqa: E402

APP = str(Path(__file__).resolve().parent.parent / "app.py")


# If anything tries to call Claude during these tests, fail loudly
def no_claude(*args, **kwargs):
    raise AssertionError("Claude was called in demo mode")


class DemoMode(unittest.TestCase):

    def setUp(self):
        os.environ["INVOICEFLOW_DEMO"] = "1"
        db.reset_db()
        self.real_extract = src.extract.extract_invoice
        src.extract.extract_invoice = no_claude

    def tearDown(self):
        src.extract.extract_invoice = self.real_extract
        os.environ.pop("INVOICEFLOW_DEMO", None)

    def test_demo_mode_is_on(self):
        self.assertFalse(demo.live_ai_available())

    def test_every_sample_has_a_saved_answer(self):
        files = demo.sample_files()
        self.assertEqual(len(files), 22)
        for path in files:
            self.assertIsNotNone(demo.saved_answer_for(path.read_bytes()), path.name)

    def test_other_pdfs_are_refused(self):
        self.assertIsNone(demo.saved_answer_for(b"%PDF-1.4 some other invoice"))

    def test_upload_page_highlights_own_key_and_starts_empty(self):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        at.button(key="signin_AP executive").click().run()
        self.assertFalse(at.exception)
        # The highlighted box is about bringing your own key; there is no sample picker
        self.assertTrue(any("own Anthropic API key" in i.value for i in at.info))
        self.assertEqual(len(at.selectbox), 0)
        self.assertEqual(len(at.get("file_uploader")), 0)   # upload box only after a key is entered
        # No built-in invoices: the app starts empty
        self.assertEqual(db.fetch_all("SELECT COUNT(*) AS n FROM invoices")[0]["n"], 0)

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
        # The key is not written anywhere: not in this visitor's database file, nor the main one
        workspace_file = db.DB_PATH.parent / "workspaces" / f"{at.session_state['workspace']}.db"
        for path in [workspace_file, db.DB_PATH]:
            if path.exists():
                self.assertNotIn(b"sk-ant-test", path.read_bytes())
        # "Forget my key" clears it
        [b for b in at.button if b.label == "Forget my key"][0].click().run()
        self.assertEqual(at.text_input(key="own_key").value, "")


    def test_visitors_cannot_see_each_others_invoices(self):
        visitor_a = self.sign_in_ap()
        visitor_b = self.sign_in_ap()
        ws_a = visitor_a.session_state["workspace"]
        ws_b = visitor_b.session_state["workspace"]
        self.assertNotEqual(ws_a, ws_b)                  # separate private workspaces
        self.assertTrue((db.DB_PATH.parent / "workspaces" / f"{ws_a}.db").exists())

        # Visitor A adds an invoice (written straight into A's workspace)
        data = json.loads(demo.SAVED_ANSWERS.read_text())["01_pixelcraft_good.pdf"]
        db.set_workspace_resolver(lambda: ws_a)
        result = checks.run_all_checks(data, db.fetch_all("SELECT * FROM vendors"),
                                       db.fetch_all("SELECT * FROM purchase_orders"), [])
        db.save_invoice(data, result, "Uploaded", "x.pdf")
        db.set_workspace_resolver(None)

        visitor_a.run()
        visitor_b.run()
        texts_a = [m.value for m in visitor_a.markdown]
        texts_b = [m.value for m in visitor_b.markdown]
        self.assertIn("**PixelCraft Studio Pvt Ltd**", texts_a)      # A sees their invoice
        self.assertNotIn("**PixelCraft Studio Pvt Ltd**", texts_b)   # B does not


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

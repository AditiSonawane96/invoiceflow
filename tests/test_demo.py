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

    def test_adding_a_sample_works_without_claude(self):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        at.button(key="signin_AP executive").click().run()
        self.assertTrue(any("22 sample invoices" in i.value for i in at.info))
        self.assertEqual(len(at.get("file_uploader")), 0)   # no upload box in the demo
        [b for b in at.button if b.label == "Add this invoice"][0].click().run()
        self.assertFalse(at.exception)
        saved = db.fetch_all("SELECT invoice_number FROM invoices")
        self.assertEqual([r["invoice_number"] for r in saved], ["PC/2026/045"])   # sample 01


if __name__ == "__main__":
    unittest.main()

# tests/test_app.py: open the app as each role and make sure every screen loads
# without errors. Uses Streamlit's built-in tester (AppTest), so no browser is needed.
#
# How to run (from the project folder, with the venv switched on):
#   python -m unittest tests.test_app -v
#
# Limit: Streamlit's tester can only open each role's FIRST page (Upload, My approvals,
# Dashboard). Review and Master data were checked by clicking through in a browser.
#
# It uses a throwaway database filled with the 12 sample invoices (from saved
# Claude answers), so your real data is never touched and no API key is needed.

import json
import os
import tempfile
import unittest
from pathlib import Path

# Point the app at a throwaway database BEFORE importing anything from src
os.environ["INVOICEFLOW_DB"] = str(Path(tempfile.mkdtemp(prefix="invoiceflow_apptest_")) / "test.db")

from streamlit.testing.v1 import AppTest  # noqa: E402

from src import checks, db, routing, tax  # noqa: E402

PROJECT = Path(__file__).resolve().parent.parent
APP = str(PROJECT / "app.py")
SAVED_ANSWERS = Path(__file__).resolve().parent / "fixtures" / "claude_extractions.json"


# Load the 12 sample invoices into the throwaway database, sending clean ones for approval
def load_sample_invoices():
    db.reset_db()
    vendors = db.fetch_all("SELECT * FROM vendors")
    for file_name, data in json.loads(SAVED_ANSWERS.read_text()).items():
        existing = db.fetch_all("SELECT invoice_id, vendor_id, invoice_number FROM invoices "
                                "WHERE status NOT IN ('Blocked', 'Rejected')")
        result = checks.run_all_checks(data, vendors, db.fetch_all("SELECT * FROM purchase_orders"), existing)
        status = "Uploaded" if result["status"] == "Passed" else result["status"]
        invoice_id = db.save_invoice(data, result, status, PROJECT / "sample_data" / "invoices" / file_name)
        tds = tax.suggest_for(data, result, exclude_id=invoice_id)["amount"] or 0
        db.save_tds(invoice_id, tds, tax.net_payable(data["total_amount"], tds), False, "Test")
        if status == "Uploaded":
            routing.send_for_approval(invoice_id)


class Screens(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        load_sample_invoices()

    # Start the app and click "Continue" on one role's card
    def sign_in(self, role):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        at.button(key=f"signin_{role}").click().run()
        self.assertFalse(at.exception, f"error after signing in as {role}")
        return at

    def test_sign_in_screen_shows_four_roles(self):
        at = AppTest.from_file(APP, default_timeout=30)
        at.run()
        self.assertFalse(at.exception)
        keys = [b.key for b in at.button]
        for role in ["AP executive", "Manager", "Finance lead", "Director"]:
            self.assertIn(f"signin_{role}", keys)

    def test_ap_executive_pages(self):
        at = self.sign_in("AP executive")
        self.assertIn("### Recent invoices", [m.value for m in at.markdown])

    def test_manager_sees_six_invoices_to_approve(self):
        at = self.sign_in("Manager")
        approve_buttons = [b for b in at.button if b.label == "Approve"]
        self.assertEqual(len(approve_buttons), 6)   # the 6 clean sample invoices

    def test_finance_lead_dashboard(self):
        at = self.sign_in("Finance lead")
        texts = [m.value for m in at.markdown]
        # The 4 headline cards, and the two "act on this" sections
        for label in ["Ready to pay", "Waiting for approval", "With AP to fix or send", "MSME due within 7 days"]:
            self.assertIn(f":gray[{label}]", texts)
        self.assertIn("### Stuck in approval", texts)
        self.assertIn("### MSME vendors to pay soon", texts)

    def test_manager_can_approve_from_the_card(self):
        at = self.sign_in("Manager")
        before = len([b for b in at.button if b.label == "Approve"])
        [b for b in at.button if b.label == "Approve"][0].click().run()
        self.assertFalse(at.exception)
        after = len([b for b in at.button if b.label == "Approve"])
        self.assertEqual(after, before - 1)   # one card fewer: it moved to the next approver
        load_sample_invoices()                # put the data back for the other tests

    def test_director_and_sign_out(self):
        at = self.sign_in("Director")
        sign_out = [b for b in at.sidebar.button if b.label == "Sign out"][0]
        sign_out.click().run()
        self.assertFalse(at.exception)
        self.assertIn("signin_Manager", [b.key for b in at.button])   # back on the sign-in screen


class SkipAhead(unittest.TestCase):

    def test_skip_moves_approval_and_msme_clocks(self):
        load_sample_invoices()
        # Invoice 1 (PixelCraft, an MSME vendor): the Manager approves, so the MSME clock starts
        routing.decide(routing.steps_for(1)[0]["approval_id"], "Approved")
        due_before = tax.msme_due_date(db.get_invoice(1)["accepted_date"], True)

        waiting, msme = routing.advance_time(24 * 7)

        self.assertEqual(waiting, 6)   # the 6 clean invoices are waiting for an approver
        self.assertEqual(msme, 1)      # only invoice 1 has an accepted MSME clock
        due_after = tax.msme_due_date(db.get_invoice(1)["accepted_date"], True)
        self.assertEqual((due_before - due_after).days, 7)
        flags = {w["flag"] for w in routing.waiting_for("Manager")}
        self.assertEqual(flags, {"Escalated"})   # 7 days is well over 48 hours
        load_sample_invoices()


if __name__ == "__main__":
    unittest.main()

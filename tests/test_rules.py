# tests/test_rules.py: small tests of the business rules with plain made-up inputs.
# No Claude, no API key, no database: these run in about a second.
#
# How to run (from the project folder, with the venv switched on):
#   python -m unittest tests.test_rules -v
#
# Each "test_..." function checks one rule. assertEqual(a, b) means "a must equal b".

import unittest
from datetime import date

from src import checks, routing, tax

# A made-up vendor and PO to reuse in the tests
VENDOR = {"vendor_id": "V1", "name": "Test Vendor", "pan": "AABCP1234K", "gstin": "27AABCP1234K1Z5",
          "service_type": "professional", "entity_type": "company"}
PO = {"po_number": "PO-1", "vendor_id": "V1", "description": "Test", "po_amount": 100_000,
      "amount_billed": 20_000, "status": "open"}

# A clean invoice; each test copies it and changes one thing
CLEAN = {"vendor_name": "Test Vendor", "pan": "AABCP1234K", "gstin": "27AABCP1234K1Z5",
         "invoice_number": "INV-1", "invoice_date": "2026-11-01", "po_number": "PO-1",
         "fee_amount": 50_000, "cgst": 4_500, "sgst": 4_500, "igst": None, "total_amount": 59_000}


def invoice(**changes):
    return {**CLEAN, **changes}


class RuleChecks(unittest.TestCase):

    def test_clean_invoice_passes_everything(self):
        result = checks.run_all_checks(invoice(), [VENDOR], [PO], [])
        self.assertEqual(result["status"], "Passed")

    def test_pan_format(self):
        self.assertTrue(checks.check_pan_format(invoice(pan="AABCP1234K"))["passed"])
        self.assertFalse(checks.check_pan_format(invoice(pan="AAB1234K"))["passed"])
        # No PAN is not a format error (TDS at 20% handles it instead)
        self.assertTrue(checks.check_pan_format(invoice(pan=None))["passed"])

    def test_gstin_must_contain_pan(self):
        self.assertTrue(checks.check_gstin(invoice(), VENDOR)["passed"])
        swapped = invoice(gstin="27AABCP2134K1Z5")   # two digits swapped
        self.assertFalse(checks.check_gstin(swapped, VENDOR)["passed"])

    def test_no_gstin_is_fine_only_without_gst(self):
        unregistered = invoice(gstin=None, cgst=None, sgst=None, total_amount=50_000)
        self.assertTrue(checks.check_gstin(unregistered, VENDOR)["passed"])
        charges_gst_anyway = invoice(gstin=None)
        self.assertFalse(checks.check_gstin(charges_gst_anyway, VENDOR)["passed"])

    def test_gst_type_never_both(self):
        self.assertFalse(checks.check_gst_type(invoice(igst=9_000))["passed"])
        self.assertTrue(checks.check_gst_type(invoice(cgst=None, sgst=None, igst=9_000))["passed"])

    def test_maths_allows_one_rupee(self):
        self.assertTrue(checks.check_maths(invoice(total_amount=59_001))["passed"])
        self.assertFalse(checks.check_maths(invoice(total_amount=59_002))["passed"])

    def test_duplicate_is_blocked(self):
        saved = [{"invoice_id": 1, "vendor_id": "V1", "invoice_number": "inv-1 "}]   # case and spaces ignored
        result = checks.run_all_checks(invoice(), [VENDOR], [PO], saved)
        self.assertEqual(result["status"], "Blocked")

    def test_fee_over_po_balance(self):
        # Balance is 1,00,000 - 20,000 = 80,000
        self.assertTrue(checks.check_po(invoice(fee_amount=80_000), VENDOR, [PO])[0]["passed"])
        self.assertFalse(checks.check_po(invoice(fee_amount=80_001), VENDOR, [PO])[0]["passed"])

    def test_money_waiting_for_approval_counts_against_the_po(self):
        # Balance 80,000 but 50,000 is already waiting for approval: only 30,000 is really left
        busy_po = {**PO, "committed": 50_000}
        self.assertTrue(checks.check_po(invoice(fee_amount=30_000), VENDOR, [busy_po])[0]["passed"])
        result = checks.check_po(invoice(fee_amount=30_001), VENDOR, [busy_po])[0]
        self.assertFalse(result["passed"])
        self.assertIn("waiting for approval ₹50,000", result["message"])

    def test_missing_po_gets_a_suggestion(self):
        result, _, suggestions = checks.check_po(invoice(po_number=None), VENDOR, [PO])
        self.assertFalse(result["passed"])
        self.assertEqual([po["po_number"] for po in suggestions], ["PO-1"])

    def test_vendor_matched_by_pan_then_gstin_then_name(self):
        self.assertEqual(checks.match_vendor({"pan": "AABCP1234K"}, [VENDOR]), VENDOR)
        self.assertEqual(checks.match_vendor({"gstin": "27AABCP1234K1Z5"}, [VENDOR]), VENDOR)
        self.assertEqual(checks.match_vendor({"vendor_name": " test vendor "}, [VENDOR]), VENDOR)
        self.assertIsNone(checks.match_vendor({"vendor_name": "Someone Else"}, [VENDOR]))

    def test_rupees_use_indian_grouping(self):
        self.assertEqual(checks.rupees(120000), "₹1,20,000")
        self.assertEqual(checks.rupees(2950000), "₹29,50,000")
        self.assertEqual(checks.rupees(999), "₹999")


class Routing(unittest.TestCase):

    def test_approvers_at_the_limits(self):
        self.assertEqual(routing.approvers_for(49_999), ["Manager"])
        self.assertEqual(routing.approvers_for(50_000), ["Manager", "Finance lead"])
        self.assertEqual(routing.approvers_for(200_000), ["Manager", "Finance lead"])
        self.assertEqual(routing.approvers_for(200_001), ["Manager", "Finance lead", "Director"])

    def test_reminder_and_escalation_flags(self):
        self.assertIsNone(routing.flag_for(23.9))
        self.assertEqual(routing.flag_for(24), "Reminder")
        self.assertEqual(routing.flag_for(48), "Escalated")


class Tds(unittest.TestCase):

    def vendor(self, service, entity, pan="AABCP1234K"):
        return {**VENDOR, "service_type": service, "entity_type": entity, "pan": pan}

    def test_professional_threshold(self):
        v = self.vendor("professional", "individual")
        self.assertEqual(tax.suggest_tds(50_000, v, "P", 0)["amount"], 0)        # exactly 50,000: not over
        self.assertEqual(tax.suggest_tds(50_001, v, "P", 0)["amount"], 5_000)    # 10% once over
        self.assertEqual(tax.suggest_tds(10_000, v, "P", 45_000)["amount"], 1_000)  # earlier fees count

    def test_contract_rates(self):
        self.assertEqual(tax.suggest_tds(10_000, self.vendor("contract", "individual"), "P")["amount"], 100)
        self.assertEqual(tax.suggest_tds(10_000, self.vendor("contract", "firm"), "P")["amount"], 200)
        self.assertEqual(tax.suggest_tds(10_000, self.vendor("contract", "company"), "P")["amount"], 200)

    def test_no_pan_is_20_percent(self):
        no_pan = self.vendor("contract", "company", pan=None)
        self.assertEqual(tax.suggest_tds(10_000, no_pan, None)["amount"], 2_000)

    def test_tds_is_on_fee_only(self):
        # Net payable = total (fee + GST) minus TDS on the fee
        self.assertEqual(tax.net_payable(118_000, 10_000), 108_000)

    def test_msme_due_date(self):
        self.assertEqual(tax.msme_due_date("2026-12-01", True), date(2027, 1, 15))
        self.assertIsNone(tax.msme_due_date("2026-12-01", False))   # not an MSME
        self.assertIsNone(tax.msme_due_date(None, True))            # not accepted yet

    def test_financial_year_starts_in_april(self):
        self.assertEqual(tax.financial_year_start(date(2027, 2, 1)), date(2026, 4, 1))
        self.assertEqual(tax.financial_year_start(date(2026, 4, 1)), date(2026, 4, 1))


if __name__ == "__main__":
    unittest.main()

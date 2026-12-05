# tests/test_against_expected.py: run all 12 sample invoices through InvoiceFlow
# and compare the results with the answer key (sample_data/expected_results.csv).
#
# How to run (from the project folder, with the venv switched on):
#   python -m tests.test_against_expected          uses saved Claude answers (free, no API key)
#   python -m tests.test_against_expected --live   asks Claude again for every PDF (costs a few cents)
#
# What it checks for each invoice, in file order (01 first):
#   - Extraction: did Claude read the 8 key fields correctly?
#   - Status:     Pending approval / Needs review / Blocked, as expected?
#   - Issue:      did the right check fail (or none, for clean invoices)?
#   - Approvers:  the right people for the amount?
#   - TDS:        the right amount?
#   - Net payable: right amount (only for clean invoices; the others say "after fix")
#
# It uses a throwaway database in a temporary folder, so your real data is never touched.

import csv
import json
import os
import sys
import tempfile
from pathlib import Path

# Point the app at a throwaway database BEFORE importing anything from src
TEMP_DIR = tempfile.mkdtemp(prefix="invoiceflow_test_")
os.environ["INVOICEFLOW_DB"] = str(Path(TEMP_DIR) / "test.db")

from src import checks, db, routing, tax  # noqa: E402  (must come after the line above)

PROJECT = Path(__file__).resolve().parent.parent
SAMPLES = PROJECT / "sample_data"
SAVED_ANSWERS = Path(__file__).resolve().parent / "fixtures" / "claude_extractions.json"

# Which check should fail for each kind of problem in the answer key.
# We look for these words in the "expected_issue" column.
ISSUE_TO_CHECK = [
    ("missing po", "PO match"),
    ("exceeds po balance", "PO match"),
    ("total does not equal", "Maths"),
    ("duplicate", "Duplicate"),
    ("gstin", "GSTIN"),
    ("cgst + sgst and igst", "GST type"),
]


# Work out which check the answer key expects to fail (None = no check should fail)
def expected_failed_check(issue_text):
    issue = issue_text.lower()
    for words, check_name in ISSUE_TO_CHECK:
        if words in issue:
            return check_name
    return None


# Get Claude's reading of one PDF: either saved earlier, or fresh from the API
def get_extraction(file_name, live, saved):
    if not live:
        return saved[file_name]
    from src.extract import extract_invoice   # only needed (and only needs a key) when live
    result = extract_invoice(SAMPLES / "invoices" / file_name)
    if not result["ok"]:
        print(f"  Claude could not read {file_name}: {result['error']}")
        return {}
    return result["data"]


# Compare two amounts, allowing for tiny rounding differences
def same_amount(a, b):
    return abs(float(a or 0) - float(b or 0)) < 0.5


# Compare the 8 key fields Claude read with the answer key. Returns (correct, total, wrong field names)
def score_extraction(data, row, vendor):
    pairs = {
        "vendor": ((vendor or {}).get("vendor_id"), row["vendor_id"]),
        "invoice_number": (data.get("invoice_number"), row["invoice_number"]),
        "po_number": (data.get("po_number") or "", row["po_number"]),
        "fee": (data.get("fee_amount"), row["fee"]),
        "cgst": (data.get("cgst"), row["cgst"]),
        "sgst": (data.get("sgst"), row["sgst"]),
        "igst": (data.get("igst"), row["igst"]),
        "total": (data.get("total_amount"), row["total_on_invoice"]),
    }
    wrong = []
    for name, (got, want) in pairs.items():
        if name in ("vendor", "invoice_number", "po_number"):
            ok = (got or "").strip() == want.strip()
        else:
            ok = same_amount(got, want)
        if not ok:
            wrong.append(name)
    return len(pairs) - len(wrong), len(pairs), wrong


def main():
    live = "--live" in sys.argv
    saved = json.loads(SAVED_ANSWERS.read_text())
    expected_rows = list(csv.DictReader(open(SAMPLES / "expected_results.csv", newline="")))

    db.reset_db()   # fresh throwaway database with the sample vendors and POs
    vendors = db.fetch_all("SELECT * FROM vendors")

    print(f"\nInvoiceFlow test against expected_results.csv  "
          f"({'LIVE Claude calls' if live else 'saved Claude answers'})\n")
    header = f"{'Invoice':34} {'Status':6} {'Issue':6} {'Approv':6} {'TDS':6} {'Net':6}  Notes"
    print(header)
    print("-" * len(header))

    fields_right = fields_total = 0
    invoices_passed = 0

    for row in expected_rows:
        data = get_extraction(row["file"], live, saved)

        # Same steps as the Upload page: checks, save, TDS
        existing = db.fetch_all(
            "SELECT invoice_id, vendor_id, invoice_number FROM invoices WHERE status NOT IN ('Blocked', 'Rejected')"
        )
        # Same as the app: money on invoices already waiting for approval counts against each PO
        result = checks.run_all_checks(data, vendors, routing.purchase_orders_with_commitments(), existing)
        status = "Uploaded" if result["status"] == "Passed" else result["status"]
        invoice_id = db.save_invoice(data, result, status, SAMPLES / "invoices" / row["file"])
        suggestion = tax.suggest_for(data, result, exclude_id=invoice_id)
        tds = suggestion["amount"] or 0
        net = tax.net_payable(data.get("total_amount"), tds)
        db.save_tds(invoice_id, tds, net, False, "Test")

        # Same step as "Confirm and send for approval" on the Review page
        if status == "Uploaded":
            routing.send_for_approval(invoice_id)
            status = "Pending approval"

        notes = []

        # 1. Status
        status_ok = status == row["expected_status"]
        if not status_ok:
            notes.append(f"status {status}, expected {row['expected_status']}")

        # 2. Issue: exactly the expected check fails (or none)
        failed = [c["name"] for c in result["checks"] if not c["passed"]]
        want_check = expected_failed_check(row["expected_issue"])
        issue_ok = failed == ([want_check] if want_check else [])
        if not issue_ok:
            notes.append(f"failed checks {failed or 'none'}, expected {want_check or 'none'}")
        # Invoice 07 should also get PO-2026-107 as the first suggestion
        if "suggest" in row["expected_issue"]:
            suggested = [po["po_number"] for po in result["po_suggestions"]]
            wanted_po = row["expected_issue"].split("suggest")[-1].strip()
            if not suggested or suggested[0] != wanted_po:
                issue_ok = False
                notes.append(f"suggested {suggested}, expected {wanted_po} first")

        # 3. Approvers (blocked duplicates go to nobody)
        if row["expected_approvers"] == "None":
            approvers_ok = status == "Blocked"
        else:
            got = routing.approvers_for(data.get("total_amount") or 0)
            approvers_ok = ", ".join(got) == row["expected_approvers"]
            if not approvers_ok:
                notes.append(f"approvers {got}, expected {row['expected_approvers']}")

        # 4. TDS
        tds_ok = same_amount(tds, row["expected_tds"])
        if not tds_ok:
            notes.append(f"TDS {tds:.0f}, expected {row['expected_tds']}")

        # 5. Net payable (only checked where the answer key gives a number)
        if row["expected_net_payable"] == "after fix":
            net_ok = None
        else:
            net_ok = same_amount(net, row["expected_net_payable"])
            if not net_ok:
                notes.append(f"net {net:.0f}, expected {row['expected_net_payable']}")

        # Extraction accuracy for this invoice
        right, total, wrong = score_extraction(data, row, result["vendor"])
        fields_right += right
        fields_total += total
        if wrong:
            notes.append("misread: " + ", ".join(wrong))

        results = [status_ok, issue_ok, approvers_ok, tds_ok, net_ok]
        passed = all(r is not False for r in results) and not wrong
        invoices_passed += passed

        def mark(r):
            return "  -   " if r is None else ("  ok  " if r else " FAIL ")
        print(f"{row['file']:34} " + " ".join(mark(r) for r in results) + "  " + "; ".join(notes))

    accuracy = 100 * fields_right / fields_total
    print("-" * len(header))
    print(f"Invoices fully matching the answer key: {invoices_passed} of {len(expected_rows)}")
    print(f"Extraction accuracy: {fields_right} of {fields_total} fields correct ({accuracy:.1f}%, target above 95%)")

    # Exit code 0 = all good, 1 = something failed (useful for automatic testing later)
    all_good = invoices_passed == len(expected_rows) and accuracy > 95
    print("\nRESULT:", "PASS" if all_good else "FAIL")
    sys.exit(0 if all_good else 1)


if __name__ == "__main__":
    main()

# src/checks.py: rule checks and PO matching for an extracted invoice.
#
# Every check is a small plain function that returns a "check result" dict:
#   {"name": "Maths", "passed": True/False, "message": "...", "on_fail": "Needs review" or "Blocked"}
#
# run_all_checks() runs them all and decides the overall status:
#   - any failed check with on_fail "Blocked"      -> "Blocked"
#   - otherwise any failed check                   -> "Needs review"
#   - everything passed                            -> "Passed"
#
# The functions take plain Python data (dicts and lists), not the database,
# so they are easy to test without calling Claude or opening SQLite.

import re

# PAN: 5 letters, 4 digits, 1 letter (e.g. AABCP1234K)
PAN_PATTERN = re.compile(r"^[A-Z]{5}[0-9]{4}[A-Z]$")

# How far the total may be off from fee + GST before we flag it (rounding tolerance)
MATHS_TOLERANCE = 1.0


# ---------- Small helpers ----------

# Build one check result in a consistent shape
def _result(name, passed, message, on_fail="Needs review"):
    return {"name": name, "passed": passed, "message": message, "on_fail": on_fail}


# Turn a possibly missing amount into a number. Claude returns null for a GST line
# that is not on the invoice, and for our maths that means 0.
def _amount(value):
    return float(value) if value is not None else 0.0


# Clean text for comparisons: strip spaces and make upper case. None stays None.
def _clean(value):
    if value is None:
        return None
    value = str(value).strip().upper()
    return value or None


# Format a number as Indian rupees, e.g. 120000 -> "₹1,20,000"
def rupees(value):
    whole = int(round(value))
    text = str(abs(whole))
    # Indian grouping: last 3 digits, then groups of 2 (1,20,000 not 120,000)
    if len(text) > 3:
        head, tail = text[:-3], text[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        text = ",".join(groups) + "," + tail
    return ("-" if whole < 0 else "") + "₹" + text


# ---------- Vendor matching ----------

# Find the vendor in the master list: by PAN first, then GSTIN, then name.
# Returns the vendor dict, or None if no match.
def match_vendor(data, vendors):
    pan = _clean(data.get("pan"))
    gstin = _clean(data.get("gstin"))
    name = (data.get("vendor_name") or "").strip().lower()

    if pan:
        for v in vendors:
            if _clean(v["pan"]) == pan:
                return v
    if gstin:
        for v in vendors:
            if _clean(v["gstin"]) == gstin:
                return v
    if name:
        for v in vendors:
            if v["name"].strip().lower() == name:
                return v
    return None


# ---------- The individual checks ----------

# Required fields: vendor name, invoice number, date and total must be present
def check_required_fields(data):
    required = {
        "vendor_name": "vendor name",
        "invoice_number": "invoice number",
        "invoice_date": "invoice date",
        "total_amount": "total",
    }
    missing = [label for key, label in required.items() if data.get(key) in (None, "")]
    if missing:
        return _result("Required fields", False, "Missing: " + ", ".join(missing))
    return _result("Required fields", True, "All required fields present")


# Vendor must exist in the vendor master (otherwise we cannot check PO or TDS)
def check_vendor_known(vendor):
    if vendor is None:
        return _result("Vendor match", False, "Vendor not found in vendor master")
    return _result("Vendor match", True, f"Matched {vendor['name']} ({vendor['vendor_id']})")


# PAN format: 5 letters, 4 digits, 1 letter.
# A missing PAN is not a format error here; TDS handles "no PAN" (20% rate) later.
def check_pan_format(data):
    pan = _clean(data.get("pan"))
    if pan is None:
        return _result("PAN format", True, "No PAN on invoice (TDS at 20% will apply)")
    if PAN_PATTERN.match(pan):
        return _result("PAN format", True, f"{pan} is a valid PAN format")
    return _result("PAN format", False, f"{pan} doesn't look like a real PAN. A PAN is 5 letters, 4 numbers, then 1 letter (e.g. ABCDE1234F)")


# GSTIN: 15 characters, and characters 3 to 12 must be the PAN.
# No GSTIN and no GST charged is fine (unregistered vendor).
# No GSTIN but GST charged is a problem: an unregistered vendor cannot charge GST.
def check_gstin(data, vendor):
    gstin = _clean(data.get("gstin"))
    gst_charged = _amount(data.get("cgst")) + _amount(data.get("sgst")) + _amount(data.get("igst"))

    if gstin is None:
        if gst_charged == 0:
            return _result("GSTIN", True, "Unregistered vendor: no GSTIN and no GST charged")
        return _result("GSTIN", False, f"GST of {rupees(gst_charged)} charged but no GSTIN on invoice")

    if len(gstin) != 15:
        return _result("GSTIN", False, f"{gstin} has {len(gstin)} characters, expected 15")

    # Use the PAN printed on the invoice; fall back to the vendor master's PAN
    pan = _clean(data.get("pan")) or (_clean(vendor["pan"]) if vendor else None)
    if pan is None:
        return _result("GSTIN", True, "GSTIN length OK (no PAN to compare against)")
    # Python counts from 0, so "characters 3 to 12" is gstin[2:12]
    if gstin[2:12] != pan:
        return _result("GSTIN", False, f"The GST number doesn't match the supplier's PAN. GSTIN {gstin} should contain PAN {pan}")
    return _result("GSTIN", True, "GSTIN matches PAN")


# GST type: either CGST + SGST (same state) or IGST (other state), never both
def check_gst_type(data):
    local = _amount(data.get("cgst")) + _amount(data.get("sgst"))
    interstate = _amount(data.get("igst"))
    if local > 0 and interstate > 0:
        return _result("GST type", False, "The bill charges both CGST + SGST and IGST. It should have one or the other, never both")
    if local > 0:
        return _result("GST type", True, "CGST + SGST (same state)")
    if interstate > 0:
        return _result("GST type", True, "IGST (other state)")
    return _result("GST type", True, "No GST charged")


# Maths: fee + CGST + SGST + IGST must equal the total, within Rs 1
def check_maths(data):
    if data.get("fee_amount") is None or data.get("total_amount") is None:
        return _result("Maths", False, "Cannot check: fee or total is missing")
    expected = (
        _amount(data.get("fee_amount"))
        + _amount(data.get("cgst"))
        + _amount(data.get("sgst"))
        + _amount(data.get("igst"))
    )
    total = _amount(data.get("total_amount"))
    if abs(expected - total) <= MATHS_TOLERANCE:
        return _result("Maths", True, f"Fee + GST = {rupees(total)}")
    return _result("Maths", False, f"Total is {rupees(total)} but fee + GST = {rupees(expected)}")


# Duplicate: the same vendor + invoice number is already saved.
# existing_invoices is a list of dicts with at least vendor_id and invoice_number.
def check_duplicate(data, vendor, existing_invoices):
    number = _clean(data.get("invoice_number"))
    if vendor is None or number is None:
        return _result("Duplicate", True, "Not checked (vendor or invoice number unknown)", on_fail="Blocked")
    for inv in existing_invoices:
        if inv["vendor_id"] == vendor["vendor_id"] and _clean(inv["invoice_number"]) == number:
            return _result(
                "Duplicate", False,
                f"Invoice {data.get('invoice_number')} from this vendor is already saved (invoice ID {inv.get('invoice_id', '?')})",
                on_fail="Blocked",
            )
    return _result("Duplicate", True, "Not a duplicate", on_fail="Blocked")


# Remaining balance on a PO: what was agreed, minus what is already billed, minus what
# is "committed" (fees on other invoices still waiting for approval against this PO).
# "committed" is optional: a PO without it simply has nothing waiting.
def po_balance(po):
    return po["po_amount"] - po["amount_billed"] - (po.get("committed") or 0)


# Suggest open POs for this vendor whose balance covers the fee.
# Sorted so the closest fit (smallest balance that still covers the fee) comes first.
def suggest_pos(vendor, fee, purchase_orders):
    if vendor is None:
        return []
    matches = [
        po for po in purchase_orders
        if po["vendor_id"] == vendor["vendor_id"]
        and po["status"] == "open"
        and po_balance(po) >= fee
    ]
    return sorted(matches, key=po_balance)


# PO match: the PO must exist, belong to this vendor, and have enough balance for the fee.
# Returns (check result, matched PO or None, list of suggested POs).
def check_po(data, vendor, purchase_orders):
    po_number = _clean(data.get("po_number"))
    fee = _amount(data.get("fee_amount"))

    # Missing PO: suggest open POs for this vendor that could cover the fee
    if po_number is None:
        suggestions = suggest_pos(vendor, fee, purchase_orders)
        if suggestions:
            names = ", ".join(po["po_number"] for po in suggestions)
            msg = f"No PO number on invoice. Suggested: {names}"
        else:
            msg = "No PO number on invoice, and no open PO for this vendor covers the fee"
        return _result("PO match", False, msg), None, suggestions

    # Look the PO up by number
    po = next((p for p in purchase_orders if _clean(p["po_number"]) == po_number), None)
    if po is None:
        return _result("PO match", False, f"PO {po_number} not found"), None, []
    if vendor is not None and po["vendor_id"] != vendor["vendor_id"]:
        return _result("PO match", False, f"PO {po_number} belongs to a different vendor ({po['vendor_id']})"), po, []
    if po["status"] != "open":
        return _result("PO match", False, f"PO {po_number} is {po['status']}, not open"), po, []

    balance = po_balance(po)
    if fee > balance:
        waiting = po.get("committed") or 0
        waiting_text = f", waiting for approval {rupees(waiting)}" if waiting else ""
        return (
            _result("PO match", False,
                    f"Fee {rupees(fee)} exceeds PO balance {rupees(balance)} "
                    f"(PO {rupees(po['po_amount'])}, already billed {rupees(po['amount_billed'])}{waiting_text})"),
            po, [],
        )
    return _result("PO match", True, f"{po_number}: fee {rupees(fee)} within balance {rupees(balance)}"), po, []


# ---------- Run everything ----------

# Run every check on one extracted invoice and work out the overall status.
#   data:              dict from extract.py
#   vendors:           list of vendor dicts (from the vendors table)
#   purchase_orders:   list of PO dicts (from the purchase_orders table)
#   existing_invoices: list of already saved invoices (for the duplicate check)
def run_all_checks(data, vendors, purchase_orders, existing_invoices):
    vendor = match_vendor(data, vendors)
    duplicate = check_duplicate(data, vendor, existing_invoices)
    # A duplicate isn't new spending (it's the same bill again), so money waiting for
    # approval isn't counted against the PO for it; its only problem is "Duplicate".
    if not duplicate["passed"]:
        purchase_orders = [{**po, "committed": 0} for po in purchase_orders]
    po_result, matched_po, suggestions = check_po(data, vendor, purchase_orders)

    checks = [
        check_required_fields(data),
        check_vendor_known(vendor),
        check_pan_format(data),
        check_gstin(data, vendor),
        check_gst_type(data),
        check_maths(data),
        duplicate,
        po_result,
    ]

    # Decide the overall status: Blocked beats Needs review, which beats Passed
    failed = [c for c in checks if not c["passed"]]
    if any(c["on_fail"] == "Blocked" for c in failed):
        status = "Blocked"
    elif failed:
        status = "Needs review"
    else:
        status = "Passed"

    # Label unregistered vendors (no GSTIN, no GST) so the UI can show it
    is_unregistered = _clean(data.get("gstin")) is None and check_gst_type(data)["message"] == "No GST charged"

    return {
        "status": status,
        "checks": checks,
        "vendor": vendor,
        "matched_po": matched_po,
        "po_suggestions": suggestions,
        "unregistered": is_unregistered,
    }

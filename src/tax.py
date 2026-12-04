# src/tax.py: TDS suggestion and MSME payment due date.
#
# TDS (tax deducted at source) is money we hold back from the vendor's payment
# and pay to the government on their behalf. Rules (from CLAUDE.md, demo rates only,
# confirm with a CA before real use):
#   - TDS is on the FEE only, never on GST
#   - professional:                 10%, but only if this year's fees to the vendor exceed Rs 50,000
#   - contract, individual:         1%
#   - contract, company or firm:    2%
#   - no PAN:                       20%, overrides everything above
#   - net payable = total minus TDS
#
# MSME: if the vendor is an MSME, we must pay within 45 days of accepting the work
# (accepted_date is set when the Manager approves).

from datetime import date, datetime, timedelta

from src import db
from src.checks import rupees as _rs

# Rates as decimals (0.10 = 10%)
PROFESSIONAL_RATE = 0.10
CONTRACT_INDIVIDUAL_RATE = 0.01
CONTRACT_COMPANY_RATE = 0.02
NO_PAN_RATE = 0.20

# Professional fees are only taxed once the year's total goes above this
PROFESSIONAL_THRESHOLD = 50_000

# MSME vendors must be paid within this many days of acceptance
MSME_PAYMENT_DAYS = 45

# Invoices whose fees count towards "this year's payments" for the threshold.
# We count invoices already sent for approval as well as approved ones, so that
# TDS is not missed when two invoices are in the pipeline at the same time.
COUNTED_STATUSES = ("Pending approval", "Approved", "Ready to pay")


# ---------- Pure rules (no database, easy to test) ----------

# Indian financial year starts on 1 April. Returns the start date of the
# financial year that a date falls in, e.g. 2026-11-15 -> 2026-04-01.
def financial_year_start(day):
    year = day.year if day.month >= 4 else day.year - 1
    return date(year, 4, 1)


# Turn "2026-11-15" into a date. Falls back to today if the text is missing or wrong.
def parse_date(text):
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except (TypeError, ValueError):
        return date.today()


# Work out the suggested TDS for one invoice.
#   fee:           the fee before GST
#   vendor:        vendor dict from the vendor master (or None if unknown)
#   pan:           PAN printed on the invoice (or None)
#   fees_so_far:   fees already counted for this vendor this financial year
# Returns {"rate": 0.10, "amount": 12000, "reason": "..."}.
# rate and amount are None when we cannot suggest anything (unknown vendor).
def suggest_tds(fee, vendor, pan, fees_so_far=0):
    fee = float(fee or 0)

    # No PAN on the invoice and none in the vendor master: highest rate, always
    has_pan = bool(pan) or bool(vendor and vendor.get("pan"))
    if not has_pan:
        return _tds(NO_PAN_RATE, fee, "No PAN: 20% applies")

    if vendor is None:
        return {"rate": None, "amount": None, "reason": "Vendor unknown, so TDS cannot be suggested"}

    service = (vendor.get("service_type") or "").lower()
    entity = (vendor.get("entity_type") or "").lower()

    if service == "professional":
        yearly = fees_so_far + fee
        if yearly > PROFESSIONAL_THRESHOLD:
            return _tds(PROFESSIONAL_RATE, fee,
                        f"Professional: 10% (fees this year {_rs(yearly)} exceed {_rs(PROFESSIONAL_THRESHOLD)})")
        return _tds(0.0, fee,
                    f"Professional below threshold: 0% (fees this year {_rs(yearly)}, "
                    f"not over {_rs(PROFESSIONAL_THRESHOLD)})")

    if service == "contract":
        if entity == "individual":
            return _tds(CONTRACT_INDIVIDUAL_RATE, fee, "Contract, individual: 1%")
        return _tds(CONTRACT_COMPANY_RATE, fee, f"Contract, {entity or 'company'}: 2%")

    return {"rate": None, "amount": None, "reason": f"Unknown service type '{service}' in vendor master"}


# Build a TDS result: rate times fee, rounded to the nearest rupee
def _tds(rate, fee, reason):
    return {"rate": rate, "amount": float(round(fee * rate)), "reason": reason}


# What we actually pay the vendor: the invoice total minus the TDS we hold back
def net_payable(total, tds_amount):
    return float(total or 0) - float(tds_amount or 0)


# MSME due date: accepted date + 45 days. None if not MSME or not yet accepted.
def msme_due_date(accepted_date_text, is_msme):
    if not is_msme or not accepted_date_text:
        return None
    return parse_date(accepted_date_text) + timedelta(days=MSME_PAYMENT_DAYS)


# Days left until the due date (negative means overdue)
def days_left(due, today=None):
    return (due - (today or date.today())).days


# ---------- Database lookups ----------

# Total fees already counted for this vendor in the same financial year as the invoice.
# exclude_id leaves out the invoice we are working on, so it is not counted twice.
def fees_this_year(vendor_id, invoice_date_text, exclude_id=None):
    if vendor_id is None:
        return 0.0
    start = financial_year_start(parse_date(invoice_date_text))
    end = date(start.year + 1, 4, 1)
    placeholders = ", ".join("?" for _ in COUNTED_STATUSES)
    rows = db.fetch_all(
        f"""SELECT COALESCE(SUM(fee), 0) AS total FROM invoices
            WHERE vendor_id = ? AND invoice_id != ?
              AND status IN ({placeholders})
              AND invoice_date >= ? AND invoice_date < ?""",
        (vendor_id, exclude_id if exclude_id is not None else -1, *COUNTED_STATUSES,
         start.isoformat(), end.isoformat()),
    )
    return float(rows[0]["total"])


# Suggest TDS for a set of invoice fields plus its check result (which holds the matched vendor)
def suggest_for(data, check_result, exclude_id=None):
    # A blocked duplicate will never be paid, so it gets no TDS
    if check_result["status"] == "Blocked":
        return {"rate": None, "amount": 0.0, "reason": "Not calculated: invoice is blocked"}
    vendor = check_result["vendor"]
    so_far = fees_this_year(vendor["vendor_id"] if vendor else None, data.get("invoice_date"), exclude_id)
    return suggest_tds(data.get("fee_amount"), vendor, data.get("pan"), so_far)
